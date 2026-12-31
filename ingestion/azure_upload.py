"""After the daily update: send the database to Azure and restart the app so it loads it.

The Azure app downloads the database from Blob Storage only when it starts (see
database/remote.py). So when the data on this PC has changed, this module:

1. takes a SQLite snapshot of the database (safe while it is open), builds the compact copy from
   it (database/compact.py: the same answers in a third of the size) and checks that;
2. uploads the compact copy over the blob (readers see the old file or the new one, never half of each);
   The NBA's database (data/nba.db) goes up the same way, next to the main one, once its first upload was made
   by hand;
3. uploads each backtest result in data/projections/ that changed since the last upload, to
   projections/ next to the database (the game page's track records read them). A rerun
   backtest goes up even on a day with no new games;
4. restarts the app's running revision, which downloads the new files. If the app is asleep
   (scaled to zero), the restart is skipped: it downloads the new files when it next wakes.

It signs in as the `az login` account on this PC (AzureCliCredential), so no password or key
is stored. That account has Storage Blob Data Contributor on the storage account and owns the
resource group (see infra/main.bicep).

It runs only when both settings are in .env (or the environment), so tests, CI and other PCs
never upload:
    SPORTS_UPLOAD_BLOB_URL  https://<account>.blob.core.windows.net/data/sports_analytics.db
    SPORTS_AZURE_APP_ID     /subscriptions/<id>/resourceGroups/<group>/providers/Microsoft.App/containerApps/<app>
(A different name from SPORTS_DB_BLOB_URL on purpose: that one makes a running app download.)

What was last uploaded is kept in data/azure-upload.json, so a day with no new data uploads
nothing, and a day whose upload failed is retried the next day even with no new games. Besides
the two databases only the backtest files leave data/: never anything else (the odds above all).

The first compact upload must be started by hand with the command below, once the site runs the code
made for it. Until then the scheduled jobs upload nothing. After it, they upload as before.

    python -m ingestion.azure_upload          upload now if the data changed
    python -m ingestion.azure_upload --force  upload even if it didn't
"""
import argparse
import hashlib
import json
import logging
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from database import db
from database import remote
from database.compact import build_compact
from database.remote import check_database

UPLOAD_URL_SETTING = "SPORTS_UPLOAD_BLOB_URL"
APP_ID_SETTING = "SPORTS_AZURE_APP_ID"
STATE_FILE = db.PROJECT_ROOT / "data" / "azure-upload.json"
SNAPSHOT_FILE = db.PROJECT_ROOT / "data" / "upload-snapshot.db"
COMPACT_FILE = db.PROJECT_ROOT / "data" / "upload-compact.db"
LOCK_FILE = db.PROJECT_ROOT / "data" / "upload-lock.db"
LOCK_WAIT_SECONDS = 900
MANAGEMENT = "https://management.azure.com"
API_VERSION = "2024-03-01"

# The public server has 1 GB of memory and 2 GB of disk, and downloads the file each time it wakes. The full
# database with seasons back to 2007-08 is 1.5 GB, its compact copy about 475 MB. A copy over this is never sent.
MAX_UPLOAD_BYTES = 600_000_000

# The NBA's own database (three seasons with play-by-play) is 460 MB, its compact copy about 180. Both copies and
# both models fit the server together: 650 MB of memory at most when measured (2026-12-31).
MAX_NBA_BYTES = 300_000_000

log = logging.getLogger("azure_upload")
# The Azure libraries log every HTTP request at INFO; keep only their warnings in our logs.
logging.getLogger("azure").setLevel(logging.WARNING)


@dataclass
class Settings:
    blob_url: str
    app_id: str


def load_settings(env_file=db.PROJECT_ROOT / ".env"):
    """The two settings, or None when either is missing (then nothing is uploaded)."""
    from dotenv import load_dotenv

    load_dotenv(env_file)
    blob_url = os.environ.get(UPLOAD_URL_SETTING, "").strip()
    app_id = os.environ.get(APP_ID_SETTING, "").strip()
    if not blob_url or not app_id:
        return None
    return Settings(blob_url, app_id.rstrip("/"))


# Tables that change without any new game: the injury report (ingestion/injury_report.py) and the club
# each player is registered with (ingestion/bios.fill_clubs). Table -> the columns that identify its content.
CONTENT_TABLES = {
    "injuries": ("injuries", "player_id, team_id, status, note, reported_at"),
    "injury_report": ("injury_report", "competition, team_id, player_id, name, status, status_text, round, comment, "
                                       "new_until, reported_at, source_url"),
    "clubs": ("players", "id, club_team_id, club_since"),
    "market_lines": ("market_lines", "competition, source_game_id, bookmaker, kind, side, line, price"),
    "market_history": ("market_history", "competition, source_game_id, kind, side, line, price, probability"),
}


