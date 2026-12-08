"""A question that names no league is about the league the player or team plays in.

Hand-made games: Greek Guy plays only in the Greek league, Two Leagues plays in
both the Euroleague and the Greek league, and Gamma (a team) only in the Greek
league.
"""
import pytest

import database.db as db
from api.models import QuerySpec
from api.service import with_own_league
from database.repositories import save_game_bundle
from database.schema import create_tables

LEAGUES = {"E": {"name": "EuroLeague", "source_competition_id": "E"},
           "GBL": {"name": "Greek Basket League", "source_competition_id": "GBL"}}


def _game(code, league, home, away, players, season="2026-27"):
    return {
        "source": "test", "source_game_id": code, "competition": LEAGUES[league], "season": {"name": season},
        "home_team": {"name": home, "source_team_id": home}, "away_team": {"name": away, "source_team_id": away},
        "start_time": "2026-10-01T19:00:00Z", "home_score": 80, "away_score": 70,
        "appearances": [{"team": "home", "player": {"name": p, "source_player_id": p}} for p in players],
        "stats": [{"entity_type": "player", "team": "home", "player": {"name": p, "source_player_id": p},
                   "stat_name": "points", "stat_value": 10} for p in players],
    }


@pytest.fixture(autouse=True)
def league(tmp_path):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path / "league.db")
    create_tables()
    save_game_bundle(_game("G1", "GBL", "Gamma", "Delta", ["Greek Guy", "Two Leagues"]))
    save_game_bundle(_game("G2", "GBL", "Gamma", "Delta", ["Greek Guy"], season="2025-26"))
    save_game_bundle(_game("E1", "E", "Alpha", "Beta", ["Two Leagues"]))
    yield
    db.DATABASE_FILE = original


def _league(**fields):
    return with_own_league(QuerySpec(stats=["points"], **fields)).competition


def test_a_greek_league_player_gets_the_greek_league():
    assert _league(player="Greek Guy", season="2026-27") == "greek_league"
    assert _league(team="Gamma") == "greek_league"


def test_the_euroleague_stays_when_they_play_there():
    assert _league(player="Two Leagues", season="2026-27") == "euroleague"
    assert _league(team="Alpha") == "euroleague"


def test_a_named_league_is_kept():
    assert _league(player="Greek Guy", competition="euroleague") == "euroleague"


def test_no_games_in_the_asked_season_looks_at_all_seasons():
    assert _league(player="Greek Guy", season="2024-25") == "greek_league"


def test_unknown_names_are_left_to_the_query():
    assert _league(player="Nobody Here") == "euroleague"
