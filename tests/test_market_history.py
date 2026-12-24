"""The odds history and the record of the side the stats favour (analysis/market_history.py)."""
import json

import pytest
from fastapi.testclient import TestClient

from analysis import market_history
from analysis.market_history import add_readings, market_record
from api.main import app
from database.db import get_connection
from ingestion import odds_api
from ingestion.odds_api import store
from tests.test_market_lines import BEFORE, BOOKS, _event
from tests.test_projections import league  # noqa: F401  (the fixture)

LATER = "2025-04-08T09:00:00Z"


def _rows():
    with get_connection() as conn:
        return conn.execute("""SELECT fetched_at, kind, side, line, price, books, probability, replayed
                               FROM market_history ORDER BY id""").fetchall()


def _score(home, away):
    """The result of P90 (Lower at home to Strong, 19:00Z)."""
    with get_connection() as conn:
        conn.execute("UPDATE games SET home_score = ?, away_score = ? WHERE source_game_id = 'P90'", (home, away))


def test_every_reading_stays_with_the_chance_the_page_showed(league):  # noqa: F811
    first = store([_event(BOOKS)], BEFORE)
    assert add_readings(first.readings, BEFORE) == 6
    shown = {(x["kind"], x["side"]): x["probability"]
             for x in TestClient(app).get("/previews/euroleague/P90/projection").json()["market"]["lines"]}
    second = store([_event(BOOKS[:1])], LATER)  # replaces the game's lines, not its history
    assert add_readings(second.readings, LATER) == 6
    assert add_readings(second.readings, LATER, replayed=True) == 0  # already kept: stays as it was
    rows = _rows()
    assert [r[0] for r in rows] == [BEFORE] * 6 + [LATER] * 6 and {r[7] for r in rows} == {0}
    assert {(r[1], r[2]): r[6] for r in rows[:6]} == shown
    assert [r[3:6] for r in rows if r[:3] == (BEFORE, "handicap", "home")] == [(6.5, 1.95, 2)]


def test_the_record_counts_each_games_last_reading_before_tip_off(league):  # noqa: F811
    for at, books in ((BEFORE, BOOKS), (LATER, BOOKS[:1])):
        add_readings(store([_event(books)], at).readings, at)
    _score(None, None)
    assert market_record("euroleague") is None  # not played yet
    _score(70, 90)
    record = market_record("euroleague")
    assert record.games == 1 and record.replayed == 0 and {f.fetched_at for f in record.lines} == {LATER}
    for f in record.lines:
        margin = 70 - 90 if f.side == "home" else 90 - 70
        expected = {"over": 160 - 150.5, "under": 150.5 - 160}.get(f.side, margin + (f.line or 0))
        assert f.result == expected
        tally = record.markets[f.kind]["favoured"]
        assert (tally.won, tally.lost, tally.pushed) == (int(expected > 0), int(expected < 0), 0)
        assert tally.returned == pytest.approx(f.price - 1 if expected > 0 else -1)
        green = record.markets[f.kind]["green"]
        assert green.won + green.lost == int(f.probability > f.fair)


def test_a_push_counts_neither_way_and_an_in_game_reading_is_left_out(league):  # noqa: F811
    _score(80, 70)  # 150 points
    with get_connection() as conn:
        for at, over in ((BEFORE, 0.6), ("2025-04-08T19:30:00Z", 0.1)):  # the second after tip-off
            conn.executemany("""INSERT INTO market_history (competition, source_game_id, fetched_at, kind, side, line,
                                price, books, probability) VALUES ('euroleague', 'P90', ?, 'total', ?, 150, 1.9, 3, ?)""",
                             [(at, "over", over), (at, "under", 1 - over)])
    record = market_record("euroleague")
    assert [(f.side, f.fetched_at) for f in record.lines] == [("over", BEFORE)]
    assert vars(record.markets["total"]["favoured"]) == {"won": 0, "lost": 0, "pushed": 1, "returned": 0.0}


def test_saved_answers_fill_the_history_and_leave_the_lines_alone(league, tmp_path):  # noqa: F811
    store([_event(BOOKS[:1])], LATER)
    (tmp_path / "euroleague_20250407T120000Z.json").write_text(json.dumps([_event(BOOKS)]), encoding="utf-8")
    (tmp_path / "euroleague_events.json").write_text("[]", encoding="utf-8")  # not an odds answer
    assert odds_api.fill_history(raw_dir=tmp_path) == 6 and odds_api.fill_history(raw_dir=tmp_path) == 0
    rows = _rows()
    assert {(r[0], r[7]) for r in rows} == {(BEFORE, 1)} and all(r[6] is not None for r in rows)
    with get_connection() as conn:
        assert conn.execute("SELECT DISTINCT fetched_at FROM market_lines").fetchall() == [(LATER,)]


def test_a_history_problem_does_not_stop_the_lines(league, tmp_path, monkeypatch):  # noqa: F811
    path = tmp_path / "euroleague_20250407T120000Z.json"
    path.write_text(json.dumps([_event(BOOKS)]), encoding="utf-8")

    def fail(*args):
        raise RuntimeError("no model")

    monkeypatch.setattr(market_history, "_projection", fail)
    assert odds_api.main(["--file", str(path)]) == 0
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM market_lines").fetchone()[0] > 0
    assert _rows() == []


def test_the_page_gets_the_record(league):  # noqa: F811
    found = store([_event(BOOKS)], BEFORE)
    client = TestClient(app)
    assert client.get("/previews/euroleague/P90/projection").json()["market"]["record"] is None
    add_readings(found.readings, BEFORE, replayed=True)
    _score(70, 90)
    record = client.get("/previews/euroleague/P90/projection").json()["market"]["record"]
    assert (record["games"], record["replayed"]) == (1, 1)
    assert [m["kind"] for m in record["markets"]] == ["winner", "handicap", "total"]
    with get_connection() as conn:  # a database from before the table existed
        conn.execute("DROP TABLE market_history")
    assert market_record("euroleague") is None
