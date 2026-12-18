"""The Odds API's game lines: storing an answer, the market line, and the projection's Market lines.

Uses the hand-made league of tests/test_projections.py. Its game P90 is Lower (home) vs Strong on
2025-04-08. No request is made: the answers are written here in the API's shape.
"""
import json

import pytest
from fastapi.testclient import TestClient

from analysis.market_lines import Row, _consensus, market_lines_for
from api.main import app
from database.db import get_connection
from ingestion import odds_api
from ingestion.odds_api import api_key, store, store_file
from tests.test_projections import league  # noqa: F401  (the fixture)

BEFORE = "2025-04-07T12:00:00Z"


def _book(key, title, spread, spread_prices, total, total_prices, winner=None):
    """A bookmaker in the API's shape. It lists Strong first, as the API's home team."""
    markets = [
        {"key": "spreads", "last_update": "2025-04-07T11:00:00Z", "outcomes": [
            {"name": "Strong", "price": spread_prices[0], "point": -spread},
            {"name": "Lower", "price": spread_prices[1], "point": spread}]},
        {"key": "totals", "last_update": "2025-04-07T11:30:00Z", "outcomes": [
            {"name": "Over", "price": total_prices[0], "point": total},
            {"name": "Under", "price": total_prices[1], "point": total}]},
    ]
    if winner:
        markets.append({"key": "h2h", "outcomes": [{"name": "Strong", "price": winner[0]},
                                                    {"name": "Lower", "price": winner[1]}]})
    return {"key": key, "title": title, "last_update": "2025-04-07T11:30:00Z", "markets": markets}


def _event(books, start="2025-04-08T18:00:00Z"):
    return {"id": "abc", "sport_key": "basketball_euroleague", "commence_time": start,
            "home_team": "Strong", "away_team": "Lower", "bookmakers": books}


BOOKS = [
    _book("betsson", "Betsson", 6.5, (1.85, 1.95), 150.5, (1.90, 1.90), winner=(1.30, 3.50)),
    _book("pinnacle", "Pinnacle", 6.5, (1.91, 1.95), 151.5, (1.93, 1.89), winner=(1.28, 3.80)),
    _book("unibet_nl", "Unibet (NL)", 7.5, (2.00, 1.80), 150.5, (1.88, 1.92)),
]


def test_lines_are_matched_turned_to_our_sides_and_replaced(league):  # noqa: F811
    result = store([_event(BOOKS)], BEFORE)
    assert result.stored == ["P90"] and not result.skipped
    lines = market_lines_for("euroleague", "P90")
    assert lines.books == 3 and lines.fetched_at == BEFORE and lines.updated_at == "2025-04-07T11:30:00Z"
    by_name = dict(lines.bookmakers)
    # The API lists Strong as home; ours is Lower: Strong's -6.5 is our away side.
    assert {(p.kind, p.side, p.line, p.price) for p in by_name["Betsson"]} >= {
        ("handicap", "away", -6.5, 1.85), ("handicap", "home", 6.5, 1.95), ("winner", "away", None, 1.30)}

    # The market line: the handicap two of three offer, the total tied 2-1 too, winners' medians.
    found = {(p.kind, p.side): (p.line, p.price, books) for p, books in lines.consensus}
    assert found[("handicap", "home")] == (6.5, 1.95, 2) and found[("handicap", "away")] == (-6.5, 1.88, 2)
    assert found[("total", "over")] == (150.5, 1.89, 2)
    assert found[("winner", "away")] == (None, 1.29, 2)

    # A newer answer replaces the game's lines.
    store([_event(BOOKS[:1])], "2025-04-08T09:00:00Z")
    assert market_lines_for("euroleague", "P90").books == 1


def test_a_game_under_way_keeps_its_last_pre_game_lines(league):  # noqa: F811
    store([_event(BOOKS)], BEFORE)
    result = store([_event(BOOKS[:1])], "2025-04-08T18:30:00Z")  # in-game lines
    assert result.started == 1 and not result.stored
    assert market_lines_for("euroleague", "P90").books == 3


def test_games_not_ours_and_games_without_lines_are_skipped(league):  # noqa: F811
    result = store([{**_event(BOOKS), "home_team": "Kolossos Rhodes", "away_team": "Aris"}, _event([])], BEFORE)
    assert not result.stored and len(result.skipped) == 2
    assert market_lines_for("euroleague", "P90") is None


def test_the_market_line_tie_goes_to_the_one_closest_to_even():
    rows = [Row("a", "A", "total", "over", 150.5, 1.70, None), Row("a", "A", "total", "under", 150.5, 2.10, None),
            Row("b", "B", "total", "over", 152.5, 1.90, None), Row("b", "B", "total", "under", 152.5, 1.90, None),
            Row("c", "C", "total", "over", 155.5, 1.95, None)]  # one side only: not counted
    (over, books), (under, _) = _consensus(rows, "total")
    assert (over.line, over.price, books) == (152.5, 1.90, 1) and under.side == "under"


def test_the_projection_shows_the_market_lines(league):  # noqa: F811
    store([_event(BOOKS)], BEFORE)
    body = TestClient(app).get("/previews/euroleague/P90/projection").json()
    market = body["market"]
    assert market["source"] == "The Odds API" and market["books"] == 3
    texts = {line["text"]: line for line in market["lines"]}
    assert set(texts) == {"Lower to win", "Strong to win", "Lower +6.5", "Strong -6.5", "Over 150.5", "Under 150.5"}
    assert texts["Lower +6.5"]["books"] == 2 and texts["Lower +6.5"]["probability"] is not None
    assert [b["bookmaker"] for b in market["bookmakers"]] == ["Betsson", "Pinnacle", "Unibet (NL)"]


def test_no_lines_no_market(league):  # noqa: F811
    assert TestClient(app).get("/previews/euroleague/P90/projection").json()["market"] is None
    with get_connection() as conn:  # a database from before the table existed
        conn.execute("DROP TABLE IF EXISTS market_lines")
    assert market_lines_for("euroleague", "P90") is None


def test_a_saved_answer_is_stored_with_its_time(league, tmp_path):  # noqa: F811
    path = tmp_path / "euroleague_20250407T120000Z.json"
    path.write_text(json.dumps([_event(BOOKS)]), encoding="utf-8")
    store_file(path)
    assert market_lines_for("euroleague", "P90").fetched_at == BEFORE


def test_the_key_name_may_have_any_capitals(tmp_path):
    env = tmp_path / ".env"
    env.write_text("OTHER=1\nOdds_API_KEY=abc123\n", encoding="utf-8")
    assert api_key(env) == "abc123"
    env.write_text("OTHER=1\n", encoding="utf-8")
    assert api_key(env) is None


def test_an_error_answer_says_why_without_the_key(tmp_path):
    class Answer:
        status_code, text, headers = 401, "", {}

        def json(self):
            return {"message": "API key is not valid"}

    class Client:
        def get(self, url, params, timeout):
            return Answer()

    with pytest.raises(RuntimeError) as error:
        odds_api.fetch("secret-key", raw_dir=tmp_path, client=Client())
    assert "401" in str(error.value) and "secret-key" not in str(error.value)
    assert not list(tmp_path.iterdir())
