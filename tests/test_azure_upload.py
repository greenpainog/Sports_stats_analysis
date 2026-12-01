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


class FakeBlobClient:
    """Stands in for BlobClient: keeps what upload_blob() was given."""

    def __init__(self, fail=False):
        self.uploads = []
        self.fail = fail

    def upload_blob(self, data, overwrite=False, **kwargs):
        if self.fail:
            raise RuntimeError("upload refused")
        assert overwrite
        self.uploads.append(data.read())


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
    kwargs.setdefault("settings", SETTINGS)
    kwargs.setdefault("blob_client", FakeBlobClient())
    kwargs.setdefault("management", FakeManagement())
    return publish(state_file=tmp_path / "state.json", snapshot_file=tmp_path / "snapshot.db", **kwargs)


def test_not_set_up_means_no_upload(tmp_path, monkeypatch):
    monkeypatch.delenv(azure_upload.UPLOAD_URL_SETTING, raising=False)
    monkeypatch.delenv(azure_upload.APP_ID_SETTING, raising=False)
    assert load_settings(env_file=tmp_path / "missing.env") is None
    monkeypatch.setenv(azure_upload.UPLOAD_URL_SETTING, SETTINGS.blob_url)
    assert load_settings(env_file=tmp_path / "missing.env") is None  # both are needed
    monkeypatch.setenv(azure_upload.APP_ID_SETTING, APP_ID + "/")
    assert load_settings(env_file=tmp_path / "missing.env") == SETTINGS


def test_uploads_a_copy_of_the_database_then_restarts(league):
    blob, management = FakeBlobClient(), FakeManagement()
    assert run(league, blob_client=blob, management=management) == "uploaded"
    (uploaded,) = blob.uploads
    copy = league / "uploaded.db"
    copy.write_bytes(uploaded)
    with sqlite3.connect(copy) as conn:
        assert conn.execute("SELECT COUNT(*) FROM games").fetchone()[0] > 0
    assert ("POST", f"{APP_ID}/revisions/stats-api--abc/restart") in management.calls
    assert not (league / "snapshot.db").exists()
    assert json.loads((league / "state.json").read_text())["fingerprint"]["games"] > 0


def test_unchanged_data_is_not_uploaded_again(league):
    assert run(league) == "uploaded"
    blob = FakeBlobClient()
    assert run(league, blob_client=blob) == "skipped"
    assert blob.uploads == []
    assert run(league, blob_client=blob, force=True) == "uploaded"


def test_new_data_is_uploaded(league):
    assert run(league) == "uploaded"
    with sqlite3.connect(db.DATABASE_FILE) as conn:
        conn.execute("DELETE FROM game_stats WHERE rowid = (SELECT MIN(rowid) FROM game_stats)")
    assert run(league) == "uploaded"


def test_a_failed_upload_is_retried_next_time(league):
    with pytest.raises(RuntimeError):
        run(league, blob_client=FakeBlobClient(fail=True))
    assert not (league / "state.json").exists()
    assert not (league / "snapshot.db").exists()
    assert run(league) == "uploaded"


def test_a_sleeping_app_is_not_restarted():
    management = FakeManagement(replicas=0)
    assert "asleep" in restart_app(APP_ID, management)
    assert all(method == "GET" for method, _ in management.calls)


def test_a_failed_restart_still_counts_as_uploaded(league):
    assert run(league, management=FakeManagement(fail=True)) == "uploaded"
    assert (league / "state.json").exists()
