"""Sending the database to Azure after the daily update, with fakes (no Azure account needed)."""
import json
import sqlite3
import urllib.error

import pytest

import database.db as db
from ingestion import azure_upload
from ingestion.azure_upload import Settings, load_settings, publish, restart_app
from tests.test_stat_query import build_test_league

APP_ID = "/subscriptions/s/resourceGroups/g/providers/Microsoft.App/containerApps/stats-api"
SETTINGS = Settings("https://account.blob.core.windows.net/data/sports_analytics.db", APP_ID)


BACKTEST_URL = "https://account.blob.core.windows.net/data/projections/backtest.json"
PLAYER_BACKTEST_URL = "https://account.blob.core.windows.net/data/projections/player_backtest.json"


class FakeContainer:
    """Stands in for the blob container: container(url) is that blob's client, and `uploads`
    keeps what each blob was given, by URL, in order. fail=True refuses every upload; a set of
    URLs refuses only those."""

    def __init__(self, fail=False):
        self.uploads = {}
        self.fail = fail

    def __call__(self, url):
        return FakeBlobClient(self, url)


class FakeBlobClient:
    def __init__(self, container, url):
        self.container, self.url = container, url

    def upload_blob(self, data, overwrite=False, **kwargs):
        fail = self.container.fail
        if fail is True or (fail and self.url in fail):
            raise RuntimeError("upload refused")
        assert overwrite
        self.container.uploads[self.url] = data.read()


class FakeManagement:
    """Stands in for the Azure Resource Manager calls: an app whose revision has `replicas`."""

    def __init__(self, replicas=1, fail=False):
        self.replicas = replicas
        self.fail = fail
        self.calls = []

    def call(self, method, path):
        self.calls.append((method, path))
        if self.fail:
            raise urllib.error.URLError("no network")
        if path == APP_ID:
            return {"properties": {"latestRevisionName": "stats-api--abc"}}
        if path.endswith("/revisions/stats-api--abc"):
            return {"properties": {"replicas": self.replicas}}
        return {}


@pytest.fixture
def league(tmp_path):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path / "league.db")
    build_test_league()
    yield tmp_path
    db.DATABASE_FILE = original


def run(tmp_path, **kwargs):
    """publish() with fakes, its state in tmp_path and its backtests in tmp_path/projections."""
    kwargs.setdefault("settings", SETTINGS)
    kwargs.setdefault("client_for", FakeContainer())
    kwargs.setdefault("management", FakeManagement())
    kwargs.setdefault("by_hand", True)
    (tmp_path / "projections").mkdir(exist_ok=True)
    return publish(state_file=tmp_path / "state.json", snapshot_file=tmp_path / "snapshot.db",
                   compact_file=tmp_path / "compact.db", lock_file=tmp_path / "lock.db",
                   projections_dir=tmp_path / "projections", **kwargs)


def write_backtest(tmp_path, name, results):
    (tmp_path / "projections").mkdir(exist_ok=True)
    (tmp_path / "projections" / name).write_text(json.dumps(results), encoding="utf-8")


def test_not_set_up_means_no_upload(tmp_path, monkeypatch):
    monkeypatch.delenv(azure_upload.UPLOAD_URL_SETTING, raising=False)
    monkeypatch.delenv(azure_upload.APP_ID_SETTING, raising=False)
    assert load_settings(env_file=tmp_path / "missing.env") is None
    monkeypatch.setenv(azure_upload.UPLOAD_URL_SETTING, SETTINGS.blob_url)
    assert load_settings(env_file=tmp_path / "missing.env") is None  # both are needed
    monkeypatch.setenv(azure_upload.APP_ID_SETTING, APP_ID + "/")
    assert load_settings(env_file=tmp_path / "missing.env") == SETTINGS


def test_uploads_a_copy_of_the_database_then_restarts(league):
    container, management = FakeContainer(), FakeManagement()
    assert run(league, client_for=container, management=management) == "uploaded"
    assert list(container.uploads) == [SETTINGS.blob_url]  # no backtest files, nothing else
    uploaded = container.uploads[SETTINGS.blob_url]
    copy = league / "uploaded.db"
    copy.write_bytes(uploaded)
    with sqlite3.connect(copy) as conn:
        assert conn.execute("SELECT COUNT(*) FROM games").fetchone()[0] > 0
        assert conn.execute("SELECT COUNT(*) FROM box_stats").fetchone()[0] > 0  # the compact copy
    assert ("POST", f"{APP_ID}/revisions/stats-api--abc/restart") in management.calls
    assert not (league / "snapshot.db").exists() and not (league / "compact.db").exists()
    assert json.loads((league / "state.json").read_text())["fingerprint"]["games"] > 0


