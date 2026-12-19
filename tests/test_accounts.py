"""User accounts (api/accounts.py): hashed passwords, sign-up and sign-in, sessions, the admin
command, and what an account may do on the public site."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import database.db as db
from api import accounts
from api.main import ACCOUNT_COOKIE, API_KEY_SETTING, app, get_accounts
from scripts import create_admin
from tests.test_stat_query import build_test_league

QUERY = {"stats": ["total_rebounds"], "player": "Sam Shooter"}
NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
PASSWORD = "correct horse battery"


@pytest.fixture(autouse=True)
def cheap_hashing(monkeypatch):
    """The real cost (2^17) takes a fraction of a second per hash: too slow for many tests."""
    monkeypatch.setattr(accounts, "SCRYPT_N", 2 ** 10)
    accounts.SIGN_IN_LIMIT.clear()
    accounts.SIGN_UP_LIMIT.clear()


@pytest.fixture
def store():
    return accounts.SqliteAccounts(":memory:")


# --- Passwords ---------------------------------------------------------------------------

def test_a_hash_checks_the_password_but_never_holds_it():
    first, second = accounts.hash_password(PASSWORD), accounts.hash_password(PASSWORD)
    assert first != second  # each gets its own salt
    assert PASSWORD not in first and first.startswith("scrypt$1024$8$1$")
    assert accounts.verify_password(PASSWORD, first)
    assert not accounts.verify_password(PASSWORD + "!", first)
    assert not accounts.verify_password(PASSWORD, "not a hash")


def test_a_hash_keeps_working_after_the_cost_changes(monkeypatch):
    old = accounts.hash_password(PASSWORD)
    monkeypatch.setattr(accounts, "SCRYPT_N", 2 ** 11)
    assert accounts.verify_password(PASSWORD, old)


# --- Sign-up and sign-in -----------------------------------------------------------------

def test_sign_up_checks_the_email_and_the_password(store):
    with pytest.raises(accounts.AccountError, match="email"):
        accounts.sign_up(store, "not-an-email", PASSWORD)
    with pytest.raises(accounts.AccountError, match="at least 10"):
        accounts.sign_up(store, "fan@example.com", "short")
    user = accounts.sign_up(store, "  Fan@Example.com ", PASSWORD, NOW)
    assert user["email"] == "fan@example.com" and user["role"] == accounts.USER
    with pytest.raises(accounts.AccountError) as taken:
        accounts.sign_up(store, "FAN@example.com", PASSWORD)
    assert taken.value.status == 409


def test_sign_in_and_the_lock_after_five_wrong_passwords(store):
    accounts.sign_up(store, "fan@example.com", PASSWORD)
    assert accounts.sign_in(store, "FAN@example.com", PASSWORD, NOW)["email"] == "fan@example.com"
    with pytest.raises(accounts.AccountError, match="Wrong email or password"):
        accounts.sign_in(store, "nobody@example.com", PASSWORD, NOW)  # the same answer as a wrong password
    for _ in range(accounts.MAX_FAILURES):
        with pytest.raises(accounts.AccountError) as wrong:
            accounts.sign_in(store, "fan@example.com", "wrong password", NOW)
        assert wrong.value.status == 401
    with pytest.raises(accounts.AccountError) as locked:
        accounts.sign_in(store, "fan@example.com", PASSWORD, NOW + timedelta(minutes=5))  # even the right one
    assert locked.value.status == 429
    later = NOW + timedelta(minutes=accounts.LOCK_MINUTES + 1)
    assert accounts.sign_in(store, "fan@example.com", PASSWORD, later)
    assert store.get_user("fan@example.com")["locked_until"] == ""


def test_sessions_keep_only_the_tokens_hash_and_expire(store):
    accounts.sign_up(store, "fan@example.com", PASSWORD)
    token = accounts.start_session(store, "fan@example.com", NOW)
    assert accounts.session_user(store, token, NOW)["email"] == "fan@example.com"
    dump = "".join(row[1] + row[2] for row in store._conn.execute("SELECT * FROM entities"))
    assert token not in dump and PASSWORD not in dump
    assert accounts.session_user(store, "made-up", NOW) is None
    assert accounts.session_user(store, token, NOW + timedelta(days=accounts.SESSION_DAYS + 1)) is None
    assert store.get_session(token) is None  # an expired session is removed
    token = accounts.start_session(store, "fan@example.com", NOW)
    accounts.end_session(store, token)
    assert accounts.session_user(store, token, NOW) is None


def test_the_limiter_counts_tries_per_address():
    limiter = accounts.Limiter(2, 60)
    assert limiter.allow("a", 0) and limiter.allow("a", 1)
    assert not limiter.allow("a", 2)
    assert limiter.allow("b", 2)
    assert limiter.allow("a", 61)


# --- The admin command -------------------------------------------------------------------

def test_create_admin_makes_or_promotes_an_account(store, capsys):
    secrets_typed = iter([PASSWORD, PASSWORD])
    code = create_admin.main([], ask=lambda _: "Owner@Example.com", ask_secret=lambda _: next(secrets_typed),
                             store=store)
    assert code == 0 and "Created" in capsys.readouterr().out
    assert store.get_user("owner@example.com")["role"] == accounts.ADMIN
    accounts.sign_up(store, "fan@example.com", PASSWORD)
    assert accounts.create_admin(store, "fan@example.com", "another long password") is False
    assert store.get_user("fan@example.com")["role"] == accounts.ADMIN
    assert accounts.sign_in(store, "fan@example.com", "another long password")


def test_create_admin_refuses_passwords_that_differ_or_are_short(store, capsys):
    typed = iter([PASSWORD, PASSWORD + "x"])
    assert create_admin.main([], ask=lambda _: "owner@example.com", ask_secret=lambda _: next(typed), store=store) == 1
    typed = iter(["short", "short"])
    assert create_admin.main([], ask=lambda _: "owner@example.com", ask_secret=lambda _: next(typed), store=store) == 1
    assert store.get_user("owner@example.com") is None
    assert PASSWORD not in capsys.readouterr().err


def test_the_azure_table_url_comes_from_the_upload_setting():
    env = {"SPORTS_UPLOAD_BLOB_URL": "https://statsdata123.blob.core.windows.net/data/sports_analytics.db"}
    assert create_admin.azure_table_url(env) == "https://statsdata123.table.core.windows.net/accounts"
    assert create_admin.azure_table_url({accounts.ACCOUNTS_URL_SETTING: "https://x/t"}) == "https://x/t"
    with pytest.raises(SystemExit):
        create_admin.azure_table_url({})


# --- Table Storage -----------------------------------------------------------------------

class FakeTable:
    """The TableClient calls TableAccounts uses, in memory."""

    def __init__(self):
        self.rows = {}

    def get_entity(self, partition, row):
        from azure.core.exceptions import ResourceNotFoundError

        if (partition, row) not in self.rows:
            raise ResourceNotFoundError("no such entity")
        return {"PartitionKey": partition, "RowKey": row, **self.rows[(partition, row)]}

    def create_entity(self, entity):
        from azure.core.exceptions import ResourceExistsError

        key = (entity["PartitionKey"], entity["RowKey"])
        if key in self.rows:
            raise ResourceExistsError("exists")
        self.upsert_entity(entity)

    def update_entity(self, entity, mode):
        key = (entity["PartitionKey"], entity["RowKey"])
        self.get_entity(*key)
        self.rows[key].update({k: v for k, v in entity.items() if k not in ("PartitionKey", "RowKey")})

    def upsert_entity(self, entity, mode=None):
        self.rows[(entity["PartitionKey"], entity["RowKey"])] = {
            k: v for k, v in entity.items() if k not in ("PartitionKey", "RowKey")}

    def delete_entity(self, partition, row):
        self.rows.pop((partition, row), None)


def test_the_table_store_does_what_the_file_store_does():
    store = accounts.TableAccounts("unused", client=FakeTable())
    accounts.sign_up(store, "Fan@example.com", PASSWORD)
    with pytest.raises(accounts.AccountError):
        accounts.sign_up(store, "fan@example.com", PASSWORD)
    with pytest.raises(accounts.AccountError):
        accounts.sign_in(store, "fan@example.com", "wrong password", NOW)
    assert store.get_user("fan@example.com")["failed_attempts"] == 1
    token = accounts.start_session(store, "fan@example.com", NOW)
    assert accounts.session_user(store, token, NOW)["role"] == accounts.USER
    accounts.end_session(store, token)
    assert accounts.session_user(store, token, NOW) is None
    assert all("@" not in row for _, row in store.table.rows)  # keys are hashes, not emails


def test_the_store_depends_on_where_the_app_runs(tmp_path):
    assert accounts.account_store(None, public=True) is None  # never a file inside the container
    assert isinstance(accounts.account_store(None, public=False, local_file=tmp_path / "a.db"),
                      accounts.SqliteAccounts)


# --- The API -----------------------------------------------------------------------------

@pytest.fixture(scope="module")
def league(tmp_path_factory):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path_factory.mktemp("accounts") / "league.db")
    build_test_league()
    yield
    db.DATABASE_FILE = original


@pytest.fixture
def public_site(league, store, monkeypatch):
    monkeypatch.setenv(API_KEY_SETTING, "right-key")
    app.dependency_overrides[get_accounts] = lambda: store
    yield store
    app.dependency_overrides.pop(get_accounts, None)


def test_signing_up_signs_in_but_a_user_cant_search_yet(public_site):
    browser = TestClient(app)
    assert browser.get("/api/session").json() == {"public": True, "signed_in": False, "accounts": True,
                                                  "account": None}
    answer = browser.post("/api/account/sign-up", json={"email": "Fan@example.com", "password": PASSWORD})
    assert answer.status_code == 200
    assert answer.json()["account"] == {"email": "fan@example.com", "role": "user"}
    assert answer.json()["signed_in"] is False
    cookie = answer.headers["set-cookie"]
    assert cookie.startswith(ACCOUNT_COOKIE) and "HttpOnly" in cookie and "SameSite=strict" in cookie
    assert PASSWORD not in cookie
    assert browser.post("/query", json=QUERY).status_code == 403
    assert browser.get("/api/session").json()["account"]["email"] == "fan@example.com"

    browser.delete("/api/session")
    assert browser.get("/api/session").json()["account"] is None
    assert browser.post("/query", json=QUERY).status_code == 401


def test_the_admin_account_searches_like_the_owners_key(public_site):
    accounts.create_admin(public_site, "owner@example.com", PASSWORD)
    browser = TestClient(app)
    assert browser.post("/api/account/sign-in", json={"email": "owner@example.com", "password": "wrong one!"}
                        ).status_code == 401
    answer = browser.post("/api/account/sign-in", json={"email": "owner@example.com", "password": PASSWORD})
    assert answer.json()["signed_in"] is True and answer.json()["account"]["role"] == "admin"
    assert browser.post("/query", json=QUERY).status_code == 200


def test_sign_up_errors_and_the_per_address_limit(public_site):
    browser = TestClient(app)
    assert browser.post("/api/account/sign-up", json={"email": "x@example.com", "password": "short"}
                        ).json()["detail"].startswith("The password needs")
    for number in range(accounts.SIGN_UP_LIMIT.limit - 1):
        assert browser.post("/api/account/sign-up",
                            json={"email": f"fan{number}@example.com", "password": PASSWORD}).status_code == 200
    assert browser.post("/api/account/sign-up", json={"email": "late@example.com", "password": PASSWORD}
                        ).status_code == 429


def test_accounts_switched_off_answer_503(league, monkeypatch):
    monkeypatch.setenv(API_KEY_SETTING, "right-key")
    app.dependency_overrides[get_accounts] = lambda: None
    try:
        browser = TestClient(app)
        assert browser.get("/api/session").json()["accounts"] is False
        assert browser.post("/api/account/sign-in", json={"email": "a@b.co", "password": PASSWORD}
                            ).status_code == 503
    finally:
        app.dependency_overrides.pop(get_accounts, None)
