"""Shared by every test."""
import pytest

import analysis.odds
import api.main
import database.db as db
import ingestion.nba_injuries
import ingestion.propline
from api.accounts import SqliteAccounts


@pytest.fixture(autouse=True, scope="session")
def accounts_in_memory():
    """Every API request looks up the account store: in tests, one in memory, never data/accounts.db."""
    api.main._account_store = SqliteAccounts(":memory:")
    yield
    api.main._account_store = None


@pytest.fixture(autouse=True)
def no_requests(monkeypatch, tmp_path_factory):
    """Opening a page may ask PropLine for injuries and lines: never in a test, whatever this PC's .env holds."""
    monkeypatch.setattr(ingestion.nba_injuries, "api_key", lambda **_: None)
    monkeypatch.setattr(ingestion.propline, "api_key", lambda **_: None)
    monkeypatch.setattr(ingestion.propline, "RAW_DIR", tmp_path_factory.getbasetemp() / "no-propline")


@pytest.fixture(autouse=True)
def no_odds(monkeypatch, tmp_path):
    """Nor its bookmakers' lines, which decide the player picks and who counts as missing."""
    monkeypatch.setattr(analysis.odds, "ODDS_DB", tmp_path / "no-odds" / "odds.db")


@pytest.fixture(autouse=True)
def no_nba(monkeypatch, tmp_path_factory):
    """The tests never read this PC's NBA database: without one of their own, the NBA isn't loaded."""
    monkeypatch.setattr(db, "NBA_DATABASE_FILE", str(tmp_path_factory.getbasetemp() / "no-nba.db"))
