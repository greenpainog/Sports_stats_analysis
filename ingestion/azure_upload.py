"""After the daily update: send the database to Azure and restart the app so it loads it.

The Azure app downloads the database from Blob Storage only when it starts (see
database/remote.py). So when the data on this PC has changed, this module:

1. takes a SQLite snapshot of the database (safe while it is open) and checks it;
2. uploads it over the blob (readers see the old file or the new one, never half of each);
3. restarts the app's running revision, which downloads the new file. If the app is asleep
   (scaled to zero), the restart is skipped: it downloads the new file when it next wakes.

It signs in as the `az login` account on this PC (AzureCliCredential), so no password or key
is stored. That account has Storage Blob Data Contributor on the storage account and owns the
resource group (see infra/main.bicep).

It runs only when both settings are in .env (or the environment), so tests, CI and other PCs
never upload:
    SPORTS_UPLOAD_BLOB_URL  https://<account>.blob.core.windows.net/data/sports_analytics.db
    SPORTS_AZURE_APP_ID     /subscriptions/<id>/resourceGroups/<group>/providers/Microsoft.App/containerApps/<app>
(A different name from SPORTS_DB_BLOB_URL on purpose: that one makes a running app download.)

What was last uploaded is kept in data/azure-upload.json, so a day with no new data uploads
nothing, and a day whose upload failed is retried the next day even with no new games.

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
from dataclasses import dataclass
from pathlib import Path

from database import db
from database.remote import check_database

UPLOAD_URL_SETTING = "SPORTS_UPLOAD_BLOB_URL"
APP_ID_SETTING = "SPORTS_AZURE_APP_ID"
STATE_FILE = db.PROJECT_ROOT / "data" / "azure-upload.json"
SNAPSHOT_FILE = db.PROJECT_ROOT / "data" / "upload-snapshot.db"
MANAGEMENT = "https://management.azure.com"
API_VERSION = "2024-03-01"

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


def data_fingerprint(path=None):
    """What identifies the data's content: game count, newest game, play-by-play events, stats rows,
    the fixtures (a moved game changes them without changing any of the others), and how many
    games have a standings group (filled in later for games loaded before groups were kept)."""
    connection = sqlite3.connect(f"file:{Path(path or db.DATABASE_FILE).as_posix()}?mode=ro", uri=True)
    try:
        games, newest = connection.execute("SELECT COUNT(*), MAX(start_time) FROM games").fetchone()
        has_groups = any(row[1] == "group_name" for row in connection.execute("PRAGMA table_info(games)"))
        grouped = connection.execute("SELECT COUNT(group_name) FROM games").fetchone()[0] if has_groups else None
        events = connection.execute("SELECT COUNT(*) FROM pbp_events").fetchone()[0]
        stats = connection.execute("SELECT COUNT(*) FROM game_stats").fetchone()[0]
        has_fixtures = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'fixtures'").fetchone()
        schedule = hashlib.sha256(repr(connection.execute(
            """SELECT source_game_id, start_time, time_confirmed, home_team_id, away_team_id FROM fixtures
               ORDER BY source, source_game_id""").fetchall()).encode()).hexdigest()[:16] if has_fixtures else None
    finally:
        connection.close()
    return {"games": games, "newest_game": newest, "pbp_events": events, "stat_rows": stats, "fixtures": schedule,
            "grouped_games": grouped}


def last_uploaded(state_file=STATE_FILE):
    try:
        return json.loads(Path(state_file).read_text(encoding="utf-8")).get("fingerprint")
    except (OSError, ValueError):
        return None


def save_uploaded(fingerprint, state_file=STATE_FILE):
    Path(state_file).write_text(json.dumps({"fingerprint": fingerprint}, indent=2), encoding="utf-8")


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


def upload(path, blob_url, client=None):
    """Upload the file over the blob."""
    if client is None:
        from azure.storage.blob import BlobClient

        client = BlobClient.from_blob_url(blob_url, credential=credential())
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
        return f"{revision} is asleep (0 replicas): it loads the new database when it next wakes"
    management.call("POST", f"{app_id}/revisions/{revision}/restart")
    return f"restarted {revision}: it downloads the new database (about a minute)"


def publish(settings=None, force=False, state_file=STATE_FILE, snapshot_file=SNAPSHOT_FILE,
            blob_client=None, management=None):
    """Upload and restart if the data changed. Returns 'skipped', 'not_set' or 'uploaded'.

    Raises on failure; the fingerprint is saved only after a successful upload, so the next
    run tries again.
    """
    settings = settings or load_settings()
    if settings is None:
        log.info("Azure upload: not set up on this PC (%s, %s), skipped", UPLOAD_URL_SETTING, APP_ID_SETTING)
        return "not_set"
    fingerprint = data_fingerprint()
    if not force and fingerprint == last_uploaded(state_file):
        log.info("Azure upload: no new data since the last upload, skipped")
        return "skipped"
    snapshot = snapshot_database(target=snapshot_file)
    try:
        games = check_database(snapshot)
        size = snapshot.stat().st_size / 1e6
        log.info("Azure upload: sending %d games (%.0f MB) to %s", games, size, settings.blob_url)
        upload(snapshot, settings.blob_url, client=blob_client)
    finally:
        snapshot.unlink(missing_ok=True)
    save_uploaded(fingerprint, state_file)
    log.info("Azure upload: done")
    try:
        log.info("Azure app: %s", restart_app(settings.app_id, management))
    except (urllib.error.URLError, KeyError, OSError) as error:
        # The data is uploaded; the app picks it up at its next start anyway.
        log.warning("Azure app: restart failed (%s); it loads the new database at its next start", error)
    return "uploaded"


def main():
    parser = argparse.ArgumentParser(description="Send the database to Azure and restart the app.")
    parser.add_argument("--force", action="store_true", help="upload even if the data didn't change")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(sys.stdout)])
    os.chdir(db.PROJECT_ROOT)
    try:
        publish(force=args.force)
    except Exception:
        log.exception("Azure upload failed")
        sys.exit(3)


if __name__ == "__main__":
    main()
