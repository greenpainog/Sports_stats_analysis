"""The public site's access rules (off when SPORTS_API_KEY isn't set): reads are open, the rest needs
the key (a header, or the browser's sign-in cookie). Also the /api prefix and the web app's files."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import database.db as db
from api.accounts import SqliteAccounts
from api.main import API_KEY_SETTING, SESSION_COOKIE, ApiPrefix, add_web_app, app, get_accounts
from tests.test_stat_query import build_test_league

QUERY = {"stats": ["total_rebounds"], "player": "Sam Shooter"}


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path_factory.mktemp("key") / "league.db")
    build_test_league()
    app.dependency_overrides[get_accounts] = lambda: SqliteAccounts(":memory:")  # not data/accounts.db
    yield TestClient(app)
    app.dependency_overrides.pop(get_accounts, None)
    db.DATABASE_FILE = original


def test_no_key_setting_means_no_check(client, monkeypatch):
    monkeypatch.delenv(API_KEY_SETTING, raising=False)
    assert client.post("/query", json=QUERY).status_code == 200


def test_with_a_key_setting_posts_need_the_key(client, monkeypatch):
    monkeypatch.setenv(API_KEY_SETTING, "right-key")
    assert client.post("/query", json=QUERY).status_code == 401
    assert client.post("/query", json=QUERY, headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.post("/query", json=QUERY, headers={"X-API-Key": "right-key"}).status_code == 200


def test_health_and_docs_stay_open(client, monkeypatch):
    monkeypatch.setenv(API_KEY_SETTING, "right-key")
    assert client.get("/health").status_code == 200  # Azure's probes call it without a key
    assert client.get("/docs").status_code == 200
    assert "X-API-Key" in client.get("/openapi.json").text  # the Authorize button in /docs


def test_reads_are_open_on_the_public_site(client, monkeypatch):
    monkeypatch.setenv(API_KEY_SETTING, "right-key")
    assert client.get("/resolve/player", params={"name": "Sam Shooter"}).status_code == 200
    assert client.get("/api/resolve/player", params={"name": "Sam Shooter"}).status_code == 200
    assert client.post("/api/ask", json={"question": "x"}).status_code == 401  # search costs money: key only
    assert client.delete("/injuries/teams/1").status_code == 401  # writes too


def test_signing_in_sets_a_cookie_that_works_like_the_key(monkeypatch, client):
    monkeypatch.setenv(API_KEY_SETTING, "right-key")
    browser = TestClient(app)
    assert browser.get("/api/session").json() == {"public": True, "signed_in": False, "accounts": True,
                                                  "account": None, "nba": False}
    assert browser.post("/api/session", json={"key": "wrong"}).status_code == 401
    answer = browser.post("/api/session", json={"key": "right-key"})
    assert answer.json()["signed_in"] is True and answer.json()["public"] is True
    cookie = answer.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "right-key" not in cookie
    assert browser.get("/api/session").json()["signed_in"] is True
    assert browser.post("/query", json=QUERY).status_code == 200
    browser.delete("/api/session")
    assert browser.post("/query", json=QUERY).status_code == 401
    browser.cookies.set(SESSION_COOKIE, "made-up")
    assert browser.post("/query", json=QUERY).status_code == 401


def test_session_on_a_pc_without_a_key(client, monkeypatch):
    monkeypatch.delenv(API_KEY_SETTING, raising=False)
    assert client.get("/session").json() == {"public": False, "signed_in": True, "accounts": True, "account": None, "nba": False}


def test_the_web_app_files_and_pages(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<div id=app></div>")
    (tmp_path / "assets" / "index-abc.js").write_text("console.log(1)")
    (tmp_path.parent / "secret.txt").write_text("no")
    site = FastAPI()
    site.add_middleware(ApiPrefix)

    @site.get("/games")
    def games():
        return {"games": []}

    add_web_app(site, tmp_path)
    web = TestClient(site)
    assert web.get("/api/games").json() == {"games": []}
    assert web.get("/games").json() == {"games": []}  # scripts keep the short paths
    page = web.get("/player/12")
    assert page.text == "<div id=app></div>" and page.headers["cache-control"] == "no-cache"
    assert web.get("/").text == "<div id=app></div>"
    assert web.head("/").status_code == 200  # uptime checks
    asset = web.get("/assets/index-abc.js")
    assert asset.text == "console.log(1)" and "immutable" in asset.headers["cache-control"]
    assert web.get("/api/nothing-here").status_code == 404  # a wrong API path is not the page
    assert web.get("/assets/..%2f..%2fsecret.txt").text == "<div id=app></div>"  # nothing outside the folder
