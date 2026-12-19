"""User accounts on the public site: sign up and sign in with an email and a password.

Passwords are hashed with scrypt (Python's own hashlib), each with its own random salt. A hash
can't be turned back into the password, so nobody, the site's owner included, can read one: the
site can only check whether a typed password gives the same hash. Signing in gives the browser a
random session token in a cookie its scripts can't read; the store keeps only the token's SHA-256,
so a copy of the store can't be used to sign in either.

Where accounts are kept:
    SPORTS_ACCOUNTS_URL  https://<account>.table.core.windows.net/accounts
Set (Azure): a Table Storage table, which survives restarts and the daily database uploads (the
stats database is replaced by each upload, so accounts can't live there). The app signs in as its
managed identity, like database/remote.py.
Not set, on a PC: data/accounts.db, a small SQLite file (git-ignored).
Not set on the public site: accounts are switched off. Never a file inside the container, which is
wiped on every restart.

Roles: "admin" (the owner, created on the PC with `python -m scripts.create_admin`; searches
without limit) and "user" (anyone who signs up). A user's plan is an allowance of the LLM's tokens
per calendar week (from Monday, UTC) or month: each search adds what its LLM calls used, and once the
allowance is spent, search waits for the next period. New accounts get FREE_PLAN; the admin page
changes a plan, sets a new password or deletes an account.
"""
import base64
import hashlib
import json
import re
import secrets
import sqlite3
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

import database.db as db

ACCOUNTS_URL_SETTING = "SPORTS_ACCOUNTS_URL"
LOCAL_FILE = Path(db.PROJECT_ROOT) / "data" / "accounts.db"

ADMIN, USER = "admin", "user"
MIN_PASSWORD, MAX_PASSWORD = 10, 128
MAX_EMAIL = 254
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SESSION_DAYS = 30

WEEK, MONTH = "week", "month"
PERIODS = (WEEK, MONTH)
FREE_PLAN = {"plan_period": WEEK, "plan_tokens": 50_000}
MAX_PLAN_TOKENS = 100_000_000
# A search whose LLM reported no usage still counts this much, so nothing is free by accident.
MIN_CHARGE = 500
MAX_FAILURES = 5  # wrong passwords in a row before the account waits LOCK_MINUTES
LOCK_MINUTES = 15

# scrypt's cost (OWASP's recommendation: N=2^17, r=8, p=1, about 128 MB and a fraction of a second
# per hash). The numbers are saved in each hash, so they can be raised later without breaking old ones.
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 17, 8, 1
# At most two hashes at a time: each takes 128 MB, and the app has 1 GB.
_hashing = threading.BoundedSemaphore(2)


class AccountError(Exception):
    """A request we refuse, with the HTTP status to answer and a message the person can act on."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class AccountExists(Exception):
    pass


# --- Passwords ---------------------------------------------------------------------------

def _b64(data):
    return base64.b64encode(data).decode()


def _scrypt(password, salt, n, r, p):
    with _hashing:
        return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32,
                              maxmem=256 * 1024 * 1024)


def hash_password(password):
    """'scrypt$N$r$p$salt$hash': everything needed to check a password later, but not the password."""
    salt = secrets.token_bytes(16)
    digest = _scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password, stored):
    try:
        name, n, r, p, salt, digest = stored.split("$")
        if name != "scrypt":
            return False
        computed = _scrypt(password, base64.b64decode(salt), int(n), int(r), int(p))
    except (ValueError, TypeError):
        return False
    # compare_digest takes the same time however much matches (no timing hints).
    return secrets.compare_digest(computed, base64.b64decode(digest))


_dummy_hash = None


def _waste_a_check(password):
    """For an unknown email: take as long as a real check, so timing doesn't tell which emails exist."""
    global _dummy_hash
    if _dummy_hash is None or f"${SCRYPT_N}$" not in _dummy_hash:
        _dummy_hash = hash_password(secrets.token_hex(8))
    verify_password(password, _dummy_hash)


# --- Rules -------------------------------------------------------------------------------

def normalize_email(email):
    return (email or "").strip().lower()


