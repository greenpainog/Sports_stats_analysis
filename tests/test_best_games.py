"""Single games ("most points in a game"), NBA stars by one name, and the best defence first."""
import pytest
from fastapi.testclient import TestClient

import database.db as db
from agent.tools import run_tool
from api.main import app, get_llm
from api.models import QuerySpec, RankingSpec
from api.service import (answer_spec, asks_best_game, best_game_text, highs_text, is_nba_name, with_best_first,
                         with_own_league)
from database.aliases import resolve_player
from tests.test_nba_league import league  # noqa: F401  (the fixture)
from tests.test_question_parser import FakeLLM, llm_output, ranking


@pytest.mark.parametrize("question, single", [
    ("most points in a game", True), ("Wembanyama highest scoring game", True), ("Nunn's career high", True),
    ("in which game did he score 30", True), ("fewest turnovers in a game", True), ("best single-game rebounds", True),
    ("average points in a game", False), ("points per game", False), ("top 5 scorers", False), ("most rebounds", False),
    ("points in his last 5 games", False), ("best 5-man lineup", False),
])
def test_which_questions_mean_one_game(question, single):
    assert asks_best_game(question) is single


def test_the_best_game_comes_from_every_game(league):  # noqa: F811
    spec = with_own_league(QuerySpec(player="Star 2", stats=["points"]))  # 31, 33 and (the Cup final, left out) 37
    result = answer_spec(spec)
    text = best_game_text("Star 2 most points in a game", spec, result)
    assert text.startswith("Star 2's highest in one game is 33 points: 3 Nov 2026 vs Miami Heat, W 100-90 (out of 2 games")
    assert "lowest in one game is 31 points" in best_game_text("his lowest scoring game", spec, result)
    assert best_game_text("Star 2 points", spec, result) is None
    assert highs_text(result) == "Highest in one game: points 33 (3 Nov 2026 vs Miami Heat, W 100-90)."
    # Percentages have no best game; the agent reads the highs too, and has the league's best games.
    shooting = QuerySpec(player="Sam Shooter", stats=["fg3_pct"], competition="euroleague")
    assert best_game_text("best game", shooting, answer_spec(shooting)) is None
    assert "Highest in one game: points 33" in run_tool("query_stats", {"player": "Star 2", "stats": ["points"]})
    best = run_tool("best_games", {"stat": "pir", "competition": "nba", "season": "2026-27", "limit": 2}).split("\n")
    assert best[0].startswith("Best single games by efficiency, NBA 2026-27") and "Star 2 (Boston Celtics) 42" in best[1]
    assert len(best) == 3


def test_ask_answers_with_the_game(league):  # noqa: F811
    outputs = {"Star 2 most points in a game": llm_output(player="Star 2", stats=["points"]),
               "who scored the most points in a game": llm_output(ranking=ranking(kind="player_rankings", stats=["points"]))}
    client = TestClient(app)
    try:
        app.dependency_overrides[get_llm] = lambda: FakeLLM(outputs["Star 2 most points in a game"])
        one = client.post("/ask", json={"question": "Star 2 most points in a game"}).json()
        assert "is 33 points" in one["headline"] and one["message"].startswith(one["headline"])
        app.dependency_overrides[get_llm] = lambda: FakeLLM(outputs["who scored the most points in a game"])
        everyone = client.post("/ask", json={"question": "who scored the most points in a game"}).json()
        assert everyone["status"] == "unanswerable"  # the page then asks the agent, which has best_games
    finally:
        app.dependency_overrides.clear()


def test_one_name_means_the_star(league):  # noqa: F811
    def name(star, new):
        with db.get_connection("nba") as conn:
            player_id, = conn.execute("SELECT id FROM players WHERE name = ?", (star,)).fetchone()
            conn.execute("UPDATE players SET name = ? WHERE id = ?", (new, player_id))
            conn.execute("DELETE FROM player_aliases WHERE player_id = ?", (player_id,))
        return player_id
    doncic, garza = name("Star 2", "Luka Doncic"), name("Star 14", "Luka Garza")
    assert resolve_player("Luka", competition="nba").status == "ambiguous"  # both score 30 here
    with db.get_connection("nba") as conn:
        conn.execute("UPDATE game_stats SET stat_value = 6 WHERE player_id = ? AND stat_name = 'points'", (garza,))
    assert resolve_player("Luka", competition="nba").id == doncic
    with db.get_connection() as conn:  # a Luka in Europe doesn't stand in his way; one surnamed so does, while he plays
        conn.execute("UPDATE players SET name = 'Luka Samanic' WHERE name = 'Sid Kick'")
    assert is_nba_name("player", "Luka", ["2026-27"]) and is_nba_name("player", "Luka")
    assert not is_nba_name("player", "Shooter", ["2024-25"])


def test_an_nba_opponent_names_the_league(league):  # noqa: F811
    assert with_own_league(QuerySpec(player="Shooter", stats=["points"], opponent="Lakers")).competition == "nba"
    assert with_own_league(QuerySpec(player="Shooter", stats=["points"], opponent="Beta")).competition != "nba"


def test_the_best_defence_first():
    spec = RankingSpec(stats=["def_rating"])
    assert with_best_first("team_rankings", spec, "teams by defensive rating").order == "lowest"
    assert with_best_first("team_rankings", spec, "worst defensive rating").order == "highest"
    assert with_best_first("team_rankings", RankingSpec(stats=["def_rating"], order="highest")).order == "highest"
    assert with_best_first("team_rankings", RankingSpec(stats=["off_rating"])).order == "highest"
