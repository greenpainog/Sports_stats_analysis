"""The team page (analysis/teams.py, GET /teams/{id}).

Hand-made Euroleague 2026-27: Alpha beats Beta at home, loses at Gamma, Beta beats
Gamma, then Alpha beats Beta in the playoffs. Turnovers: Alpha 10 a game, Beta 15,
Gamma 12. Alpha also has a Greek league game and a 2025-26 Euroleague game, and
one fixture still to come. Ace plays for Alpha.
"""
import pytest
from fastapi.testclient import TestClient

import database.db as db
from analysis.teams import team_page
from api.main import app
from database.repositories import save_game_bundle
from database.schema import create_tables

NOW = "2026-12-09T12:00:00Z"
TURNOVERS = {"Alpha": 10, "Beta": 15, "Gamma": 12, "Delta": 9}
LEAGUES = {"E": {"name": "EuroLeague", "source_competition_id": "E"},
           "GBL": {"name": "Greek Basket League", "source_competition_id": "GBL"}}
ACE = {"name": "Ace", "source_player_id": "P000001"}


def _game(code, day, home, away, score, league="E", season="2026-27", phase="regular_season"):
    home_score, away_score = score
    stats = [{"entity_type": "team", "team": side, "stat_name": name, "stat_value": value}
             for side, team, points in (("home", home, home_score), ("away", away, away_score))
             for name, value in (("points", points), ("turnovers", TURNOVERS[team]))]
    ace_side = "home" if home == "Alpha" else "away" if away == "Alpha" else None
    return {
        "source": "euroleague", "source_game_id": code, "competition": LEAGUES[league], "season": {"name": season},
        "home_team": {"name": home, "source_team_id": home.upper()},
        "away_team": {"name": away, "source_team_id": away.upper()},
        "start_time": f"{day}T19:00:00Z", "home_score": home_score, "away_score": away_score, "phase": phase,
        "status": "finished",
        "appearances": [{"team": ace_side, "player": ACE}] if ace_side else [],
        "stats": stats + ([{"entity_type": "player", "team": ace_side, "player": ACE, "stat_name": "points",
                            "stat_value": 20}] if ace_side else []),
    }


@pytest.fixture(autouse=True)
def league(tmp_path):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path / "teams.db")
    create_tables()
    save_game_bundle(_game("E2025-1", "2025-10-01", "Alpha", "Beta", (70, 72), season="2025-26"))
    save_game_bundle(_game("E2026-1", "2026-10-01", "Alpha", "Beta", (80, 70)))
    save_game_bundle(_game("E2026-2", "2026-10-08", "Gamma", "Alpha", (90, 75)))
    save_game_bundle(_game("E2026-3", "2026-10-15", "Beta", "Gamma", (85, 80)))
    save_game_bundle(_game("E2026-4", "2026-11-20", "Alpha", "Beta", (88, 80), phase="playoffs"))
    save_game_bundle(_game("GBL2026-1", "2026-10-04", "Alpha", "Delta", (95, 60), league="GBL"))
    conn = db.get_connection()
    with conn:
        season = conn.execute("""SELECT s.id FROM seasons s JOIN competitions c ON c.id = s.competition_id
                                 WHERE c.source_competition_id = 'E' AND s.name = '2026-27'""").fetchone()[0]
        team = lambda code: conn.execute("SELECT id FROM teams WHERE source_team_id = ?", (code,)).fetchone()[0]
        conn.execute("""INSERT INTO fixtures (season_id, source, source_game_id, start_time, home_team_id,
                        away_team_id, round_number, phase, venue, time_confirmed)
                        VALUES (?, 'euroleague', 'E2026-9', '2026-12-20T19:00:00Z', ?, ?, 9, 'playoffs', 'Hall', 1)""",
                     (season, team("GAMMA"), team("ALPHA")))
    ids = {name: team(name.upper()) for name in ("Alpha", "Beta", "Gamma")}
    conn.close()
    yield ids
    db.DATABASE_FILE = original