def _content_hash(connection, table, columns):
    """A short hash of those columns of the table, in a fixed order; None if the table or a column isn't there."""
    present = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}  # fixed names only
    if not present or not {c.strip() for c in columns.split(",")} <= present:
        return None
    rows = connection.execute(f"SELECT {columns} FROM {table} ORDER BY {columns}").fetchall()
    return hashlib.sha256(repr(rows).encode()).hexdigest()[:16]


def data_fingerprint(path=None):
    """What identifies the data's content: game count, newest game, play-by-play events, stats rows,
    the fixtures (a moved game changes them without changing any of the others), how many
    games have a standings group (filled in later for games loaded before groups were kept), and
    the CONTENT_TABLES (a new injury report or club changes no game)."""
    connection = sqlite3.connect(f"file:{Path(path or db.DATABASE_FILE).as_posix()}?mode=ro", uri=True)
    try:
        games, newest = connection.execute("SELECT COUNT(*), MAX(start_time) FROM games").fetchone()
        has_groups = any(row[1] == "group_name" for row in connection.execute("PRAGMA table_info(games)"))
        grouped = connection.execute("SELECT COUNT(group_name) FROM games").fetchone()[0] if has_groups else None
        events = connection.execute("SELECT COUNT(*) FROM pbp_events").fetchone()[0]
        stats = connection.execute("SELECT COUNT(*) FROM game_stats").fetchone()[0]
        content = {key: _content_hash(connection, table, columns)
                   for key, (table, columns) in CONTENT_TABLES.items()}
        has_fixtures = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'fixtures'").fetchone()
        schedule = hashlib.sha256(repr(connection.execute(
            """SELECT source_game_id, start_time, time_confirmed, home_team_id, away_team_id FROM fixtures
               ORDER BY source, source_game_id""").fetchall()).encode()).hexdigest()[:16] if has_fixtures else None
    finally:
        connection.close()
    return {"games": games, "newest_game": newest, "pbp_events": events, "stat_rows": stats, "fixtures": schedule,
            "grouped_games": grouped, **content}


def backtest_fingerprints(folder=None):
    """A hash of each backtest file there is, so a rerun backtest is uploaded once."""
    folder = Path(folder or remote.PROJECTIONS_DIR)
    return {name: hashlib.sha256((folder / name).read_bytes()).hexdigest()[:16]
            for name in remote.BACKTEST_FILES if (folder / name).is_file()}


