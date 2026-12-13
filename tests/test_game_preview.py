"""The game preview (analysis/game_preview.py, GET /previews/{competition}/{id}).

Hand-made Euroleague 2026-27: Alpha beats Beta, loses at Gamma, beats Gamma;
Alpha hosts Beta on 20 December (fixture E2026-9). Alpha also beat Beta in the
Greek league, and Gamma beat Alpha in 2025-26. Ace plays every Alpha game (20
points, 30 against Beta in the Greek league); Cameo scored 30 in his one Alpha
game. Bo plays for Beta (15, then 5 in Greek), and played for Gamma in 2025-26 (25).
"""
import pytest
from fastapi.testclient import TestClient

import database.db as db
from analysis.game_preview import game_preview
from analysis.stat_query import QueryError
from api.main import app
from database.repositories import save_game_bundle
from database.schema import create_tables

NOW = "2026-12-09T12:00:00Z"
LEAGUES = {"E": {"name": "EuroLeague", "source_competition_id": "E"},
           "GBL": {"name": "Greek Basket League", "source_competition_id": "GBL"}}
ACE = {"name": "Ace", "source_player_id": "P000001"}
BO = {"name": "Bo", "source_player_id": "P000002"}
CAMEO = {"name": "Cameo", "source_player_id": "P000003"}


def _game(code, day, home, away, score, players, league="E", season="2026-27"):
    """players: [(side, player, points)]."""
    home_score, away_score = score
    stats = [{"entity_type": "team", "team": side, "stat_name": "points", "stat_value": points}
             for side, points in (("home", home_score), ("away", away_score))]
    stats += [{"entity_type": "player", "team": side, "player": player, "stat_name": "points", "stat_value": points}
              for side, player, points in players]
    return {
        "source": "euroleague", "source_game_id": code, "competition": LEAGUES[league], "season": {"name": season},
        "home_team": {"name": home, "source_team_id": home.upper()},
        "away_team": {"name": away, "source_team_id": away.upper()},
        "start_time": f"{day}T19:00:00Z", "home_score": home_score, "away_score": away_score,
        "phase": "regular_season", "status": "finished",
        "appearances": [{"team": side, "player": player} for side, player, _ in players],
        "stats": stats,
    }


@pytest.fixture(autouse=True)
def league(tmp_path):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path / "preview.db")
    create_tables()
    save_game_bundle(_game("E2025-1", "2025-10-01", "Gamma", "Alpha", (72, 70),
                           [("home", BO, 25), ("away", ACE, 10)], season="2025-26"))
    save_game_bundle(_game("E2026-1", "2026-10-01", "Alpha", "Beta", (80, 70),
                           [("home", ACE, 20), ("home", CAMEO, 30), ("away", BO, 15)]))
    save_game_bundle(_game("GBL2026-1", "2026-10-04", "Alpha", "Beta", (95, 60),
                           [("home", ACE, 30), ("away", BO, 5)], league="GBL"))
    save_game_bundle(_game("E2026-2", "2026-10-08", "Gamma", "Alpha", (90, 75), [("away", ACE, 20)]))
    save_game_bundle(_game("E2026-3", "2026-10-15", "Alpha", "Gamma", (85, 80), [("home", ACE, 20)]))
    conn = db.get_connection()
    with conn:
        season = conn.execute("""SELECT s.id FROM seasons s JOIN competitions c ON c.id = s.competition_id
                                 WHERE c.source_competition_id = 'E' AND s.name = '2026-27'""").fetchone()[0]
        team = lambda code: conn.execute("SELECT id FROM teams WHERE source_team_id = ?", (code,)).fetchone()[0]
        conn.execute("""INSERT INTO fixtures (season_id, source, source_game_id, start_time, home_team_id,
                        away_team_id, round_number, phase, venue, time_confirmed)
                        VALUES (?, 'euroleague', 'E2026-9', '2026-12-20T19:00:00Z', ?, ?, 9, 'regular_season',
                                'Hall', 1)""", (season, team("ALPHA"), team("BETA")))
    ids = {name: team(name.upper()) for name in ("Alpha", "Beta", "Gamma")}
    ids.update({p["name"]: conn.execute("SELECT id FROM players WHERE source_player_id = ?",
                                        (p["source_player_id"],)).fetchone()[0] for p in (ACE, BO, CAMEO)})
    conn.close()
    yield ids
    db.DATABASE_FILE = original


