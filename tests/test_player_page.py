"""The player page (analysis/players.py, GET /players/{id}) and the bios behind it (ingestion/bios.py).

Hand-made games for Two Leagues: a 2025-26 Euroleague game and a 2026-27 one for
Alpha (both against Beta), and a 2026-27 Greek league game for Gamma, with no
plus_minus (like the real Greek data). Alpha's next game is against Beta.
"""
import pytest
from fastapi.testclient import TestClient

import database.db as db
from analysis.players import player_page
from api.main import app
from database.schema import create_tables
from ingestion import bios

NOW = "2026-12-09T12:00:00Z"
LEAGUES = {"E": {"name": "EuroLeague", "source_competition_id": "E"},
           "GBL": {"name": "Greek Basket League", "source_competition_id": "GBL"}}
PLAYER = {"name": "Two Leagues", "source_player_id": "P000007"}


def _game(code, league, season, day, home, away, score, stats, started=True):
    home_score, away_score = score
    return {
        "source": "euroleague", "source_game_id": code, "competition": LEAGUES[league], "season": {"name": season},
        "home_team": {"name": home, "source_team_id": home.upper()},
        "away_team": {"name": away, "source_team_id": away.upper()},
        "start_time": f"{day}T19:00:00Z", "home_score": home_score, "away_score": away_score,
        "appearances": [{"team": "home", "player": PLAYER, "started": started}],
        "stats": [{"entity_type": "player", "team": "home", "player": PLAYER, "stat_name": stat, "stat_value": value}
                  for stat, value in stats.items()],
    }


@pytest.fixture(autouse=True)
def league(tmp_path):
    from database.repositories import save_game_bundle

    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path / "players.db")
    create_tables()
    save_game_bundle(_game("E2025-1", "E", "2025-26", "2025-10-02", "Alpha", "Beta", (70, 80),
                           {"points": 10, "fg3_made": 1, "fg3_attempted": 5, "plus_minus": -6, "minutes": 30}))
    save_game_bundle(_game("G2026-1", "GBL", "2026-27", "2026-10-01", "Gamma", "Delta", (90, 60),
                           {"points": 8, "fg3_made": 0, "fg3_attempted": 1, "minutes": 20}, started=None))
    save_game_bundle(_game("E2026-1", "E", "2026-27", "2026-10-02", "Alpha", "Beta", (80, 75),
                           {"points": 20, "fg3_made": 3, "fg3_attempted": 5, "plus_minus": 5, "minutes": 32}))
    conn = db.get_connection()
    with conn:
        season = conn.execute("""SELECT s.id FROM seasons s JOIN competitions c ON c.id = s.competition_id
                                 WHERE c.source_competition_id = 'E' AND s.name = '2026-27'""").fetchone()[0]
        team = lambda code: conn.execute("SELECT id FROM teams WHERE source_team_id = ?", (code,)).fetchone()[0]
        for code, day in (("E2026-9", "2026-12-20"), ("E2026-8", "2026-12-01")):  # one ahead, one already past
            conn.execute("""INSERT INTO fixtures (season_id, source, source_game_id, start_time, home_team_id,
                            away_team_id, round_number, phase, venue, time_confirmed)
                            VALUES (?, 'euroleague', ?, ?, ?, ?, 9, 'regular_season', 'Hall', 1)""",
                         (season, code, f"{day}T19:00:00Z", team("ALPHA"), team("BETA")))
    conn.close()
    yield
    db.DATABASE_FILE = original


def _player_id():
    conn = db.get_connection()
    try:
        return conn.execute("SELECT id FROM players WHERE source_player_id = 'P000007'").fetchone()[0]
    finally:
        conn.close()


def test_seasons_per_league_newest_first():
    page = player_page(_player_id(), now=NOW)
    assert [(s.competition, s.season, s.averages.games) for s in page.seasons] == [
        ("euroleague", "2026-27", 1), ("greek_league", "2026-27", 1), ("euroleague", "2025-26", 1)]
    greek = page.seasons[1].averages
    assert greek.per_game["points"] == 8 and greek.per_game["plus_minus"] is None  # not a 0


