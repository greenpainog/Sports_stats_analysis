"""Downloading the database from Blob Storage, with a fake client (no Azure account needed)."""
import sqlite3

import pytest
from fastapi.testclient import TestClient

import database.db as db
import database.remote as remote
from api.main import app
from database.remote import download_database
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
    monkeypatch.setenv(remote.BLOB_URL_SETTING, "https://x/c/sports.db")
    monkeypatch.setattr(remote, "blob_client", lambda url: FakeBlobClient(league_bytes))
    monkeypatch.setattr(db, "DATABASE_FILE", str(target))
    with TestClient(app) as client:  # `with` runs the startup step
        assert target.exists()
        assert client.get("/health").json()["latest_games"]
    assert sqlite3.connect(target).execute("SELECT COUNT(*) FROM games").fetchone()[0] > 0
