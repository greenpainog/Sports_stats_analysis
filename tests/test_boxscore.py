"""Box scores: one played game's lines, quarters and staff, and GET /games/{id}/boxscore.

A hand-made Euroleague game, Alpha 90 - 85 Beta after overtime (80-80 in regulation),
with starters, a bench player who didn't get on the floor, coaches and referees; and
a Greek game with no quarters, starters or staff, as esake's pages give them.
"""
import pytest
from fastapi.testclient import TestClient

import database.db as db
from analysis.boxscore import box_score
from api.main import app
from database.repositories import save_game_bundle
from database.schema import create_tables

ALPHA = {"name": "Alpha", "source_team_id": "ALP"}
BETA = {"name": "Beta", "source_team_id": "BET"}


def _player(name):
    return {"name": name, "source_player_id": name}


def _line(name, side, minutes, points, rebounds=0):
    return [{"entity_type": "player", "team": side, "player": _player(name), "stat_name": stat, "stat_value": value}
            for stat, value in (("minutes", minutes), ("points", points), ("total_rebounds", rebounds))]


def _team(side, points, quarters):
    rows = [{"entity_type": "team", "team": side, "stat_name": "points", "stat_value": points}]
    rows += [{"entity_type": "team", "team": side, "stat_name": "points", "stat_value": value, "period": period}
             for period, value in quarters]
    return rows


EUROLEAGUE_GAME = {
    "source": "test", "source_game_id": "E1", "competition": {"name": "Test League", "source_competition_id": "E"},
    "season": {"name": "2024-25"}, "home_team": ALPHA, "away_team": BETA, "start_time": "2024-10-01T19:00:00Z",
    "home_score": 90, "away_score": 85, "phase": "regular_season", "round_number": 3,
    "appearances": [
        {"team": "home", "player": _player("Bench Guy"), "started": False},
        {"team": "home", "player": _player("Star Starter"), "started": True},
        {"team": "home", "player": _player("Long Bench"), "started": False},
        {"team": "home", "player": _player("Did Not Play"), "started": False},
        {"team": "away", "player": _player("Beta One"), "started": True},
    ],
    "stats": [
        *_line("Bench Guy", "home", 12.5, 10), *_line("Star Starter", "home", 30.0, 50, 9),
        *_line("Long Bench", "home", 25.0, 30), *_line("Beta One", "away", 40.0, 85),
        *_team("home", 90, [("q1", 20), ("q2", 20), ("q3", 20), ("q4", 20), ("ot", 10)]),
        *_team("away", 85, [("q1", 25), ("q2", 15), ("q3", 20), ("q4", 20), ("ot", 5)]),
    ],
    "staff": [
        {"role": "coach", "team": "home", "name": "Coach Alpha"}, {"role": "coach", "team": "away", "name": "Coach Beta"},
        {"role": "referee", "name": "Ref One"}, {"role": "referee", "name": "Ref Two"},
    ],
}
GREEK_GAME = {
    "source": "test", "source_game_id": "G1", "competition": {"name": "Test Greek", "source_competition_id": "GBL"},
    "season": {"name": "2024-25"}, "home_team": BETA, "away_team": ALPHA, "start_time": "2024-10-05T17:00:00Z",
    "home_score": 70, "away_score": 60, "phase": "regular_season", "round_number": 1,
    "appearances": [{"team": "home", "player": _player("Beta One")}, {"team": "away", "player": _player("Long Bench")}],
    "stats": [*_line("Beta One", "home", 35.0, 70), *_line("Long Bench", "away", 38.0, 60)],
}


@pytest.fixture
def games(tmp_path):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path / "league.db")
    create_tables()
    ids = {"euroleague": save_game_bundle(EUROLEAGUE_GAME), "greek": save_game_bundle(GREEK_GAME)}
    yield ids
    db.DATABASE_FILE = original


def test_the_game_and_its_staff(games):
    box = box_score(games["euroleague"])
    assert (box.competition, box.season, box.round_number, box.source_game_id) == ("euroleague", "2024-25", 3, "E1")
    assert (box.home.team, box.home.score, box.away.team, box.away.score) == ("Alpha", 90, "Beta", 85)
    assert (box.home.coach, box.away.coach, box.referees) == ("Coach Alpha", "Coach Beta", ["Ref One", "Ref Two"])


def test_score_by_quarter_including_overtime(games):
    assert box_score(games["euroleague"]).periods == [
        ("q1", 20, 25), ("q2", 20, 15), ("q3", 20, 20), ("q4", 20, 20), ("ot", 10, 5)]


def test_starters_first_then_by_minutes(games):
    home = box_score(games["euroleague"]).home
    assert [(p.player, p.started) for p in home.players] == [
        ("Star Starter", True), ("Long Bench", False), ("Bench Guy", False), ("Did Not Play", False)]
    assert home.players[0].stats == {"minutes": 30.0, "points": 50, "total_rebounds": 9}
    assert home.players[-1].stats == {}  # listed, but no line: didn't get on the floor
    assert home.totals == {"points": 90}


def test_a_greek_game_has_no_quarters_starters_or_staff(games):
    box = box_score(games["greek"])
    assert (box.competition, box.periods, box.referees, box.home.coach) == ("greek_league", [], [], None)
    assert [(p.player, p.started) for p in box.home.players] == [("Beta One", None)]


def test_unknown_game(games):
    assert box_score(999) is None


def test_boxscore_endpoint(games):
    client = TestClient(app)
    body = client.get(f"/games/{games['euroleague']}/boxscore").json()
    assert (body["home"]["team"]["name"], body["home"]["score"], body["home"]["coach"]) == ("Alpha", 90, "Coach Alpha")
    star = body["home"]["players"][0]
    assert (star["player"]["name"], star["started"], star["stats"]["points"]) == ("Star Starter", True, 50)
    assert body["periods"][-1] == {"period": "ot", "home": 10, "away": 5}
    assert body["referees"] == ["Ref One", "Ref Two"]

    missing = client.get("/games/999/boxscore")
    assert missing.status_code == 404 and "No played game with id 999" in missing.json()["detail"]
    assert client.get("/games/abc/boxscore").status_code == 422


def test_advanced_numbers_from_both_teams_totals(games):
    from analysis.boxscore import game_advanced
    own = {"points": 90, "fg2_made": 25, "fg2_attempted": 45, "fg3_made": 10, "fg3_attempted": 25, "ft_made": 10,
           "ft_attempted": 15, "offensive_rebounds": 10, "defensive_rebounds": 25, "turnovers": 12, "assists": 18,
           "minutes": 200}
    opp = {**own, "points": 80, "offensive_rebounds": 5, "defensive_rebounds": 30, "turnovers": 14}
    found = game_advanced(own, opp)
    # possessions: own 70 - 10 + 12 + 6.6 = 78.6, opp 70 - 5 + 14 + 6.6 = 85.6; average 82.1
    assert (found["possessions"], found["pace"], found["off_rating"], found["def_rating"]) == (82.1, 82.1, 109.6, 97.4)
    assert (found["efg_pct"], found["oreb_pct"], found["ast_to"]) == (57.1, 25.0, 1.5)
    assert "pace" not in game_advanced({k: v for k, v in own.items() if k != "minutes"}, opp)
    assert box_score(games["euroleague"]).home.advanced == {}  # these games saved points only