def test_fixture_and_both_records(league):
    p = game_preview("euroleague", "E2026-9", now=NOW)
    assert (p.status, p.game_id, p.season, p.arena, p.round_number) == ("scheduled", None, "2026-27", "Hall", 9)
    assert (p.home.team_id, p.away.team_id) == (league["Alpha"], league["Beta"])
    home, away = p.home, p.away
    assert (home.wins, home.losses, home.home, home.away, home.last_10, home.streak) == (
        2, 1, (2, 0), (0, 1), (2, 1), "W1")
    assert (away.wins, away.losses, away.streak) == (0, 1, "L1")
    assert [(g.competition, g.venue, g.opponent_id, g.team_score, g.opponent_score) for g in home.season_games] == [
        ("euroleague", "home", league["Gamma"], 85, 80), ("euroleague", "away", league["Gamma"], 75, 90),
        ("greek_league", "home", league["Beta"], 95, 60), ("euroleague", "home", league["Beta"], 80, 70)]
    assert len(p.standings) == 1 and [r.team_id for r in p.standings[0].teams][:1] == [home.standing.team_id]
    assert p.team_count == 3 and p.team_names[league["Gamma"]] == "Gamma"
    assert next(s for s in home.stats if s.stat == "points").value == 80


def test_stats_at_home_and_away(league):
    p = game_preview("euroleague", "E2026-9", now=NOW)
    points = lambda lines: next((s.value, s.rank, s.opponent) for s in lines if s.stat == "points")
    assert (p.home.venue_games, p.away.venue_games) == ({"home": 2, "away": 1}, {"home": 0, "away": 1})
    assert points(p.home.stats) == (80, 2, 80)  # Euroleague only: 80, 75, 85; Gamma 85
    assert points(p.home.venue_stats["home"]) == (82.5, 2, 75)  # 80 and 85; Gamma scored 90 at home
    assert points(p.home.venue_stats["away"]) == (75, 2, 90)  # Gamma scored 80 at Alpha, Beta 70
    assert p.away.venue_stats["home"] == []


def test_leaders_need_half_the_games(league):
    p = game_preview("euroleague", "E2026-9", now=NOW)
    points = next(l for l in p.home.leaders if l.stat == "points")
    assert (points.player_id, points.value, points.games) == (league["Ace"], 20, 3)  # Cameo: 30 in 1 of 3 games
    assert [(l.name, l.value) for l in p.away.leaders if l.stat == "points"] == [("Bo", 15)]


def test_versus_counts_every_club_and_league(league):
    p = game_preview("euroleague", "E2026-9", now=NOW)
    ace = next(pl for pl in p.home.players if pl.player_id == league["Ace"])
    assert (ace.averages.games, ace.versus.games, ace.versus.per_game["points"]) == (3, 2, 25)
    bo = next(pl for pl in p.away.players if pl.player_id == league["Bo"])
    assert (bo.averages.games, bo.versus.games, bo.versus.per_game["points"]) == (1, 3, 15)
    cameo = next(pl for pl in p.home.players if pl.player_id == league["Cameo"])
    assert cameo.versus.games == 1


def test_head_to_head_every_league_newest_first(league):
    p = game_preview("euroleague", "E2026-9", now=NOW)
    assert [(m.competition, m.home_score, m.away_score) for m in p.head_to_head] == [
        ("greek_league", 95, 60), ("euroleague", 80, 70)]


def test_played_game_and_unknown_ids(league):
    p = game_preview("euroleague", "E2026-1", now=NOW)
    assert (p.status, p.home_score, p.away_score, p.arena) == ("final", 80, 70, None)
    assert p.game_id is not None
    assert game_preview("euroleague", "E2026-99", now=NOW) is None
    assert game_preview("greek_league", "E2026-9", now=NOW) is None  # the id belongs to another league
    with pytest.raises(QueryError):
        game_preview("nba", "E2026-9")


def test_endpoint(league):
    client = TestClient(app)
    body = client.get("/previews/euroleague/E2026-9").json()
    assert (body["status"], body["arena"], body["home"]["team"]["name"], body["away"]["team"]["name"]) == (
        "scheduled", "Hall", "Alpha", "Beta")
    assert body["home"]["record"]["wins"] == 2 and body["home"]["last_10_wins"] == 2
    assert body["home"]["leaders"][0]["player"]["name"] == "Ace"
    ace = next(pl for pl in body["home"]["players"] if pl["player"]["name"] == "Ace")
    assert ace["versus"]["games"] == 2
    assert [m["competition"] for m in body["head_to_head"]] == ["greek_league", "euroleague"]
    assert [g["competition"] for g in body["home"]["season_games"]] == [
        "euroleague", "euroleague", "greek_league", "euroleague"]
    assert body["home"]["season_games"][0]["opponent"]["name"] == "Gamma"
    assert body["home"]["venue_stats"]["away"]["games"] == 1
    assert body["home"]["venue_stats"]["home"]["stats"][0] == {
        "stat": "points", "value": 82.5, "rank": 2, "opponent": 75, "opponent_rank": 1}
    assert client.get("/previews/euroleague/E2026-99").status_code == 404
    assert client.get("/previews/nba/E2026-9").status_code == 422