def read_state(state_file=STATE_FILE):
    """What was last uploaded: {"fingerprint": the data's, "backtests": {file: hash}, "compact": True once
    the first compact copy has gone up}."""
    try:
        return json.loads(Path(state_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(state, state_file=STATE_FILE):
    Path(state_file).write_text(json.dumps(state, indent=2), encoding="utf-8")


def credential():
    """The `az login` account on this PC (imported here so tests need no Azure)."""
    from azure.identity import AzureCliCredential

    return AzureCliCredential(process_timeout=60)


def snapshot_database(source=None, target=SNAPSHOT_FILE):
    """A consistent copy of the database to upload, made with SQLite's backup API."""
    target = Path(target)
    target.unlink(missing_ok=True)
    src, dst = sqlite3.connect(source or db.DATABASE_FILE), sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()  # closed, so Windows lets us delete it after the upload
    return target


@contextmanager
def one_at_a_time(lock_file=LOCK_FILE):
    """Wait for another upload to finish: two scheduled jobs can start together. A lock inside a small
    SQLite file, because Windows lets go of it even if the program crashes."""
    lock = sqlite3.connect(lock_file, timeout=LOCK_WAIT_SECONDS, isolation_level=None)
    try:
        lock.execute("BEGIN EXCLUSIVE")
        yield
    finally:
        lock.close()


def blob_client(blob_url):
    """A client for one blob, signed in as `az login` (imported here so tests need no Azure)."""
    from azure.storage.blob import BlobClient

    return BlobClient.from_blob_url(blob_url, credential=credential())


def upload(path, client):
    """Upload the file over the client's blob."""
    with open(path, "rb") as file:
        client.upload_blob(file, overwrite=True, max_concurrency=4)


class Management:
    """The few Azure Resource Manager calls the restart needs, signed in as `az login`."""

    def __init__(self, token_credential=None):
        self.credential = token_credential or credential()

    def call(self, method, path):
        token = self.credential.get_token(f"{MANAGEMENT}/.default").token
        request = urllib.request.Request(
            f"{MANAGEMENT}{path}?api-version={API_VERSION}", method=method, data=b"" if method == "POST" else None,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=60) as response:
            body = response.read()
        return json.loads(body) if body else {}


def restart_app(app_id, management=None):
    """Restart the app's latest revision if it is running. Returns what happened, for the log."""
    management = management or Management()
    app = management.call("GET", app_id)
    revision = app["properties"]["latestRevisionName"]
    details = management.call("GET", f"{app_id}/revisions/{revision}")
    replicas = details.get("properties", {}).get("replicas") or 0
    if not replicas:
        return f"{revision} is asleep (0 replicas): it loads the new files when it next wakes"
    management.call("POST", f"{app_id}/revisions/{revision}/restart")
    return f"restarted {revision}: it downloads the new files (about a minute)"


def publish(settings=None, force=False, by_hand=False, state_file=STATE_FILE, snapshot_file=SNAPSHOT_FILE,
            compact_file=COMPACT_FILE, lock_file=LOCK_FILE, projections_dir=None, client_for=None, management=None):
    """Upload what changed (the database, backtest files) and restart. Returns 'skipped',
    'not_set', 'paused' or 'uploaded'.

    'paused' means the first compact upload hasn't been made by hand yet: nothing is sent.
    Raises on failure; each file's fingerprint is saved only after its upload, so the next run
    tries again what didn't go up.
    """
    settings = settings or load_settings()
    if settings is None:
        log.info("Azure upload: not set up on this PC (%s, %s), skipped", UPLOAD_URL_SETTING, APP_ID_SETTING)
        return "not_set"
    with one_at_a_time(lock_file):
        return _publish(settings, force, by_hand, state_file, snapshot_file, compact_file, projections_dir,
                        client_for, management)


def _publish(settings, force, by_hand, state_file, snapshot_file, compact_file, projections_dir, client_for,
             management):
    client_for = client_for or blob_client
    projections_dir = Path(projections_dir or remote.PROJECTIONS_DIR)
    state = read_state(state_file)
    if not state.get("compact") and not by_hand:
        log.warning("Azure upload: PAUSED until the first compact upload is made by hand "
                    "(python -m ingestion.azure_upload). The site keeps its last data.")
        return "paused"
    fingerprint = data_fingerprint()
    new_data = force or not state.get("compact") or fingerprint != state.get("fingerprint")
    new_nba = _nba_fingerprint(state, force, by_hand)
    state["backtests"] = sent = dict(state.get("backtests") or {})
    backtests = backtest_fingerprints(projections_dir)
    new_backtests = [name for name, digest in backtests.items() if force or digest != sent.get(name)]
    if not new_data and not new_backtests and not new_nba:
        log.info("Azure upload: no new data or backtests since the last upload, skipped")
        return "skipped"
    if new_data:
        _send_copy(db.DATABASE_FILE, settings.blob_url, MAX_UPLOAD_BYTES, snapshot_file, compact_file, client_for)
        state["fingerprint"], state["compact"] = fingerprint, True
        save_state(state, state_file)
    for name in new_backtests:
        url = remote.backtest_url(settings.blob_url, name)
        log.info("Azure upload: sending %s to %s", name, url)
        upload(projections_dir / name, client_for(url))
        sent[name] = backtests[name]
        save_state(state, state_file)
    nba_problem = None
    if new_nba:
        try:
            _send_copy(db.NBA_DATABASE_FILE, remote.nba_url(settings.blob_url), MAX_NBA_BYTES, snapshot_file,
                       compact_file, client_for)
            state["nba"] = new_nba
            save_state(state, state_file)
        except Exception as error:  # noqa: BLE001 - raised below: what did go up is still loaded first
            nba_problem = error
    log.info("Azure upload: done")
    try:
        log.info("Azure app: %s", restart_app(settings.app_id, management))
    except (urllib.error.URLError, KeyError, OSError) as error:
        # The data is uploaded; the app picks it up at its next start anyway.
        log.warning("Azure app: restart failed (%s); it loads the new database at its next start", error)
    if nba_problem:
        raise nba_problem
    return "uploaded"


def _nba_fingerprint(state, force, by_hand):
    """The NBA database's fingerprint when it should go up, else None. Its first upload is made by hand, like the
    main one's."""
    if not db.has_nba():
        return None
    if not state.get("nba") and not by_hand:
        log.info("Azure upload: the NBA waits for its first upload by hand (python -m ingestion.azure_upload)")
        return None
    fingerprint = data_fingerprint(db.NBA_DATABASE_FILE)
    return fingerprint if force or fingerprint != state.get("nba") else None


def _send_copy(source, url, limit, snapshot_file, compact_file, client_for):
    """Build, check and upload the compact copy of one database."""
    compact = Path(compact_file)
    log.info("Azure upload: building the compact copy of %s", Path(source).name)
    try:
        size = build_compact(snapshot_database(source, snapshot_file), compact)
        Path(snapshot_file).unlink(missing_ok=True)
        games = check_database(compact)
        if size > limit:
            raise RuntimeError(f"the compact copy is {size / 1e6:.0f} MB and the public site takes at most "
                               f"{limit / 1e6:.0f}: nothing was sent")
        log.info("Azure upload: sending %d games (%.0f MB) to %s", games, size / 1e6, url)
        upload(compact, client_for(url))
    finally:
        Path(snapshot_file).unlink(missing_ok=True)
        compact.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description="Send the database to Azure and restart the app.")
    parser.add_argument("--force", action="store_true", help="upload even if the data didn't change")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(sys.stdout)])
    os.chdir(db.PROJECT_ROOT)
    try:
        publish(force=args.force, by_hand=True)
    except Exception:
        log.exception("Azure upload failed")
        sys.exit(3)


if __name__ == "__main__":
    main()
