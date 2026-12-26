"""Notable performances: the latest round's best single games, and GET /performances.

A tiny hand-made league where every answer is known:
  Euroleague 2024-25, round 1: g1 Alpha 80 - 70 Beta
                      round 2: g2 Alpha 90 - 85 Gamma, g3 Gamma 70 - 75 Beta (one more game scheduled)
  Greek league 2024-25 playoffs, no round numbers: p1 (1 May), p2 (20 May), p3 (24 May)
No EuroCup games.
"""
import pytest
from fastapi.testclient import TestClient

import database.db as db
from analysis.performances import round_leaders, season_leaders
from analysis.stat_query import QueryError
from api.main import app
from database.repositories import save_game_bundle
from database.schema import create_tables
from tests.test_stat_query import TEAMS

EUROLEAGUE = {"name": "Test League", "source_competition_id": "E"}
GREEK = {"name": "Test Greek League", "source_competition_id": "GBL"}


def _player(name, side, points, pir, rebounds, assists, minutes=30.0):
    player = {"name": name, "source_player_id": name}
    values = {"points": points, "pir": pir, "total_rebounds": rebounds, "assists": assists, "minutes": minutes}
    return [{"entity_type": "player", "team": side, "player": player, "stat_name": stat, "stat_value": value}
            for stat, value in values.items() if value is not None]  # None: the source has no value


def _game(code, day, home, away, home_score, away_score, players=(), round_number=None,
          competition=EUROLEAGUE, phase="regular_season"):
    return {
        "source": "test", "source_game_id": code, "competition": competition, "season": {"name": "2024-25"},
        "home_team": TEAMS[home], "away_team": TEAMS[away], "start_time": f"{day}T19:00:00Z",
        "home_score": home_score, "away_score": away_score, "phase": phase, "round_number": round_number,
        "stats": [stat for p in players for stat in _player(*p)],
    }


GAMES = [
    _game("g1", "2024-10-01", "ALP", "BET", 80, 70, round_number=1, players=[
        ("Ann One", "home", 30, 25, 5, 2), ("Ben Beta", "away", 20, 30, 12, 1)]),
    _game("g2", "2024-10-08", "ALP", "GAM", 90, 85, round_number=2, players=[
        ("Ann One", "home", 12, 10, 3, 9),
        ("Amy Two", "home", 25, 22, 2, 1),    # 25 points like Gus: ahead on PIR
        ("Gus Gamma", "away", 25, 20, 8, 4)]),
    _game("g3", "2024-10-09", "GAM", "BET", 70, 75, round_number=2, players=[
        ("Ben Beta", "away", 18, 18, None, 7)]),   # no rebounds value: left out of that list only
    _game("p1", "2025-05-01", "ALP", "BET", 60, 50, competition=GREEK, phase="playoffs", players=[
        ("Old Star", "home", 40, 40, 10, 10)]),  # more than 7 days before the last playoff game
    _game("p2", "2025-05-20", "ALP", "BET", 70, 65, competition=GREEK, phase="playoffs", players=[
        ("Ann One", "home", 15, 14, 4, 3)]),
    _game("p3", "2025-05-24", "BET", "ALP", 72, 71, competition=GREEK, phase="playoffs", players=[
        ("Ben Beta", "home", 21, 19, 6, 2)]),
]


def _add_fixture(source_game_id, round_number, home, away):
    conn = db.get_connection()
    try:
        with conn:
            season = conn.execute("""SELECT s.id FROM seasons s JOIN competitions c ON c.id = s.competition_id
                                     WHERE c.source_competition_id = 'E'""").fetchone()[0]
            team = lambda code: conn.execute("SELECT id FROM teams WHERE source_team_id = ?", (code,)).fetchone()[0]
            conn.execute("""INSERT INTO fixtures (season_id, source, source_game_id, start_time, home_team_id,
                            away_team_id, round_number, phase, venue, time_confirmed)
                            VALUES (?, 'test', ?, '2024-10-10T19:00:00Z', ?, ?, ?, 'regular_season', 'Hall', 1)""",
                         (season, source_game_id, team(home), team(away), round_number))
    finally:
        conn.close()


@pytest.fixture
def league(tmp_path):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path / "league.db")
    create_tables()
    for game in GAMES:
        save_game_bundle(game)
    _add_fixture("g3", 2, "GAM", "BET")   # already played: not counted again
    _add_fixture("g4", 2, "BET", "ALP")   # still to play
    _add_fixture("g5", 3, "ALP", "GAM")   # next round: not counted
    yield
    db.DATABASE_FILE = original


def _names(lines):
    return [line.player for line in lines]


def test_the_latest_round_and_how_much_of_it_is_played(league):
    found = round_leaders("euroleague")
    assert (found.season, found.phase, found.round_number, found.games_played, found.games_in_round) == \
        ("2024-25", "regular_season", 2, 2, 3)
    assert (found.first_game, found.last_game) == ("2024-10-08T19:00:00Z", "2024-10-09T19:00:00Z")


