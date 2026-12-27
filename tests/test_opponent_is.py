"""Opponents picked by their own numbers: "against teams with pace lower than 74"."""
import pytest
from pydantic import ValidationError

import database.db as db
from analysis import opponent_is
from analysis.stat_query import QueryError, query_stats
from api.models import QuerySpec
from tests.test_stat_query import build_test_league


# Team rebounds in the test league, 2024-25: Alpha 31.5 per game, Beta 25.5, Gamma 29.0.
def rebounds(op, value, side="team"):
    return [{"stat": "total_rebounds", "side": side, "op": op, "value": value}]


@pytest.fixture(scope="module", autouse=True)
def league(tmp_path_factory):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path_factory.mktemp("opponent_is") / "league.db")
    build_test_league()
    yield
    db.DATABASE_FILE = original


def opponents(conditions, **more):
    result = query_stats(["total_rebounds"], team="Alpha", **{"season": "2024-25", **more}, opponent_is=conditions)
    return {g.opponent for g in result.games}


def test_only_games_against_opponents_that_meet_the_condition():
    assert opponents(rebounds("<", 27)) == {"Beta"}
    assert opponents(rebounds(">", 27)) == {"Gamma"}
    assert opponents(rebounds(">", 20)) == {"Beta", "Gamma"}
    assert opponents(rebounds(">", 27) + rebounds("<", 20)) == set()  # every condition must hold


def test_lower_than_is_strict_on_the_number_shown():
    assert opponents(rebounds("<", 25.5)) == set()
    assert opponents(rebounds("<=", 25.5)) == {"Beta"}
    assert opponents(rebounds(">=", 29)) == {"Gamma"}


def test_last_n_counts_only_those_games_and_the_other_side_is_what_they_allow():
    plain = query_stats(["total_rebounds"], team="Alpha", season="2024-25", opponent="Beta")
    last = query_stats(["total_rebounds"], team="Alpha", season="2024-25", last_n=1, opponent_is=rebounds("<", 27))
    assert [g.game_id for g in last.games] == [plain.games[-1].game_id]
    allowed = opponent_is.matching_teams(rebounds(">", 0, "opponent"), "euroleague", "2024-25")
    own = opponent_is.matching_teams(rebounds(">", 0), "euroleague", "2024-25")
    assert set(allowed) == set(own) and allowed != own


def test_the_notes_name_them_and_give_the_number_against_everyone():
    result = query_stats(["total_rebounds"], team="Alpha", season="2024-25", opponent_is=rebounds("<", 27))
    everyone = query_stats(["total_rebounds"], team="Alpha", season="2024-25")
    assert result.filters["opponent_is"] == "total_rebounds under 27"
    assert result.notes[0] == "Opponents with total_rebounds under 27, season to date: Beta 25.5."
    assert result.notes[-1].startswith(f"For comparison, all {len(everyone.games)} games without this filter:")
    none = query_stats(["total_rebounds"], team="Alpha", season="2024-25", opponent_is=rebounds(">", 99))
    assert none.games == [] and none.notes[0] == "No games against opponents with total_rebounds over 99."


def test_each_season_is_judged_on_its_own_numbers():
    result = query_stats(["total_rebounds"], team="Alpha", opponent_is=rebounds(">", 0))
    both = [query_stats(["total_rebounds"], team="Alpha", season=s, opponent_is=rebounds("<", 29.5))
            for s in ("2024-25", "2025-26")]
    together = query_stats(["total_rebounds"], team="Alpha", opponent_is=rebounds("<", 29.5))
    assert [g.game_id for r in both for g in r.games] == [g.game_id for g in together.games]
    assert "2025-26" in result.notes[0] and "2024-25" in result.notes[0]


def test_bad_conditions_are_refused():
    with pytest.raises(QueryError):
        query_stats(["points"], team="Alpha", opponent_is=[{"stat": "magic", "op": "<", "value": 1}])
    for bad in ([{"stat": "pace", "op": "<"}], [{"stat": "pace", "op": "=", "value": 74}], [],
                [{"stat": "win_pct", "side": "opponent", "op": ">", "value": 50}]):
        with pytest.raises(ValidationError):
            QuerySpec(team="Alpha", stats=["points"], opponent_is=bad)
    spec = QuerySpec(team="Alpha", stats=["points"], opponent_is=[{"stat": "pace", "side": None, "op": "<", "value": 74}])
    assert spec.opponent_is[0].side == "team"  # the LLM sends null for "not said"