def test_main_league_record_and_games(league):
    page = team_page(league["Alpha"], now=NOW)
    assert (page.competition, page.season, page.seasons) == ("euroleague", "2026-27", ["2026-27", "2025-26"])
    assert page.leagues == [("euroleague", 3), ("greek_league", 1)]
    assert (page.wins, page.losses, page.home, page.away) == (2, 1, (2, 0), (0, 1))
    assert [(g.wins, g.losses, g.venue, g.phase) for g in page.games] == [
        (1, 0, "home", "regular_season"), (1, 1, "away", "regular_season"), (2, 1, "home", "playoffs")]
    assert page.team_names[page.games[1].opponent_id] == "Gamma"
    assert page.games[0].stats["turnovers"] == 10


def test_standings_and_upcoming(league):
    page = team_page(league["Alpha"], now=NOW)
    assert len(page.standings.teams) == 3 and page.standing.team_id == league["Alpha"]
    assert (page.standing.wins, page.standing.losses) == (1, 1)  # regular season only
    assert [(u.start_time, u.venue, page.team_names[u.opponent_id], u.source_game_id) for u in page.upcoming] == [
        ("2026-12-20T19:00:00Z", "away", "Gamma", "E2026-9")]


def test_stats_rank_one_is_best(league):
    page = team_page(league["Alpha"], now=NOW)
    lines = {s.stat: s for s in page.stats}
    assert page.team_count == 3
    assert (lines["points"].value, lines["points"].rank) == (81.0, 2)  # Gamma scores 85
    assert (lines["turnovers"].value, lines["turnovers"].rank) == (10.0, 1)  # fewest
    # Allowed: Alpha 80.0, Gamma 80.0, Beta 82.7 -> Alpha shares the best rank.
    assert (lines["points"].opponent, lines["points"].opponent_rank) == (80.0, 1)
    # Forced: opponents had 15, 12, 15 turnovers against Alpha -> 14.0, the most.
    assert (lines["turnovers"].opponent, lines["turnovers"].opponent_rank) == (14.0, 1)


def test_players_and_history(league):
    page = team_page(league["Alpha"], now=NOW)
    assert [(p.name, p.averages.games, p.averages.per_game["points"]) for p in page.players] == [("Ace", 3, 20)]
    assert page.players[0].bio["height_cm"] is None
    assert [(h.season, h.wins, h.losses, h.regular_wins, h.furthest) for h in page.history] == [
        ("2026-27", 2, 1, 1, "playoffs"), ("2025-26", 0, 1, 0, "regular_season")]
    assert page.history[0].margin_per_game == 1.0  # (10 - 15 + 8) / 3


def test_other_league_and_season(league):
    greek = team_page(league["Alpha"], "greek_league", now=NOW)
    assert (greek.season, greek.wins, greek.losses, greek.upcoming) == ("2026-27", 1, 0, [])
    older = team_page(league["Alpha"], season="2025-26", now=NOW)
    assert (older.season, older.wins, older.losses, older.leagues) == ("2025-26", 0, 1, [("euroleague", 1)])
    assert team_page(league["Alpha"], "eurocup", now=NOW).season is None  # never played there
    assert team_page(999999, now=NOW) is None


def test_api(league):
    client = TestClient(app)
    body = client.get(f"/teams/{league['Alpha']}").json()
    assert body["team"]["name"] == "Alpha" and body["record"]["wins"] == 2
    assert [g["opponent"]["name"] for g in body["games"]] == ["Beta", "Gamma", "Beta"]
    assert body["standing"]["team"]["name"] == "Alpha" and len(body["standings"]["teams"]) == 3
    assert body["players"][0]["player"]["name"] == "Ace"
    assert client.get("/teams/999999").status_code == 404
    assert client.get(f"/teams/{league['Alpha']}", params={"competition": "nfl"}).status_code == 422
    assert client.get("/teams/1", params={"competition": "nba"}).status_code == 400
