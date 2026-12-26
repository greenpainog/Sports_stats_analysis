"""analysis/cache.py, and the pages that rely on it."""
import os
import threading
import time

import pytest

import database.db as db
from analysis import projections, teams
from analysis.cache import Cache


@pytest.fixture
def database(tmp_path):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path / "league.db")
    (tmp_path / "league.db").write_bytes(b"one")
    yield tmp_path / "league.db"
    db.DATABASE_FILE = original


def test_a_result_is_made_once_until_the_database_changes(database):
    cache, made = Cache(3), []

    def make():
        made.append(1)
        return len(made)

    assert [cache.get("a", make), cache.get("a", make)] == [1, 1]
    database.write_bytes(b"another")
    assert cache.get("a", make) == 2


def test_only_the_most_recently_used_are_kept(database):
    cache, made = Cache(2), []
    for key in ("a", "b", "a", "c", "a", "b"):
        cache.get(key, lambda key=key: made.append(key))
    assert made == ["a", "b", "c", "b"]  # "c" pushed out "b", which wasn't used since


def test_two_requests_at_once_share_one_result(database):
    cache, made, results = Cache(2), [], []

    def slow():
        made.append(1)
        time.sleep(0.2)
        return "done"

    threads = [threading.Thread(target=lambda: results.append(cache.get("a", slow))) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert made == [1] and results == ["done"] * 4


def test_a_failure_is_not_kept(database):
    cache = Cache(2)
    with pytest.raises(ZeroDivisionError):
        cache.get("a", lambda: 1 / 0)
    assert cache.get("a", lambda: "fine") == "fine"


def test_a_result_made_while_the_database_changed_is_not_kept(database):
    cache = Cache(2)

    def make():
        database.write_bytes(b"a new upload")
        os.utime(database, ns=(1, 1))
        cache.get("b", lambda: "from the new file")
        return "from the old file"

    assert cache.get("a", make) == "from the old file"
    assert cache.get("a", lambda: "from the new file") == "from the new file"


def test_the_projection_pages_fit_in_their_cache():
    # One date's page keeps the games, the players' lines and two replays; a second date only two more.
    assert projections._cache.size >= 6
    assert teams._cache.size >= 2 * 20 + 6  # both teams' seasons in a preview, and the league's rankings
