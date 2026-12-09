"""Shot spots (ingestion/shots.py) and the box score popup's data (analysis/player_game.py,
GET /games/{id}/players/{id}).

A hand-made Euroleague game, Alpha vs Beta, with a saved shot list in a temporary
data/raw, a few play-by-play events and one stint for Ace (Alpha); and a Greek
league game with neither.
"""
import json

import pytest
from fastapi.testclient import TestClient

import database.db as db
from analysis.player_game import player_game
from api.main import app
from database.repositories import save_game_bundle
from database.schema import create_tables
from ingestion import euroleague, shots

ACE = {"name": "Ace", "source_player_id": "P000001"}


def _game(code, league, stats):
    return {
        "source": "euroleague", "source_game_id": code, "status": "finished",
        "competition": {"name": league, "source_competition_id": league}, "season": {"name": "2026-27"},
        "home_team": {"name": "Alpha", "source_team_id": "ALP"}, "away_team": {"name": "Beta", "source_team_id": "BET"},
        "start_time": "2026-11-01T19:00:00Z", "home_score": 80, "away_score": 70,
        "appearances": [{"team": "home", "player": ACE, "started": True}],
        "stats": [{"entity_type": "player", "team": "home", "player": ACE, "stat_name": k, "stat_value": v}
                  for k, v in stats.items()],
    }


def _row(action, minute, x=100, y=200, player="P000001   ", team="ALP       "):
    return {"NUM_ANOT": minute, "TEAM": team, "ID_PLAYER": player, "ID_ACTION": action, "POINTS": 0,
            "COORD_X": x, "COORD_Y": y, "ZONE": "C", "FASTBREAK": "0", "SECOND_CHANCE": "1",
            "POINTS_OFF_TURNOVER": "0", "MINUTE": minute, "CONSOLE": "05:00"}


ROWS = [_row("2FGM", 3), _row("3FGA", 12, x=-650, y=150), _row("FTM", 12, x=-1, y=-1),
        _row("3FGM", 42, x=0, y=700), _row("2FGA", 20, player="P999999   ")]  # last: a player not in the game


@pytest.fixture(autouse=True)
def league(tmp_path, monkeypatch):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path / "shots.db")
    create_tables()
    euro = save_game_bundle(_game("E2026-1", "E", {"points": 5, "minutes": 25}))
    greek = save_game_bundle(_game("GBL2026-1", "GBL", {"points": 9}))  # no shot list saved
    raw = tmp_path / "euroleague"
    raw.mkdir()
    (raw / "points_E2026_1.json").write_text(json.dumps({"Rows": ROWS}))
    monkeypatch.setattr(euroleague, "RAW_DIR", raw)

    conn = db.get_connection()
    with conn:
        ace = conn.execute("SELECT id FROM players WHERE source_player_id = 'P000001'").fetchone()[0]
        alpha = conn.execute("SELECT home_team_id FROM games WHERE id = ?", (euro,)).fetchone()[0]
        conn.execute("""INSERT INTO pbp_checks (game_id, events, stints, minutes_max_diff, plus_minus_mismatches)
                        VALUES (?, 3, 1, 0, 0)""", (euro,))
        # On the floor from 5:00 into Q1 to 3:00 into Q2: 5 + 3 minutes.
        stint = conn.execute("""INSERT INTO stints (game_id, team_id, start_elapsed, end_elapsed, points_for,
                                points_against) VALUES (?, ?, 300, 780, 10, 8)""", (euro, alpha)).lastrowid
        conn.execute("INSERT INTO stint_players (stint_id, player_id) VALUES (?, ?)", (stint, ace))
        for seq, (period, play_type) in enumerate([(1, "2FGM"), (1, "AS"), (2, "3FGA"), (5, "3FGM")]):
            conn.execute("""INSERT INTO pbp_events (game_id, sequence, period, elapsed, team_id, player_id, play_type,
                            score_home, score_away) VALUES (?, ?, ?, 0, ?, ?, ?, 0, 0)""",
                         (euro, seq, period, alpha, ace, play_type))
    conn.close()
    yield {"euro": euro, "greek": greek, "ace": ace}
    db.DATABASE_FILE = original


def test_period_of_a_minute():
    assert [shots.period_of(m) for m in (1, 10, 11, 20, 31, 40, 41, 45, 46, 51)] == [1, 1, 2, 2, 4, 4, 5, 5, 6, 7]


def test_parse_keeps_field_goals_only():
    parsed = shots.parse_shots(ROWS)
    assert [(s["value"], s["made"], s["period"]) for s in parsed] == [(2, 1, 1), (3, 0, 2), (3, 1, 5), (2, 0, 2)]
    assert (parsed[0]["team"], parsed[0]["player"], parsed[0]["second_chance"]) == ("ALP", "P000001", 1)


def test_store_shots_once_and_rebuild():
    conn = db.get_connection()
    try:
        assert shots.store_shots(conn) == (1, 3, 1)  # the unknown player's shot is skipped
        assert shots.store_shots(conn) == (0, 0, 0)  # already read
        assert shots.store_shots(conn, rebuild=True) == (1, 3, 1)
        assert conn.execute("SELECT COUNT(*) FROM shots").fetchone()[0] == 3
    finally:
        conn.close()


def test_player_game_has_quarter_lines_and_shots(league):
    conn = db.get_connection()
    shots.store_shots(conn)
    conn.close()
    game = player_game(league["euro"], league["ace"])
    assert (game.team, game.opponent, game.venue, game.team_score, game.started) == ("Alpha", "Beta", "home", 80, True)
    assert game.stats["points"] == 5
    lines = dict(game.periods)
    assert list(lines) == [1, 2, 3, 4, 5]  # every quarter, plus the overtime that was played
    assert (lines[1]["points"], lines[1]["assists"], lines[1]["minutes"]) == (2, 1, 5)
    assert (lines[2]["fg3_attempted"], lines[2]["minutes"]) == (1, 3)
    assert lines[5]["points"] == 3
    assert [(s.x, s.y, s.value, s.made, s.period) for s in game.shots] == [
        (100, 200, 2, True, 1), (-650, 150, 3, False, 2), (0, 700, 3, True, 5)]


def test_greek_game_has_only_the_line(league):
    game = player_game(league["greek"], league["ace"])
    assert (game.competition, game.stats, game.periods, game.shots) == ("greek_league", {"points": 9}, [], [])
    assert player_game(league["greek"], 999999) is None


def test_api(league):
    client = TestClient(app)
    body = client.get(f"/games/{league['euro']}/players/{league['ace']}").json()
    assert body["player"]["name"] == "Ace" and body["opponent"]["name"] == "Beta"
    assert [p["period"] for p in body["periods"]] == [1, 2, 3, 4, 5]
    assert body["shots"] == []  # not stored yet in this test
    assert client.get(f"/games/{league['euro']}/players/999999").status_code == 404


def test_a_database_without_the_shots_table(league):
    conn = db.get_connection()
    with conn:
        conn.execute("DROP TABLE shots")
    conn.close()
    assert player_game(league["euro"], league["ace"]).shots == []
