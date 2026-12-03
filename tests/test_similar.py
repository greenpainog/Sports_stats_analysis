"""Opponents like a given team: picking them, and the similar_to filter."""
import pytest
from pydantic import ValidationError

import database.db as db
from analysis.similar import nearest, similar_teams
from analysis.stat_query import QueryError, query_stats
from api.models import QuerySpec, SimilarTo
from tests.test_stat_query import build_test_league

# Team rebounds in the test league, 2024-25 (home 30 + game number, away 20 + game number):
# Alpha 31.5 per game, Beta 25.5, Gamma 29.0.
REBOUNDS = [{"stat": "total_rebounds"}]


@pytest.fixture(scope="module")
def league(tmp_path_factory):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path_factory.mktemp("similar") / "league.db")
    build_test_league()
    yield
    db.DATABASE_FILE = original


VALUES = {  # team -> stats; team 0 is the reference
    0: {"pace": 76.0, "threes": 27.0},
    1: {"pace": 77.0, "threes": 27.0},   # 1 pace away
    2: {"pace": 76.0, "threes": 30.0},   # 3 threes away: the same gap in spreads, roughly
    3: {"pace": 72.0, "threes": 24.0},
    4: {"pace": 80.0, "threes": 33.0},
}


def test_nearest_first_and_never_the_reference_or_excluded():
    picked = nearest(VALUES, 0, count=3, exclude={1})
    ids = [team for team, _ in picked]
    assert 0 not in ids and 1 not in ids
    assert ids == [2, 3, 4]
    assert [d for _, d in picked] == sorted(d for _, d in picked)


def test_each_stat_is_measured_in_its_own_spread():
    # Multiplying one stat by 100 must not let it decide alone.
    scaled = {t: {"pace": v["pace"], "threes": v["threes"] * 100} for t, v in VALUES.items()}
    assert [t for t, _ in nearest(scaled, 0, 4)] == [t for t, _ in nearest(VALUES, 0, 4)]


def test_a_stat_where_all_teams_are_equal_is_skipped_and_missing_values_drop_a_team():
    values = {t: {**v, "same": 5.0} for t, v in VALUES.items()}
    values[4]["threes"] = None
    assert [t for t, _ in nearest(values, 0, 4)] == [t for t, _ in nearest(VALUES, 0, 3)]


def test_similar_teams_from_the_rankings(league):
    s = similar_teams("Beta", [("total_rebounds", "team")], season="2024-25", count=2)
    assert s.reference.team == "Beta" and s.reference.values == {"total_rebounds": 25.5}
    assert [(t.team, t.values["total_rebounds"]) for t in s.teams] == [("Gamma", 29.0), ("Alpha", 31.5)]
    assert s.describe() == "Beta (total_rebounds 25.5): Gamma (29), Alpha (31.5)"


def test_bad_requests_are_refused(league):
    with pytest.raises(QueryError):
        similar_teams("Beta", [("not_a_stat", "team")], season="2024-25")
    with pytest.raises(QueryError):
        similar_teams("Beta", [("total_rebounds", "team")], season="2024-25", count=1)
    with pytest.raises(QueryError):  # Beta played no 2025-26 games
        similar_teams("Beta", [("total_rebounds", "team")], season="2025-26")


def test_a_team_is_never_its_own_similar_opponent(league):
    result = query_stats(["total_rebounds"], team="Alpha", season="2024-25",
                         similar_to={"team": "Beta", "stats": REBOUNDS, "count": 2})
    assert "Gamma (29)" in result.notes[0] and "Alpha (" not in result.notes[0]
    assert {g.opponent for g in result.games} == {"Beta", "Gamma"}


def test_a_players_own_team_is_left_out_and_small_samples_are_flagged(league):
    result = query_stats(["assists"], player="Sam Shooter", season="2024-25",
                         similar_to={"team": "Alpha", "stats": REBOUNDS, "count": 2})
    assert any("own team" in note for note in result.notes)
    assert any(note.startswith("SMALL SAMPLE: only 3 games") for note in result.notes)
    assert result.notes[0].startswith("Teams like Alpha (total_rebounds 31.5): Gamma (29), Beta (25.5).")


def test_no_games_against_the_reference_is_said(league):
    result = query_stats(["assists"], player="Sid Kick", season="2024-25", opponent="Gamma",
                         similar_to={"team": "Beta", "stats": REBOUNDS, "count": 2})
    assert any("no games against Beta" in note for note in result.notes)


def test_without_a_season_the_latest_one_decides(league):
    with pytest.raises(QueryError, match="2025-26"):  # the latest season, where Beta has no games
        query_stats(["assists"], player="Sam Shooter", similar_to={"team": "Beta", "stats": REBOUNDS})


def test_the_model_checks_the_filter():
    with pytest.raises(ValidationError):
        SimilarTo(team="Beta", stats=[{"stat": "pace"}, {"stat": "pace"}])
    with pytest.raises(ValidationError):
        SimilarTo(team="Beta", stats=[{"stat": "win_pct", "side": "opponent"}])
    with pytest.raises(ValidationError):
        SimilarTo(team="Beta", stats=[{"stat": "pace"}], count=11)
    SimilarTo(team="Beta", stats=[{"stat": "pace"}, {"stat": "pace", "side": "opponent"}])


def test_the_result_carries_the_all_games_number_to_compare_with(league):
    # Sid Kick 2024-25 against Gamma: g3 1 assist, g7 2. The baseline keeps the other filters
    # (opponent Gamma) and drops only similar_to.
    result = query_stats(["assists"], player="Sid Kick", season="2024-25", opponent="Gamma",
                         similar_to={"team": "Gamma", "stats": REBOUNDS, "count": 2})
    assert result.summary["assists"].total == 3
    assert result.notes[-1] == ("For comparison, all 2 games without this filter: "
                                "assists: 1.5 per game (3 total)")


def test_similar_to_works_through_the_api_spec(league):
    from api.service import answer_spec

    spec = QuerySpec(player="Sam Shooter", stats=["assists"], season="2024-25",
                     similar_to={"team": "Beta", "stats": REBOUNDS, "count": 2})
    response = answer_spec(spec)
    assert "Teams like Beta" in response.answer and "For comparison, all 3 games" in response.answer
