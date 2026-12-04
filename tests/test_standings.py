"""League tables: ranking, the tiebreakers, overtime points, EuroCup groups, Greek league points, GET /standings.

The Euroleague games (2024-25), in order:
  g1 Alpha 80 - 78 Beta
  g2 Delta 90 - 70 Alpha
  g3 Beta 100 - 60 Delta
  g4 Delta 85 - 80 Gamma   after overtime: 73 - 73 in regulation (OT 12 - 7)
After g1-g4 Alpha and Beta are both 1-1 and have met once: the overall point
difference decides (Beta +38, Alpha -18), though Alpha won the meeting.
"Home and away" adds:
  g5 Beta 79 - 78 Alpha
  g6 Alpha 70 - 60 Gamma
  g7 Gamma 70 - 60 Beta
Now both are 2-2 and have met twice: head-to-head 1-1, and Alpha is +1 in those
games (+2, -1), so Alpha is ahead although Beta's overall difference is better.
"""
import pytest
from fastapi.testclient import TestClient

import database.db as db
from analysis.standings import standings
from analysis.stat_query import QueryError
from api.main import app
from database.repositories import save_game_bundle
from database.schema import create_tables
from ingestion import euroleague

TEAMS = {code: {"name": name, "source_team_id": code}
         for code, name in (("ALP", "Alpha"), ("BET", "Beta"), ("GAM", "Gamma"), ("DEL", "Delta"))}
EUROLEAGUE = {"name": "Test League", "source_competition_id": "E"}
EUROCUP = {"name": "Test Cup", "source_competition_id": "U"}
GREEK = {"name": "Test Greek League", "source_competition_id": "GBL"}


def _game(code, day, home, away, home_score, away_score, competition=EUROLEAGUE, group="Regular Season",
          season="2024-25", ot=None, phase="regular_season"):
    stats = []
    if ot:  # overtime points as the loader stores them: a team row with period 'ot'
        stats = [{"entity_type": "team", "team": side, "stat_name": "points", "stat_value": points, "period": "ot"}
                 for side, points in zip(("home", "away"), ot)]
    return {
        "source": "test", "source_game_id": code, "competition": competition, "season": {"name": season},
        "home_team": TEAMS[home], "away_team": TEAMS[away], "start_time": f"{day}T19:00:00Z",
        "home_score": home_score, "away_score": away_score, "phase": phase, "round_number": 1,
        "group_name": group, "stats": stats,
    }


MET_ONCE = [
    _game("g1", "2024-10-01", "ALP", "BET", 80, 78),
    _game("g2", "2024-10-02", "DEL", "ALP", 90, 70),
    _game("g3", "2024-10-03", "BET", "DEL", 100, 60),
    _game("g4", "2024-10-04", "DEL", "GAM", 85, 80, ot=(12, 7)),
]
HOME_AND_AWAY = MET_ONCE + [
    _game("g5", "2024-10-05", "BET", "ALP", 79, 78),
    _game("g6", "2024-10-06", "ALP", "GAM", 70, 60),
    _game("g7", "2024-10-07", "GAM", "BET", 70, 60),
]


@pytest.fixture
def load(tmp_path):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path / "league.db")
    create_tables()

    def save(games):
        for game in games:
            save_game_bundle(game)

    yield save
    db.DATABASE_FILE = original


def _order(table):
    return [(row.team, row.wins, row.losses) for row in table.groups[0].teams]


def test_teams_that_met_once_are_split_by_point_difference(load):
    load(MET_ONCE)
    table = standings("euroleague")
    assert (table.season, table.games, len(table.groups), table.groups[0].name) == ("2024-25", 4, 1, None)
    assert _order(table) == [("Delta", 2, 1), ("Beta", 1, 1), ("Alpha", 1, 1), ("Gamma", 0, 1)]
    assert [row.rank for row in table.groups[0].teams] == [1, 2, 3, 4]


def test_teams_that_met_home_and_away_are_split_head_to_head(load):
    load(HOME_AND_AWAY)
    teams = standings("euroleague").groups[0].teams
    assert [(row.team, row.wins, row.losses, row.point_diff) for row in teams] == [
        ("Delta", 2, 1, -20), ("Alpha", 2, 2, -9), ("Beta", 2, 2, 29), ("Gamma", 1, 2, 0)]


def test_overtime_points_are_left_out(load):
    load(MET_ONCE)
    rows = {row.team: row for row in standings("euroleague").groups[0].teams}
    delta, gamma = rows["Delta"], rows["Gamma"]
    assert (delta.points_for, delta.points_against) == (90 + 60 + 73, 70 + 100 + 73)
    assert (gamma.wins, gamma.losses, gamma.points_for, gamma.points_against) == (0, 1, 73, 73)