def check_email(email):
    if len(email) > MAX_EMAIL or not EMAIL.match(email):
        raise AccountError(400, "That doesn't look like an email address.")


def check_password(password):
    if len(password or "") < MIN_PASSWORD:
        raise AccountError(400, f"The password needs at least {MIN_PASSWORD} characters.")
    if len(password) > MAX_PASSWORD:
        raise AccountError(400, f"The password can have at most {MAX_PASSWORD} characters.")


def _iso(moment):
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def _user_key(email):
    # Table Storage keys can't hold some characters an email may have ('#', '?', '/'), so a hash.
    return hashlib.sha256(normalize_email(email).encode()).hexdigest()


def _token_key(token):
    return hashlib.sha256(token.encode()).hexdigest()


# --- Stores ------------------------------------------------------------------------------
# Both stores keep the same records: users (partition "user") and sessions ("session"), each a
# flat dict of strings and ints. They differ only in the five calls at the bottom of each class.

class _Store:
    def get_user(self, email):
        return self._get("user", _user_key(email))

    def add_user(self, user):
        self._insert("user", _user_key(user["email"]), user)

    def update_user(self, email, **fields):
        self._merge("user", _user_key(email), fields)

    def save_user(self, user):
        """Create or replace (the admin command: a new admin, or a new password for one)."""
        self._upsert("user", _user_key(user["email"]), user)

    def add_session(self, token, email, expires):
        self._insert("session", _token_key(token), {"email": email, "expires": _iso(expires)})

    def get_session(self, token):
        return self._get("session", _token_key(token))

    def delete_session(self, token):
        self._delete("session", _token_key(token))

    def list_users(self):
        return self._list("user")

    def delete_user(self, email):
        self._delete("user", _user_key(email))


class SqliteAccounts(_Store):
    """A SQLite file on a PC (or ':memory:' in tests)."""

    def __init__(self, path=LOCAL_FILE):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.execute("""CREATE TABLE IF NOT EXISTS entities (
            partition TEXT NOT NULL, row TEXT NOT NULL, data TEXT NOT NULL,
            PRIMARY KEY (partition, row))""")
        self._conn.commit()

    def _get(self, partition, row):
        with self._lock:
            found = self._conn.execute("SELECT data FROM entities WHERE partition = ? AND row = ?",
                                       (partition, row)).fetchone()
        return json.loads(found[0]) if found else None

    def _insert(self, partition, row, data):
        with self._lock:
            try:
                self._conn.execute("INSERT INTO entities VALUES (?, ?, ?)", (partition, row, json.dumps(data)))
            except sqlite3.IntegrityError:
                raise AccountExists() from None
            self._conn.commit()

    def _merge(self, partition, row, fields):
        with self._lock:
            found = self._conn.execute("SELECT data FROM entities WHERE partition = ? AND row = ?",
                                       (partition, row)).fetchone()
            if found:
                data = {**json.loads(found[0]), **fields}
                self._conn.execute("UPDATE entities SET data = ? WHERE partition = ? AND row = ?",
                                   (json.dumps(data), partition, row))
                self._conn.commit()

    def _upsert(self, partition, row, data):
        with self._lock:
            self._conn.execute("INSERT OR REPLACE INTO entities VALUES (?, ?, ?)",
                               (partition, row, json.dumps(data)))
            self._conn.commit()

    def _delete(self, partition, row):
        with self._lock:
            self._conn.execute("DELETE FROM entities WHERE partition = ? AND row = ?", (partition, row))
            self._conn.commit()

    def _list(self, partition):
        with self._lock:
            rows = self._conn.execute("SELECT data FROM entities WHERE partition = ?", (partition,)).fetchall()
        return [json.loads(data) for (data,) in rows]


