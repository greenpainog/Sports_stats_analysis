"""PropLine's player lines: matching players, storing every reading, and never stopping the game lines.

Uses the hand-made league of tests/test_projections.py (P90 is Lower at home to Strong on 2025-04-08).
No request is made: the answers are written here in PropLine's shape, and the odds file is a temporary one.
"""
import json
import sqlite3

import httpx
import pytest

from database.db import get_connection
from ingestion import odds_api, propline
from ingestion.propline import decimal_price, fetch, match_player, store, store_file
from tests.test_projections import league  # noqa: F401  (the fixture)

BEFORE, LATER = "2025-04-07T12:00:00Z", "2025-04-08T12:00:00Z"
START = "2025-04-08T18:00:00Z"


def _market(player, line, over, under, key="player_points", line_type="main"):
    return {"key": key, "line_type": line_type, "period": None, "last_update": "2025-04-07T11:00:00Z", "outcomes": [
        {"name": "Over", "description": player, "price": over, "point": line},
        {"name": "Under", "description": player, "price": under, "point": line}]}


def _event(markets, start=START, book="stoiximan"):
    return {"id": "1", "commence_time": start, "home_team": "Strong", "away_team": "Lower",
            "bookmakers": [{"key": book, "title": book.title(), "markets": markets}]}


@pytest.fixture
def odds_db(tmp_path):
    return tmp_path / "odds.db"


def _rows(odds_db, columns="market, player_name, player_id, line, over_price, under_price, fetched_at"):
    conn = sqlite3.connect(odds_db)
    try:
        return conn.execute(f"SELECT {columns} FROM player_lines ORDER BY id").fetchall()
    finally:
        conn.close()


def _a_player():
    with get_connection() as conn:
        club = conn.execute("SELECT id FROM teams WHERE name = 'Strong'").fetchone()[0]
        added = conn.execute("""INSERT INTO players (name, source, source_player_id, club_team_id)
                                VALUES ('Jon Smith', 'test', 'js', ?)""", (club,))
        return added.lastrowid, "Jon Smith"


def test_american_prices_become_decimal():
    assert decimal_price(-118) == 1.85 and decimal_price(125) == 2.25 and decimal_price(100) == 2.0
    assert decimal_price(None) is None and decimal_price(0) is None and decimal_price(True) is None


ROSTER = [(1, "Scottie Wilbekin"), (2, "Sasha Vezenkov"), (3, "Wade Baldwin IV"), (4, "Talen Horton Tucker"),
          (5, "Juancho Hernangomez"), (6, "Marcus Brown"), (7, "Mike Brown"), (8, "Nadir Hifi")]


@pytest.mark.parametrize("name, player", [
    ("Scott Wilbekin", 1), ("Aleksandar Vezenkov", 2), ("Wade Baldwin", 3), ("Talen Horton-Tucker", 4),
    ("Hifi, Nadir", 8), ("Marcus Brown", 6),
    ("Willy Hernangomez", None),  # his brother is not him
    ("M. Brown", None),  # two fit
    ("Brown", None), ("Shane Larkin", None),
])
def test_a_bookmakers_name_finds_the_one_player_it_fits(name, player):
    assert match_player(name, ROSTER) == player


def test_every_reading_is_kept_once(league, odds_db):  # noqa: F811
    player_id, name = _a_player()
    event = _event([_market(name, 14.5, -118, -110), _market("Nobody Ofours", 9.5, 105, -133),
                    _market(name, 20.5, 200, None, line_type="milestone"),
                    _market(name, 7.5, 110, -140, key="player_points_rebounds_assists"),
                    _market(name, 1.5, 110, -140, key="player_first_basket")])
    result = store([event], BEFORE, odds_db=odds_db)
    assert (result.stored, result.lines) == (["P90"], 3)
    assert result.unmatched == ["Nobody Ofours (Strong - Lower)"]
    assert _rows(odds_db) == [("points", name, player_id, 14.5, 1.85, 1.91, BEFORE),
                              ("points", "Nobody Ofours", None, 9.5, 2.05, 1.75, BEFORE),
                              ("pra", name, player_id, 7.5, 2.1, 1.71, BEFORE)]
    assert store([event], BEFORE, odds_db=odds_db).lines == 0  # the same reading again
    assert store([event], LATER, odds_db=odds_db).lines == 3  # a later one adds to it


def test_a_game_under_way_unknown_or_without_lines_is_skipped(league, odds_db):  # noqa: F811
    lines = [_market("Some One", 9.5, -110, -110)]
    result = store([_event(lines), _event([], start="2025-04-08T18:00:00Z")], "2025-04-08T18:00:00Z", odds_db=odds_db)
    assert result.started == 2 and not result.stored
    unknown = {**_event(lines), "home_team": "Qqqq", "away_team": "Zzzz"}
    result = store([_event([]), unknown], BEFORE, odds_db=odds_db)
    assert len(result.skipped) == 2 and "no player lines yet" in result.skipped[0]
    assert _rows(odds_db) == []


def test_the_lines_stay_out_of_the_uploaded_database(league, odds_db):  # noqa: F811
    store([_event([_market("Some One", 9.5, -110, -110)])], BEFORE, odds_db=odds_db)
    with get_connection() as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'player_lines'").fetchone()


class _Client:
    """Answers from a list; an exception in it is raised."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_fetch_tries_again_when_the_address_fails_and_saves_the_answer(league, tmp_path, odds_db):  # noqa: F811
    event = _event([_market("Some One", 9.5, -110, -110)])
    client = _Client(httpx.ConnectError("getaddrinfo failed"),
                     httpx.Response(200, text=json.dumps([event]), headers={"ratelimit-remaining": "990"}))
    waits = []
    path, left = fetch("secret", raw_dir=tmp_path, client=client, wait=waits.append)
    assert left == "990" and len(waits) == 1
    url, kwargs = client.calls[1]
    assert "secret" not in url + str(kwargs["params"]) and kwargs["headers"] == {"X-API-Key": "secret"}
    assert store_file(path, odds_db=odds_db).games == 1


def test_fetch_gives_up_after_a_few_tries_and_an_error_answer_stops_it(tmp_path):
    client = _Client(*[httpx.ConnectError("no")] * propline.ATTEMPTS)
    with pytest.raises(httpx.ConnectError):
        fetch("secret", raw_dir=tmp_path, client=client, wait=lambda s: None)
    with pytest.raises(RuntimeError, match="429") as error:
        fetch("secret", raw_dir=tmp_path, client=_Client(httpx.Response(429)))
    assert "secret" not in str(error.value) and not list(tmp_path.iterdir())


def test_a_problem_with_the_player_lines_never_stops_the_game_lines(monkeypatch):
    def fail():
        raise RuntimeError("down")
    reached = []
    monkeypatch.setattr(propline, "run", fail)
    monkeypatch.setattr(odds_api, "api_key", lambda: reached.append(True))
    assert odds_api.main([]) == 1 and reached  # no key: it stops there, but it got there
