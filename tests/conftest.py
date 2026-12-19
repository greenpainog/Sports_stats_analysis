"""Shared by every test."""
import pytest

import api.main
from api.accounts import SqliteAccounts


@pytest.fixture(autouse=True, scope="session")
def accounts_in_memory():
    """Every API request looks up the account store: in tests, one in memory, never data/accounts.db."""
    api.main._account_store = SqliteAccounts(":memory:")
    yield
    api.main._account_store = None