def test_career_adds_up_the_loaded_seasons_per_league():
    page = player_page(_player_id(), now=NOW)
    euroleague = next(s for s in page.career if s.competition == "euroleague")
    assert (euroleague.averages.games, euroleague.averages.wins, euroleague.averages.losses) == (2, 1, 1)
    assert euroleague.averages.per_game["points"] == 15
    assert euroleague.averages.shooting["fg3_pct"] == {"made": 4, "attempted": 10, "pct": 40.0}
    assert [s.competition for s in page.career] == ["euroleague", "greek_league"]


def test_game_log_is_the_latest_season_in_every_league():
    page = player_page(_player_id(), now=NOW)
    assert page.season == "2026-27"
    assert [(g.competition, g.stats["points"], g.venue, g.started) for g in page.games] == [
        ("euroleague", 20, "home", True), ("greek_league", 8, "home", None)]
    assert page.team_names[page.team_id] == "Alpha"  # his latest game's team
    older = player_page(_player_id(), season="2025-26", now=NOW)
    assert [g.stats["points"] for g in older.games] == [10]


def test_next_game_with_his_record_against_that_opponent():
    page = player_page(_player_id(), now=NOW)
    upcoming = page.next_game
    assert upcoming.start_time == "2026-12-20T19:00:00Z"  # not the fixture already past
    assert (upcoming.venue, page.team_names[upcoming.opponent_id], upcoming.source_game_id) == ("home", "Beta", "E2026-9")
    assert (upcoming.versus.games, upcoming.versus.wins, upcoming.versus.per_game["points"]) == (2, 1, 15)
    assert player_page(_player_id(), now="2027-01-01T00:00:00Z").next_game is None


def test_unknown_player():
    assert player_page(999999, now=NOW) is None


def test_a_database_without_bio_columns_gives_an_empty_bio():
    conn = db.get_connection()
    with conn:
        for column in ("position", "jersey", "height_cm", "weight_kg", "birth_date", "birth_country"):
            conn.execute(f"ALTER TABLE players DROP COLUMN {column}")
    conn.close()
    page = player_page(_player_id(), now=NOW)
    assert page.bio.height_cm is None and page.seasons


def test_bio_from_the_people_list(monkeypatch):
    entries = [  # he left Gamma (inactive) and is active at Alpha with shirt 7
        {"type": "J", "active": False, "dorsal": "21", "positionName": "Guard",
         "person": {"code": "7", "height": 0, "weight": 90, "birthDate": "2000-12-10T00:00:00",
                    "country": {"name": "Greece"}, "birthCountry": {"name": "Greece"}}},
        {"type": "J", "active": True, "dorsal": " 7 ", "positionName": "Forward",
         "person": {"code": "7", "height": 201, "birthDate": "2000-12-10T00:00:00", "country": {"name": "Greece"}}},
        {"type": "E", "active": True, "person": {"code": "8", "height": 180}},  # a coach: ignored
    ]
    monkeypatch.setattr(bios, "people", lambda competition, season, download=False: entries)
    conn = db.get_connection()
    try:
        assert bios.fill_bios(conn) == 1
    finally:
        conn.close()
    bio = player_page(_player_id(), now=NOW).bio
    assert (bio.position, bio.jersey, bio.height_cm, bio.weight_kg) == ("Forward", "7", 201, 90)
    assert (bio.birth_date, bio.age, bio.country) == ("2000-12-10", 25, "Greece")  # 26 tomorrow


def test_api():
    client = TestClient(app)
    body = client.get(f"/players/{_player_id()}").json()
    assert body["player"]["name"] == "Two Leagues" and body["team"]["name"] == "Alpha"
    assert [g["opponent"]["name"] for g in body["games"]] == ["Beta", "Delta"]
    assert body["seasons"][0]["teams"][0]["name"] == "Alpha"
    assert body["bio"]["height_cm"] is None  # no people list loaded
    assert client.get("/players/999999").status_code == 404
    assert client.get(f"/players/{_player_id()}", params={"season": "2025"}).status_code == 422