def test_best_lines_per_stat_with_ties_broken_by_pir(league):
    leaders = round_leaders("euroleague").leaders
    assert list(leaders) == ["points", "pir", "total_rebounds", "assists"]
    assert _names(leaders["points"]) == ["Amy Two", "Gus Gamma", "Ben Beta", "Ann One"]  # round 1 not included
    assert _names(leaders["total_rebounds"]) == ["Gus Gamma", "Ann One", "Amy Two"]     # Ben has no value
    assert _names(leaders["assists"]) == ["Ann One", "Ben Beta", "Gus Gamma", "Amy Two"]


def test_each_line_has_the_game_from_the_players_side(league):
    gus = round_leaders("euroleague").leaders["points"][1]
    assert (gus.team, gus.opponent, gus.home, gus.team_score, gus.opponent_score) == ("Gamma", "Alpha", False, 85, 90)
    assert gus.stats == {"points": 25, "pir": 20, "total_rebounds": 8, "assists": 4, "minutes": 30}
    ben = round_leaders("euroleague").leaders["points"][2]
    assert (ben.team, ben.opponent, ben.home, ben.team_score, ben.stats["total_rebounds"]) == \
        ("Beta", "Gamma", False, 75, None)


def test_limit(league):
    assert _names(round_leaders("euroleague", limit=2).leaders["points"]) == ["Amy Two", "Gus Gamma"]
    with pytest.raises(QueryError, match="between 1 and 10"):
        round_leaders("euroleague", limit=11)


def test_games_without_round_numbers_use_the_last_seven_days(league):
    found = round_leaders("greek_league")
    assert (found.phase, found.round_number, found.games_played, found.games_in_round) == ("playoffs", None, 2, None)
    assert _names(found.leaders["points"]) == ["Ben Beta", "Ann One"]  # not Old Star (p1, 23 days earlier)


def test_a_league_without_games(league):
    assert round_leaders("eurocup") is None
    with pytest.raises(QueryError, match="competition must be"):
        round_leaders("nfl")


def test_a_whole_season(league):
    found = season_leaders("euroleague")
    assert (found.season, found.phase, found.round_number, found.games_played, found.games_in_round) == \
        ("2024-25", None, None, 3, None)
    assert (found.first_game, found.last_game) == ("2024-10-01T19:00:00Z", "2024-10-09T19:00:00Z")
    # Every round counts, and a player can be there twice.
    assert _names(found.leaders["points"]) == ["Ann One", "Amy Two", "Gus Gamma", "Ben Beta", "Ben Beta"]
    assert _names(found.leaders["pir"]) == ["Ben Beta", "Ann One", "Amy Two", "Gus Gamma", "Ben Beta"]
    assert _names(season_leaders("greek_league").leaders["points"]) == ["Old Star", "Ben Beta", "Ann One"]


def test_a_season_keeps_every_tie_for_the_last_place(league):
    # 25 points twice: with one place left, the higher PIR gets it (as when every line is read).
    assert _names(season_leaders("euroleague", limit=2).leaders["points"]) == ["Ann One", "Amy Two"]


def test_an_older_season_and_one_without_games(league):
    old = _game("o1", "2011-10-01", "BET", "ALP", 60, 90, round_number=1, players=[("Ann One", "away", 44, 50, 9, 9)])
    save_game_bundle({**old, "season": {"name": "2011-12"}})
    (top,) = season_leaders("euroleague", "2011-12").leaders["points"]
    assert (top.player, top.stats["points"], top.opponent) == ("Ann One", 44, "Beta")
    assert season_leaders("euroleague").season == "2024-25"
    assert season_leaders("euroleague", "1999-00") is None and season_leaders("eurocup") is None
    with pytest.raises(QueryError, match="competition must be"):
        season_leaders("nfl")


def test_the_endpoint_for_a_season(league):
    client = TestClient(app)
    ask = lambda **params: client.get("/performances", params={"competition": "euroleague", **params})
    body = ask(scope="season", season="2024-25", limit=1).json()
    assert (body["season"], body["phase"], body["games_played"]) == ("2024-25", None, 3)
    assert body["leaders"]["points"][0]["player"]["name"] == "Ann One"
    assert ask(scope="season", season="1999-00").status_code == 404
    assert ask(season="2024-25").status_code == 400  # the latest round has no season to choose
    assert ask(scope="season", season="2024").status_code == 422


def test_performances_endpoint(league):
    client = TestClient(app)
    body = client.get("/performances", params={"competition": "euroleague", "limit": 1}).json()
    assert (body["round_number"], body["games_played"], body["games_in_round"]) == (2, 2, 3)
    (top,) = body["leaders"]["pir"]
    assert (top["player"]["name"], top["team"]["name"], top["opponent"]["name"], top["stats"]["pir"]) == \
        ("Amy Two", "Alpha", "Gamma", 22)
    assert isinstance(top["player"]["id"], int) and isinstance(top["game_id"], int)

    missing = client.get("/performances", params={"competition": "eurocup"})
    assert missing.status_code == 404 and "No eurocup games" in missing.json()["detail"]
    assert client.get("/performances", params={"competition": "nfl"}).status_code == 422
    assert client.get("/performances", params={"competition": "euroleague", "limit": 0}).status_code == 422
    assert client.get("/performances").status_code == 422