def test_unchanged_data_is_not_uploaded_again(league):
    assert run(league) == "uploaded"
    container = FakeContainer()
    assert run(league, client_for=container) == "skipped"
    assert container.uploads == {}
    assert run(league, client_for=container, force=True) == "uploaded"


def test_new_data_is_uploaded(league):
    assert run(league) == "uploaded"
    with sqlite3.connect(db.DATABASE_FILE) as conn:
        conn.execute("DELETE FROM game_stats WHERE rowid = (SELECT MIN(rowid) FROM game_stats)")
    assert run(league) == "uploaded"


def test_a_new_injury_report_or_club_is_uploaded(league):
    # Neither adds a game: the injury report and the registered clubs count on their own.
    from database.schema import INJURY_REPORT_TABLE_SQL, create_tables
    create_tables()
    assert run(league) == "uploaded"
    with sqlite3.connect(db.DATABASE_FILE) as conn:
        conn.execute(INJURY_REPORT_TABLE_SQL)
        conn.execute("""INSERT INTO injury_report (competition, team_id, name, status, reported_at, source, source_url)
                        VALUES ('euroleague', 1, 'Some One', 'out', '2026-12-16T18:00:00Z', 'basketnews', 'x')""")
    assert run(league) == "uploaded"
    assert run(league) == "skipped"
    with sqlite3.connect(db.DATABASE_FILE) as conn:
        conn.execute("UPDATE players SET club_team_id = 1, club_since = '2026-11-04' "
                     "WHERE id = (SELECT MIN(id) FROM players)")
    assert run(league) == "uploaded"


def test_a_failed_upload_is_retried_next_time(league):
    with pytest.raises(RuntimeError):
        run(league, client_for=FakeContainer(fail=True))
    assert not (league / "state.json").exists()
    assert not (league / "snapshot.db").exists() and not (league / "compact.db").exists()
    assert run(league) == "uploaded"


def test_a_sleeping_app_is_not_restarted():
    management = FakeManagement(replicas=0)
    assert "asleep" in restart_app(APP_ID, management)
    assert all(method == "GET" for method, _ in management.calls)


def test_a_failed_restart_still_counts_as_uploaded(league):
    assert run(league, management=FakeManagement(fail=True)) == "uploaded"
    assert (league / "state.json").exists()


def test_backtests_go_up_next_to_the_database(league):
    write_backtest(league, "backtest.json", {"E": {"games": 10}})
    write_backtest(league, "player_backtest.json", {"leagues": {}})
    container = FakeContainer()
    assert run(league, client_for=container) == "uploaded"
    assert list(container.uploads) == [SETTINGS.blob_url, BACKTEST_URL, PLAYER_BACKTEST_URL]
    assert json.loads(container.uploads[BACKTEST_URL]) == {"E": {"games": 10}}
    assert set(json.loads((league / "state.json").read_text())["backtests"]) == {
        "backtest.json", "player_backtest.json"}


def test_a_rerun_backtest_goes_up_alone(league):
    write_backtest(league, "backtest.json", {"E": {"games": 10}})
    write_backtest(league, "player_backtest.json", {"leagues": {}})
    assert run(league) == "uploaded"
    write_backtest(league, "player_backtest.json", {"leagues": {"E": {}}})  # no new games, a new backtest
    container, management = FakeContainer(), FakeManagement()
    assert run(league, client_for=container, management=management) == "uploaded"
    assert list(container.uploads) == [PLAYER_BACKTEST_URL]
    assert ("POST", f"{APP_ID}/revisions/stats-api--abc/restart") in management.calls
    assert run(league) == "skipped"


def test_a_failed_backtest_upload_is_retried_alone(league):
    write_backtest(league, "backtest.json", {"E": {"games": 10}})
    with pytest.raises(RuntimeError):
        run(league, client_for=FakeContainer(fail={BACKTEST_URL}))
    state = json.loads((league / "state.json").read_text())
    assert state["fingerprint"] and state["backtests"] == {}  # the database went up, the backtest didn't
    container = FakeContainer()
    assert run(league, client_for=container) == "uploaded"
    assert list(container.uploads) == [BACKTEST_URL]


