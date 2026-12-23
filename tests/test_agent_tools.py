"""The agent's tools on the small hand-made league from test_stat_query.

No LLM is involved: run_tool gets the arguments an LLM would send.
"""
import pytest

import database.db as db
from agent.tools import TOOLS, run_tool, run_tool_output
from tests.test_stat_query import build_test_league


@pytest.fixture(scope="module", autouse=True)
def league(tmp_path_factory):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path_factory.mktemp("agent") / "league.db")
    build_test_league()
    yield
    db.DATABASE_FILE = original


def test_query_stats_gives_the_same_answer_as_the_query_layer():
    # Shooter: 1/1, 6/14, 2/5 threes -> 9/20.
    text = run_tool("query_stats", {"player": "Sam Shooter", "stats": ["fg3_pct"]})
    assert "9/20 = 45.0%" in text


def test_compare_runs_every_side():
    text = run_tool("query_stats", {
        "team": "Alpha", "stats": ["win_pct"],
        "compare": [{"label": "home", "venue": "home"}, {"label": "away", "venue": "away"}]})
    assert "home" in text and "away" in text


def test_a_compare_side_named_after_another_team_is_refused():
    # Every side is Alpha: a side labelled "Beta away" would be Alpha away under Beta's name.
    text = run_tool("query_stats", {
        "team": "Alpha", "stats": ["win_pct"],
        "compare": [{"label": "Alpha home", "venue": "home"}, {"label": "Beta away", "venue": "away"}]})
    assert text.startswith("Error: every compare side is Alpha") and "(Beta)" in text
    assert "call query_stats once per team" in text
    # Playing against another team is fine.
    text = run_tool("query_stats", {
        "team": "Alpha", "stats": ["win_pct"],
        "compare": [{"label": "vs Beta", "opponent": "Beta"}, {"label": "vs Gamma", "opponent": "Gamma"}]})
    assert not text.startswith("Error")


def test_stat_tools_return_data_for_the_cards():
    out = run_tool_output("query_stats", {"team": "Alpha", "stats": ["win_pct"]})
    assert out.data["kind"] == "query" and out.data["result"]["subject"] == "Alpha"
    team_id = out.data["result"]["subject_id"]
    assert out.data["teams"][str(team_id)]["name"] == "Alpha"
    out = run_tool_output("matchup", {"team_a": "Alpha", "team_b": "Beta", "season": "2024-25"})
    assert out.data["kind"] == "matchup" and out.data["result"]["team_a"]["best_ranks"]
    assert run_tool_output("team_roster", {"team": "Alpha", "season": "2024-25"}).data is None


def test_team_roster_lists_who_played():
    text = run_tool("team_roster", {"team": "Alpha", "season": "2024-25"})
    assert text.startswith("Alpha, euroleague 2024-25: 4 games played.")
    assert "Sam Shooter: 3 games" in text and "Sid Kick: 3 games" in text
    assert "Olly Kick" not in text  # plays for Gamma


def test_resolve_name_reports_ambiguity():
    assert "ambiguous" in run_tool("resolve_name", {"kind": "player", "name": "Kick"})
    assert run_tool("resolve_name", {"kind": "team", "name": "Alpha"}) == "'Alpha' is Alpha."


@pytest.mark.parametrize("name, args, expected", [
    ("query_stats", {"player": "Nobody", "stats": ["assists"]}, "Error: No player named"),
    ("query_stats", {"player": "Kick", "stats": ["assists"]}, "Candidates: "),
    ("query_stats", {"player": "Sam Shooter", "stats": ["dunks"]}, "Error: invalid arguments for query_stats: stats.0"),
    ("team_roster", {"team": "Alpha", "season": "last year"}, "Error: invalid arguments for team_roster: season"),
    ("team_roster", {"team": "Nowhere", "season": "2024-25"}, "Error: Team 'Nowhere' is not found"),
    ("drop_tables", {}, "Error: there is no tool named 'drop_tables'"),
])
def test_problems_come_back_as_text_not_exceptions(name, args, expected):
    assert expected in run_tool(name, args)


def test_every_tool_has_an_argument_model_and_a_description():
    for tool in TOOLS.values():
        assert tool.description and tool.args.model_json_schema()["type"] == "object"


def _rebounds(team, **filters):
    """{game_id: total rebounds} of a team's own games."""
    result = run_tool_output("query_stats", {"team": team, "stats": ["total_rebounds"], **filters}).data["result"]
    return {g["game_id"]: g["values"]["total_rebounds"] for g in result["games"]}


def test_opponent_stats_are_the_other_teams_numbers_in_the_same_games():
    out = run_tool_output("query_stats", {"team": "Alpha", "opponent": "Beta", "stats": ["total_rebounds"],
                                          "opponent_stats": ["total_rebounds"]})
    result = out.data["result"]
    own, beta = _rebounds("Alpha", opponent="Beta"), _rebounds("Beta", opponent="Alpha")
    assert own != beta and result["games"]
    for game in result["games"]:
        assert game["values"] == {"total_rebounds": own[game["game_id"]], "opp_total_rebounds": beta[game["game_id"]]}
    assert result["summary"]["opp_total_rebounds"]["total"] == sum(beta.values())
    assert "opponents total_rebounds:" in out.text


def test_show_games_lists_every_game_newest_first():
    args = {"team": "Alpha", "stats": ["total_rebounds"], "opponent_stats": ["total_rebounds"], "last_n": 3}
    plain = run_tool_output("query_stats", args)
    assert "Game by game" not in plain.text and "show_games" not in plain.data
    out = run_tool_output("query_stats", {**args, "show_games": True})
    rows = out.text.split("Game by game, newest first:\n")[1].splitlines()
    assert len(rows) == 3 and out.data["show_games"] is True
    assert [r.split()[0] for r in rows] == sorted((r.split()[0] for r in rows), reverse=True)
    assert all("total_rebounds " in r and "opp_total_rebounds " in r for r in rows)


def test_opponent_stats_and_games_work_for_each_compare_side():
    text = run_tool("query_stats", {"team": "Alpha", "stats": ["total_rebounds"], "show_games": True,
                                    "opponent_stats": ["total_rebounds"],
                                    "compare": [{"label": "home", "venue": "home"}, {"label": "away", "venue": "away"}]})
    assert "home. Game by game" in text and "away. Game by game" in text and "opp_total_rebounds: home" in text


@pytest.mark.parametrize("extra, problem", [
    ({"player": "Sam Shooter"}, "opponent_stats need a team"),
    ({"team": "Alpha", "clutch": True, "stats": ["points"]}, "can't be asked with clutch"),
    ({"team": "Alpha", "opponent_stats": ["win_pct"]}, "box-score stats"),
])
def test_opponent_stats_that_make_no_sense_are_refused(extra, problem):
    text = run_tool("query_stats", {"stats": ["total_rebounds"], "opponent_stats": ["total_rebounds"], **extra})
    assert text.startswith("Error") and problem in text


def test_a_teams_turnovers_are_marked_as_its_own():
    from api.models import AgentQuerySpec
    from agent import tools

    # The small league has no turnovers stored, so only the answer around them is faked.
    text = run_tool("query_stats", {"team": "Alpha", "stats": ["total_rebounds"]})
    assert "OWN" not in text
    result = tools.answer_spec_for_question(AgentQuerySpec(team="Alpha", stats=["total_rebounds"]), True)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(tools, "answer_spec_for_question", lambda spec, named: result)
        text = run_tool("query_stats", {"team": "Alpha", "stats": ["turnovers"]})
    assert "Alpha's OWN" in text and "forced_turnovers" in text