class TableAccounts(_Store):
    """An Azure Table Storage table."""

    def __init__(self, table_url, client=None, credential=None):
        if client is None:
            from azure.data.tables import TableClient
            from azure.identity import DefaultAzureCredential

            endpoint, _, name = table_url.rstrip("/").rpartition("/")
            client = TableClient(endpoint, name, credential=credential or DefaultAzureCredential())
        self.table = client

    @staticmethod
    def _plain(entity):
        return {k: v for k, v in dict(entity).items() if k not in ("PartitionKey", "RowKey")}

    def _get(self, partition, row):
        from azure.core.exceptions import ResourceNotFoundError

        try:
            return self._plain(self.table.get_entity(partition, row))
        except ResourceNotFoundError:
            return None

    def _insert(self, partition, row, data):
        from azure.core.exceptions import ResourceExistsError

        try:
            self.table.create_entity({"PartitionKey": partition, "RowKey": row, **data})
        except ResourceExistsError:
            raise AccountExists() from None

    def _merge(self, partition, row, fields):
        from azure.core.exceptions import ResourceNotFoundError
        from azure.data.tables import UpdateMode

        try:
            self.table.update_entity({"PartitionKey": partition, "RowKey": row, **fields}, mode=UpdateMode.MERGE)
        except ResourceNotFoundError:
            pass

    def _upsert(self, partition, row, data):
        from azure.data.tables import UpdateMode

        self.table.upsert_entity({"PartitionKey": partition, "RowKey": row, **data}, mode=UpdateMode.REPLACE)

    def _delete(self, partition, row):
        self.table.delete_entity(partition, row)  # no error if it's already gone

    def _list(self, partition):
        found = self.table.query_entities("PartitionKey eq @p", parameters={"p": partition})
        return [self._plain(entity) for entity in found]


def account_store(table_url=None, public=False, local_file=LOCAL_FILE):
    """The table when SPORTS_ACCOUNTS_URL is set; on a PC the local file; on the public site
    without the setting, None (accounts switched off)."""
    if table_url:
        return TableAccounts(table_url)
    return None if public else SqliteAccounts(local_file)


# --- Signing up and in -------------------------------------------------------------------

def _now(now):
    return now or datetime.now(timezone.utc)


def public_user(user, now=None):
    return {"email": user["email"], "role": user["role"], "plan": usage(user, now)}


# --- Plans and token allowances ----------------------------------------------------------

def period_start(period, now=None):
    """Monday 00:00 UTC of this week, or the 1st of this month."""
    now = _now(now).astimezone(timezone.utc)
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return day.replace(day=1) if period == MONTH else day - timedelta(days=day.weekday())


def period_end(period, start):
    if period == MONTH:
        return start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
    return start + timedelta(days=7)


def usage(user, now=None):
    """{period, tokens, used, left, resets_at} for a user's plan this period; None for an admin (no limit)."""
    if user.get("role") == ADMIN:
        return None
    period = user.get("plan_period") or FREE_PLAN["plan_period"]
    tokens = int(user.get("plan_tokens", FREE_PLAN["plan_tokens"]))
    start = period_start(period, now)
    used = int(user.get("used_tokens") or 0) if user.get("period_start") == _iso(start) else 0
    return {"period": period, "tokens": tokens, "used": used, "left": max(tokens - used, 0),
            "resets_at": _iso(period_end(period, start))}


def check_allowance(user, now=None):
    """Raise when a user's allowance for this period is spent (an admin always may)."""
    plan = usage(user, now)
    if plan is not None and plan["left"] <= 0:
        when = datetime.fromisoformat(plan["resets_at"]).strftime("%a %d %b")
        raise AccountError(429, f"You've used this {plan['period']}'s search allowance. It renews on {when}.")


_charging = threading.Lock()


def charge(store, email, tokens, now=None):
    """Add a search's tokens to a user's use this period (at least MIN_CHARGE). Admins aren't counted."""
    with _charging:
        user = store.get_user(email)
        plan = usage(user, now) if user else None
        if plan is None:
            return
        start = period_start(plan["period"], now)
        store.update_user(email, used_tokens=plan["used"] + max(int(tokens or 0), MIN_CHARGE),
                          period_start=_iso(start))


def _existing(store, email):
    user = store.get_user(email)
    if user is None:
        raise AccountError(404, "No account with that email.")
    return user


def set_plan(store, email, period, tokens):
    _existing(store, email)
    if period not in PERIODS:
        raise AccountError(400, "The plan's period is week or month.")
    if not 0 <= int(tokens) <= MAX_PLAN_TOKENS:
        raise AccountError(400, f"The allowance is 0 to {MAX_PLAN_TOKENS:,} tokens.")
    store.update_user(email, plan_period=period, plan_tokens=int(tokens))