def test_an_older_state_file_keeps_its_database(league):
    """A state file from before the backtests were uploaded: only the backtest goes up."""
    assert run(league) == "uploaded"
    state_file = league / "state.json"
    state_file.write_text(json.dumps({"fingerprint": json.loads(state_file.read_text())["fingerprint"],
                                      "compact": True}))
    write_backtest(league, "backtest.json", {"E": {"games": 10}})
    container = FakeContainer()
    assert run(league, client_for=container) == "uploaded"
    assert list(container.uploads) == [BACKTEST_URL]


@pytest.mark.parametrize("force", [False, True])
def test_a_copy_too_big_for_the_server_is_never_sent(league, monkeypatch, force):
    monkeypatch.setattr(azure_upload, "MAX_UPLOAD_BYTES", 1000)
    container, management = FakeContainer(), FakeManagement()
    with pytest.raises(RuntimeError, match="nothing was sent"):
        run(league, client_for=container, management=management, force=force)
    assert not container.uploads and not management.calls and not (league / "state.json").exists()


def test_scheduled_jobs_wait_for_the_first_compact_upload_by_hand(league):
    # Also with the state an upload of the full database left behind.
    (league / "state.json").write_text(json.dumps({"fingerprint": azure_upload.data_fingerprint()}))
    container, management = FakeContainer(), FakeManagement()
    assert run(league, client_for=container, management=management, by_hand=False) == "paused"
    assert not container.uploads and not management.calls
    assert run(league, client_for=container) == "uploaded"  # by hand, though the data didn't change
    assert run(league, by_hand=False) == "skipped"
    assert run(league, by_hand=False, force=True) == "uploaded"


def test_two_uploads_never_run_together(tmp_path, monkeypatch):
    monkeypatch.setattr(azure_upload, "LOCK_WAIT_SECONDS", 0)
    with azure_upload.one_at_a_time(tmp_path / "lock.db"):
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            with azure_upload.one_at_a_time(tmp_path / "lock.db"):
                pass
    with azure_upload.one_at_a_time(tmp_path / "lock.db"):
        pass


# --- The NBA's own database ------------------------------------------------------

NBA_URL = "https://account.blob.core.windows.net/data/nba.db"


@pytest.fixture
def with_nba(league, monkeypatch):
    path = league / "nba.db"
    path.write_bytes(open(db.DATABASE_FILE, "rb").read())
    monkeypatch.setattr(db, "NBA_DATABASE_FILE", str(path))
    return league


def test_the_nba_goes_up_next_to_the_main_database(with_nba):
    container = FakeContainer()
    assert run(with_nba, client_for=container) == "uploaded"
    assert list(container.uploads) == [SETTINGS.blob_url, NBA_URL]
    (with_nba / "copy.db").write_bytes(container.uploads[NBA_URL])
    with sqlite3.connect(with_nba / "copy.db") as conn:
        assert conn.execute("SELECT COUNT(*) FROM box_stats").fetchone()[0] > 0
    assert run(with_nba) == "skipped"
    with sqlite3.connect(db.NBA_DATABASE_FILE) as conn:
        conn.execute("DELETE FROM game_stats WHERE rowid = (SELECT MIN(rowid) FROM game_stats)")
    again = FakeContainer()
    assert run(with_nba, client_for=again, by_hand=False) == "uploaded"
    assert list(again.uploads) == [NBA_URL]  # the main one didn't change


def test_the_nba_waits_for_its_first_upload_by_hand(with_nba):
    (with_nba / "state.json").write_text('{"compact": true}')
    container = FakeContainer()
    assert run(with_nba, client_for=container, by_hand=False) == "uploaded"
    assert list(container.uploads) == [SETTINGS.blob_url]


def test_a_failed_nba_upload_keeps_the_rest_and_is_retried(with_nba):
    management = FakeManagement()
    with pytest.raises(RuntimeError, match="refused"):
        run(with_nba, client_for=FakeContainer(fail={NBA_URL}), management=management)
    assert any(method == "POST" for method, _ in management.calls)  # what went up is loaded
    container = FakeContainer()
    assert run(with_nba, client_for=container) == "uploaded" and list(container.uploads) == [NBA_URL]


def test_an_nba_copy_too_big_is_never_sent(with_nba, monkeypatch):
    monkeypatch.setattr(azure_upload, "MAX_NBA_BYTES", 10)
    container = FakeContainer()
    with pytest.raises(RuntimeError, match="takes at most"):
        run(with_nba, client_for=container)
    assert NBA_URL not in container.uploads
