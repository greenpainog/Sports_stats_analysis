"""A question that names no league is about the league(s) the player or team plays in.

Hand-made games: Greek Guy plays only in the Greek league, Two Leagues plays in
both the Euroleague (20 points, plus_minus 5) and the Greek league (10 points, no
plus_minus, as in the real Greek data), Gamma (a team) only in the Greek league.
"""
import pytest

import database.db as db
from analysis.stat_query import query_stats
from api.models import MatchupSpec, QuerySpec
from api.service import answer_spec, matchup_in_own_league, with_own_league
from database.repositories import save_game_bundle
from database.schema import create_tables

LEAGUES = {"E": {"name": "EuroLeague", "source_competition_id": "E"},
           "GBL": {"name": "Greek Basket League", "source_competition_id": "GBL"}}


def _game(code, league, home, away, players, season="2026-27", points=10, plus_minus=None):
    return {
        "source": "test", "source_game_id": code, "competition": LEAGUES[league], "season": {"name": season},
        "home_team": {"name": home, "source_team_id": home}, "away_team": {"name": away, "source_team_id": away},
        "start_time": f"{season[:4]}-10-0{1 if league == 'GBL' else 2}T19:00:00Z",
        "home_score": 80, "away_score": 70,
        "appearances": [{"team": "home", "player": {"name": p, "source_player_id": p}} for p in players],
        "stats": [{"entity_type": "player", "team": "home", "player": {"name": p, "source_player_id": p},
                   "stat_name": "points", "stat_value": points} for p in players]
                 + [{"entity_type": "player", "team": "home", "player": {"name": p, "source_player_id": p},
                     "stat_name": "plus_minus", "stat_value": plus_minus}
                    for p in players if plus_minus is not None],
    }


@pytest.fixture(autouse=True)
def league(tmp_path):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path / "league.db")
    create_tables()
    save_game_bundle(_game("G1", "GBL", "Gamma", "Delta", ["Greek Guy", "Two Leagues"]))
    save_game_bundle(_game("G2", "GBL", "Gamma", "Delta", ["Greek Guy"], season="2025-26"))
    save_game_bundle(_game("E1", "E", "Alpha", "Beta", ["Two Leagues"], points=20, plus_minus=5))
    yield
    db.DATABASE_FILE = original


def _league(stats=("points",), **fields):
    return with_own_league(QuerySpec(stats=list(stats), **fields)).competition


def test_a_greek_league_player_gets_the_greek_league():
    assert _league(player="Greek Guy", season="2026-27") == "greek_league"
    assert _league(team="Gamma") == "greek_league"


def test_the_euroleague_stays_when_they_only_play_there():
    assert _league(team="Alpha") == "euroleague"


def test_two_leagues_means_all_leagues():
    assert _league(player="Two Leagues", season="2026-27") == "all"


def test_a_league_without_the_stat_is_left_out():
    # The Greek league has no player plus_minus: only the Euroleague games can answer.
    assert _league(stats=("plus_minus",), player="Two Leagues") == "euroleague"
    assert _league(stats=("points", "plus_minus"), player="Two Leagues") == "all"


def test_one_league_questions_keep_the_euroleague():
    assert _league(player="Two Leagues", clutch=True) == "euroleague"
    assert _league(stats=("points_q1",), player="Two Leagues") == "euroleague"


def test_a_players_answer_always_starts_with_his_minutes():
    def stats(**fields):
        return list(answer_spec(QuerySpec(**fields)).summary)
    assert stats(player="Two Leagues", stats=["points"]) == ["points"]  # no minutes in this data: still an answer
    for code, league in (("E3", "E"), ("G3", "GBL")):
        game = _game(code, league, "Alpha", "Beta", ["Two Leagues"], points=12)
        game["stats"].append({**game["stats"][0], "stat_name": "minutes", "stat_value": 25})
        save_game_bundle(game)
    assert stats(player="Two Leagues", stats=["points"]) == ["minutes", "points"]
    assert stats(player="Two Leagues", stats=["points", "minutes"]) == ["minutes", "points"]  # never twice
    assert stats(team="Alpha", stats=["points"]) == ["points"]  # a team always plays them all
    sides = answer_spec(QuerySpec(player="Two Leagues", stats=["points"], competition="all",
                                  compare=[{"label": "home", "venue": "home"}, {"label": "away", "venue": "away"}]))
    assert [list(s.result.summary) for s in sides.comparison] == [["minutes", "points"]] * 2


def test_all_leagues_adds_up_both_and_splits_them():
    r = query_stats(["points", "plus_minus"], player="Two Leagues", competition="all")
    assert [g.competition for g in r.games] == ["greek_league", "euroleague"]
    assert r.summary["points"].per_game == 15  # (10 + 20) / 2
    # plus_minus only from the Euroleague game, not a 0 for the Greek one.
    assert (r.summary["plus_minus"].games, r.summary["plus_minus"].per_game) == (1, 5)
    assert any("plus_minus" in note and "Greek league" in note for note in r.notes)
    split = {s.competition: s for s in r.by_league}
    assert split["euroleague"].games == 1 and split["euroleague"].summary["points"].per_game == 20
    assert split["greek_league"].summary["points"].per_game == 10
    assert split["greek_league"].summary["plus_minus"].games == 0
    text = r.describe()
    assert "Euroleague only, 1 game: points 20.0 per game (20 total); plus_minus 5.0 per game" in text
    assert "Greek league only, 1 game: points 10.0 per game (10 total); plus_minus no games" in text


def test_the_api_answer_has_the_split():
    response = answer_spec(with_own_league(QuerySpec(stats=["points"], player="Two Leagues")))
    assert [g.competition for g in response.games] == ["greek_league", "euroleague"]
    assert [(s.competition, s.games) for s in response.by_league] == [("euroleague", 1), ("greek_league", 1)]
    assert response.subject_id is not None  # for the link to his page


def test_one_league_has_no_split():
    r = query_stats(["points"], player="Greek Guy", competition="all")
    assert len(r.games) == 2 and r.by_league == []


def test_a_named_league_is_kept():
    assert _league(player="Greek Guy", competition="euroleague") == "euroleague"


def test_no_games_in_the_asked_season_looks_at_all_seasons():
    assert _league(player="Greek Guy", season="2024-25") == "greek_league"


def test_unknown_names_are_left_to_the_query():
    assert _league(player="Nobody Here") == "euroleague"


def test_a_matchup_with_no_league_uses_the_league_both_teams_play_in():
    def league(**fields):
        return matchup_in_own_league(MatchupSpec(**fields)).competition

    assert league(team_a="Gamma", team_b="Delta", season="2026-27") == "greek_league"
    assert league(team_a="Gamma", team_b="Delta", season="2024-25") == "greek_league"  # no games then: any season
    assert league(team_a="Alpha", team_b="Beta") == "euroleague"
    assert league(team_a="Gamma", team_b="Alpha") == "euroleague"  # no shared league: matchup explains
    assert league(team_a="Gamma", team_b="Delta", competition="euroleague") == "euroleague"  # named: kept
    assert league(team_a="Gamma", team_b="Nobody") == "euroleague"
