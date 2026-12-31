"""Downloading the database from Blob Storage, with a fake client (no Azure account needed)."""
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

import database.db as db
import database.remote as remote
from api.main import app
from database.remote import backtest_url, download_backtests, download_database
from tests.test_stat_query import build_test_league


class FakeDownload:
    def __init__(self, content):
        self.content = content

    def readinto(self, file):
        file.write(self.content)
        return len(self.content)


class FakeBlobClient:
    """Stands in for azure.storage.blob.BlobClient: download_blob() returns these bytes."""

    def __init__(self, content):
        self.content = content
        self.downloads = 0

    def download_blob(self, **kwargs):
        self.downloads += 1
        return FakeDownload(self.content)


@pytest.fixture(scope="module")
def league_bytes(tmp_path_factory):
    """The bytes of the hand-made test league's database file."""
    original = db.DATABASE_FILE
    path = tmp_path_factory.mktemp("source") / "league.db"
    db.DATABASE_FILE = str(path)
    try:
        build_test_league()
    finally:
        db.DATABASE_FILE = original
    return path.read_bytes()


def test_nothing_happens_without_the_setting(tmp_path, monkeypatch):
    monkeypatch.delenv(remote.BLOB_URL_SETTING, raising=False)
    assert download_database(target=tmp_path / "x.db", client=FakeBlobClient(b"")) is None
    assert not (tmp_path / "x.db").exists()


def test_download_replaces_the_database(tmp_path, league_bytes):
    target = tmp_path / "data" / "sports.db"
    client = FakeBlobClient(league_bytes)
    assert download_database("https://x/c/sports.db", target, client) == target
    assert client.downloads == 1 and target.read_bytes() == league_bytes
    assert not (tmp_path / "data" / "sports.db.partial").exists()


@pytest.mark.parametrize("content", [b"not a database", b""])
def test_a_bad_download_keeps_the_old_database(tmp_path, content):
    target = tmp_path / "sports.db"
    target.write_bytes(b"old copy")
    with pytest.raises(RuntimeError):
        download_database("https://x/c/sports.db", target, FakeBlobClient(content))
    assert target.read_bytes() == b"old copy"
    assert not (tmp_path / "sports.db.partial").exists()


def test_the_app_downloads_at_startup(tmp_path, league_bytes, monkeypatch):
    target = tmp_path / "sports.db"
    blobs = {"https://x/c/sports.db": league_bytes,
             "https://x/c/projections/backtest.json": b'{"E": {}}'}  # no player backtest up there
    monkeypatch.setenv(remote.BLOB_URL_SETTING, "https://x/c/sports.db")
    monkeypatch.setattr(remote, "blob_client", lambda url: MissingBlob() if url not in blobs else FakeBlobClient(blobs[url]))
    monkeypatch.setattr(remote, "PROJECTIONS_DIR", tmp_path / "projections")
    monkeypatch.setattr(db, "DATABASE_FILE", str(target))
    with TestClient(app) as client:  # `with` runs the startup step
        assert target.exists()
        assert client.get("/health").json()["latest_games"]
    assert sqlite3.connect(target).execute("SELECT COUNT(*) FROM games").fetchone()[0] > 0
    assert sorted(p.name for p in (tmp_path / "projections").iterdir()) == ["backtest.json"]


class MissingBlob:
    """A blob that isn't there (the real client raises ResourceNotFoundError)."""

    def download_blob(self, **kwargs):
        raise LookupError("The specified blob does not exist.")


def test_backtest_blobs_sit_next_to_the_database():
    assert backtest_url("https://a.blob.core.windows.net/data/sports_analytics.db", "backtest.json") == \
        "https://a.blob.core.windows.net/data/projections/backtest.json"


def test_backtests_download_without_stopping_on_a_bad_one(tmp_path, monkeypatch):
    monkeypatch.delenv(remote.BLOB_URL_SETTING, raising=False)
    assert download_backtests(target_dir=tmp_path) == []  # not on Azure: nothing to do
    (tmp_path / "player_backtest.json").write_text('{"older": true}', encoding="utf-8")
    blobs = {"https://x/c/projections/backtest.json": FakeBlobClient(b'{"E": {"games": 3}}'),
             "https://x/c/projections/player_backtest.json": FakeBlobClient(b"<html>not json")}
    assert download_backtests("https://x/c/sports.db", tmp_path, blobs.get) == ["backtest.json"]
    assert json.loads((tmp_path / "backtest.json").read_text()) == {"E": {"games": 3}}
    assert json.loads((tmp_path / "player_backtest.json").read_text()) == {"older": True}  # kept
    assert not list(tmp_path.glob("*.partial"))
    assert download_backtests("https://x/c/sports.db", tmp_path / "new", lambda url: MissingBlob()) == []


def test_the_nba_downloads_too_but_never_stops_the_app(tmp_path, league_bytes, monkeypatch):
    monkeypatch.delenv(remote.BLOB_URL_SETTING, raising=False)
    assert remote.download_nba() is None  # not on Azure
    target = tmp_path / "nba.db"
    assert remote.nba_url("https://x/c/sports.db") == "https://x/c/nba.db"
    assert remote.download_nba("https://x/c/sports.db", target, MissingBlob()) is None and not target.exists()
    assert remote.download_nba("https://x/c/sports.db", target, FakeBlobClient(b"broken")) is None and not target.exists()
    assert remote.download_nba("https://x/c/sports.db", target, FakeBlobClient(league_bytes)) == target
    assert target.read_bytes() == league_bytes