def set_password(store, email, password):
    """The admin's reset (there's no email reset): a new password, and any lock lifted."""
    _existing(store, email)
    check_password(password)
    store.update_user(email, password_hash=hash_password(password), failed_attempts=0, locked_until="")


def delete_account(store, email):
    """Removes the account (its sessions then lead nowhere and sign nobody in)."""
    _existing(store, email)
    store.delete_user(email)


def list_accounts(store, now=None):
    """Every account, oldest first, without password hashes."""
    users = sorted(store.list_users(), key=lambda u: u.get("created_at", ""))
    return [{**public_user(u, now), "created_at": u.get("created_at", "")} for u in users]


def sign_up(store, email, password, now=None):
    email = normalize_email(email)
    check_email(email)
    check_password(password)
    user = {"email": email, "password_hash": hash_password(password), "role": USER,
            "created_at": _iso(_now(now)), "failed_attempts": 0, "locked_until": "", **FREE_PLAN,
            "used_tokens": 0, "period_start": ""}
    try:
        store.add_user(user)
    except AccountExists:
        raise AccountError(409, "An account with this email already exists: sign in instead.") from None
    return user


def sign_in(store, email, password, now=None):
    now = _now(now)
    email = normalize_email(email)
    user = store.get_user(email) if email else None
    if user is None:
        _waste_a_check(password or "")
        raise AccountError(401, "Wrong email or password.")
    if user.get("locked_until") and datetime.fromisoformat(user["locked_until"]) > now:
        raise AccountError(429, f"Too many wrong passwords: try again in {LOCK_MINUTES} minutes.")
    if not verify_password(password or "", user["password_hash"]):
        failures = int(user.get("failed_attempts") or 0) + 1
        locked = _iso(now + timedelta(minutes=LOCK_MINUTES)) if failures >= MAX_FAILURES else ""
        store.update_user(email, failed_attempts=0 if locked else failures, locked_until=locked)
        raise AccountError(401, "Wrong email or password.")
    if user.get("failed_attempts") or user.get("locked_until"):
        store.update_user(email, failed_attempts=0, locked_until="")
    return user


def start_session(store, email, now=None):
    """A new random token for the cookie. The store keeps only its hash."""
    token = secrets.token_urlsafe(32)
    store.add_session(token, normalize_email(email), _now(now) + timedelta(days=SESSION_DAYS))
    return token


def session_user(store, token, now=None):
    """The signed-in user for a cookie's token, or None (unknown, expired, or the user is gone)."""
    if not token or len(token) > 100:
        return None
    found = store.get_session(token)
    if not found:
        return None
    if datetime.fromisoformat(found["expires"]) <= _now(now):
        store.delete_session(token)
        return None
    return store.get_user(found["email"])


def end_session(store, token):
    if token and len(token) <= 100:
        store.delete_session(token)


def create_admin(store, email, password, now=None):
    """An admin account, or a new password and the admin role for an existing account."""
    email = normalize_email(email)
    check_email(email)
    check_password(password)
    existing = store.get_user(email)
    user = {"email": email, "password_hash": hash_password(password), "role": ADMIN,
            "created_at": existing["created_at"] if existing else _iso(_now(now)),
            "failed_attempts": 0, "locked_until": ""}
    store.save_user(user)
    return existing is None


# --- Per-address limits ------------------------------------------------------------------

class Limiter:
    """At most `limit` tries per address in `seconds` (in memory: the app runs one copy)."""

    def __init__(self, limit, seconds):
        self.limit, self.seconds = limit, seconds
        self._tries = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, address, now=None):
        now = time.monotonic() if now is None else now
        with self._lock:
            tries = self._tries[address]
            while tries and tries[0] <= now - self.seconds:
                tries.popleft()
            if len(tries) >= self.limit:
                return False
            tries.append(now)
            return True

    def clear(self):
        with self._lock:
            self._tries.clear()


SIGN_IN_LIMIT = Limiter(20, 15 * 60)
SIGN_UP_LIMIT = Limiter(5, 60 * 60)
