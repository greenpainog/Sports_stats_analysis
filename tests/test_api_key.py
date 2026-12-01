"""The X-API-Key check that protects the app on Azure (off when SPORTS_API_KEY isn't set)."""
import pytest
from fastapi.testclient import TestClient

import database.db as db
from api.main import API_KEY_SETTING, app
from tests.test_stat_query import build_test_league

QUERY = {"stats": ["total_rebounds"], "player": "Sam Shooter"}


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path_factory.mktemp("key") / "league.db")
    build_test_league()
    yield TestClient(app)
    db.DATABASE_FILE = original


def test_no_key_setting_means_no_check(client, monkeypatch):
    monkeypatch.delenv(API_KEY_SETTING, raising=False)
    assert client.post("/query", json=QUERY).status_code == 200


def test_with_a_key_setting_requests_need_the_key(client, monkeypatch):
    monkeypatch.setenv(API_KEY_SETTING, "right-key")
    assert client.post("/query", json=QUERY).status_code == 401
    assert client.post("/query", json=QUERY, headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.post("/query", json=QUERY, headers={"X-API-Key": "right-key"}).status_code == 200


def test_health_and_docs_stay_open(client, monkeypatch):
    monkeypatch.setenv(API_KEY_SETTING, "right-key")
    assert client.get("/health").status_code == 200  # Azure's probes call it without a key
    assert client.get("/docs").status_code == 200
    assert "X-API-Key" in client.get("/openapi.json").text  # the Authorize button in /docs
