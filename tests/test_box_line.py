"""'His stats' and 'full stats': the whole box score line, and no league guessed by the LLM."""
import pytest

import database.db as db
from agent.graph import without_guessed_league
from analysis.stat_query import BOX_LINE, is_box_line
from api.models import QuerySpec
from api.service import answer_spec, names_league
from tests.test_stat_query import build_test_league


@pytest.fixture(scope="module")
def league(tmp_path_factory):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path_factory.mktemp("box_line") / "league.db")
    build_test_league()
    yield
    db.DATABASE_FILE = original


def test_box_score_becomes_the_whole_line():
    assert QuerySpec(player="Nunn", stats=["box_score"]).stats == list(BOX_LINE)
    team = QuerySpec(team="PAOK", stats=["box_score", "points", "win_pct"]).stats
    assert "minutes" not in team and team.count("points") == 1 and team[-1] == "win_pct"
    assert is_box_line(team) and not is_box_line(["points", "total_rebounds", "assists"])


def test_clutch_and_floor_time_keep_the_part_the_play_by_play_has():
    clutch = QuerySpec(player="Nunn", stats=["box_score"], clutch=True).stats
    assert "points" in clutch and "minutes" not in clutch and "pir" not in clutch
    floor = QuerySpec(player="Nunn", stats=["box_score"], on_floor_with=["Sloukas"]).stats
    assert "minutes" in floor and "pir" not in floor


def test_sides_of_a_comparison_get_the_line_too():
    spec = QuerySpec(player="Nunn", stats=["box_score"], compare=[{"venue": "home"}, {"venue": "away"}])
    assert [side.stats for _, side in spec.side_specs()] == [list(BOX_LINE)] * 2


def test_what_a_league_does_not_record_is_left_out(league):
    response = answer_spec(QuerySpec(player="Sam Shooter", stats=["box_score"], season="2024-25"))
    # That league has no points or minutes stored: the rest of the line is still answered.
    assert response.games and {"assists", "fg3_made"} <= set(response.summary) < {*BOX_LINE}


@pytest.mark.parametrize("question, named", [
    ("NUNN FULL STATS THIS SEASON against teams with pace under 74", False),
    ("paok and aris free throws", False),
    ("nunn stats in the Greek league", True), ("Nunn EuroLeague stats", True), ("bartley GBL points", True),
    ("paok free throws in all leagues", True),
])
def test_naming_a_league(question, named):
    assert names_league(question) is named


def test_a_guessed_european_league_is_dropped():
    args = {"player": "Nunn", "stats": ["box_score"], "competition": "euroleague"}
    assert without_guessed_league("query_stats", args) == {"player": "Nunn", "stats": ["box_score"]}
    assert without_guessed_league("query_stats", {**args, "competition": "nba"})["competition"] == "nba"
    assert without_guessed_league("team_rankings", args) is args