def test_row_details(load):
    load(HOME_AND_AWAY)
    alpha = next(row for row in standings("euroleague").groups[0].teams if row.team == "Alpha")
    assert (alpha.played, alpha.win_pct, alpha.league_points) == (4, 50.0, None)
    assert (alpha.home_wins, alpha.home_losses, alpha.away_wins, alpha.away_losses) == (2, 0, 0, 2)
    assert (alpha.last_games, alpha.streak) == (["W", "L", "L", "W"], "W1")


def test_eurocup_groups_get_a_table_each(load):
    load([_game("u1", "2024-10-01", "ALP", "BET", 80, 70, competition=EUROCUP, group="B"),
          _game("u2", "2024-10-01", "GAM", "DEL", 80, 90, competition=EUROCUP, group="A"),
          _game("u3", "2025-04-01", "DEL", "ALP", 80, 70, competition=EUROCUP, group=None, phase="playoffs")])
    table = standings("eurocup")
    assert [(g.name, [row.team for row in g.teams]) for g in table.groups] == [
        ("A", ["Delta", "Gamma"]), ("B", ["Alpha", "Beta"])]  # the playoff game doesn't count
    assert table.games == 2


def test_greek_league_ranks_by_league_points(load):
    load([_game(f"p{i}", f"2024-10-0{i}", home, away, hs, as_, competition=GREEK, group=None)
          for i, (home, away, hs, as_) in enumerate([
              ("ALP", "GAM", 80, 70), ("ALP", "DEL", 80, 70), ("DEL", "ALP", 80, 70), ("GAM", "ALP", 70, 80),
              ("BET", "GAM", 80, 70), ("BET", "DEL", 80, 70), ("GAM", "BET", 70, 80)], start=1)])
    teams = standings("greek_league").groups[0].teams
    # Alpha 3-1 = 7 points is ahead of Beta 3-0 = 6, although Beta has not lost.
    assert [(row.team, row.wins, row.losses, row.league_points) for row in teams[:2]] == [
        ("Alpha", 3, 1, 7), ("Beta", 3, 0, 6)]


def test_this_season_by_default_or_a_chosen_one(load):
    load(MET_ONCE + [_game("n1", "2025-10-01", "GAM", "ALP", 90, 80, season="2025-26")])
    assert (standings("euroleague").season, standings("euroleague").games) == ("2025-26", 1)
    assert standings("euroleague", "2024-25").games == 4
    assert standings("euroleague", "2023-24") is None
    assert standings("eurocup") is None
    with pytest.raises(QueryError, match="competition must be"):
        standings("nba")


def test_standings_endpoint(load):
    load(HOME_AND_AWAY)
    client = TestClient(app)
    body = client.get("/standings", params={"competition": "euroleague"}).json()
    assert (body["season"], body["games"], body["groups"][0]["name"]) == ("2024-25", 7, None)
    alpha = body["groups"][0]["teams"][1]
    assert (alpha["rank"], alpha["team"]["name"], alpha["wins"], alpha["last_games"], alpha["streak"]) == \
        (2, "Alpha", 2, ["W", "L", "L", "W"], "W1")
    assert isinstance(alpha["team"]["id"], int)

    missing = client.get("/standings", params={"competition": "euroleague", "season": "2023-24"})
    assert missing.status_code == 404 and "for 2023-24" in missing.json()["detail"]
    assert client.get("/standings", params={"competition": "euroleague", "season": "2024"}).status_code == 422
    assert client.get("/standings", params={"competition": "nba"}).status_code == 422


# --- EuroCup groups from the season's game list ------------------------------------------

def _listed(code, phase, group):
    return {"gameCode": code, "phaseType": {"code": phase}, "group": {"rawName": group}}


def test_group_names_come_from_the_regular_season_only():
    assert euroleague.group_name(_listed(1, "RS", "A ")) == "A"
    assert euroleague.group_name(_listed(1, "RS", "Regular Season")) == "Regular Season"
    assert euroleague.group_name(_listed(1, "PO", "PLAYOFF A")) is None


def test_fill_group_names_for_games_loaded_before_groups_were_kept(load, monkeypatch):
    load([dict(_game("U2024-1", "2024-10-01", "ALP", "BET", 80, 70, competition=EUROCUP, group=None),
               source=euroleague.SOURCE)])
    listed = {1: _listed(1, "RS", "B"), 2: _listed(2, "RS", "A")}  # game 2 isn't loaded: skipped
    monkeypatch.setattr(euroleague, "fetch_season_games", lambda *args, **kwargs: listed)
    conn = db.get_connection()
    try:
        assert euroleague.fill_group_names(conn, "U", 2024) == 1
        assert euroleague.fill_group_names(conn, "U", 2024) == 0  # already filled
    finally:
        conn.close()
    assert standings("eurocup").groups[0].teams[0].team == "Alpha"
    assert [g.name for g in standings("eurocup").groups] == [None]  # one group: shown as one table
