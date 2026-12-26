"""The NBA on the league pages: its own database file, conference tables and their tiebreakers."""
import pytest
from fastapi.testclient import TestClient

import database.db as db
from agent.graph import system_prompt
from agent.tools import run_tool, run_tool_output
from analysis.boxscore import game_advanced
from analysis.images import pictures
from analysis.nba import Conferences
from analysis.player_rankings import player_rankings
from analysis.players import player_page
from analysis.schedule import games_between, season_games, season_names
from analysis.stat_query import QueryError, query_stats
from analysis.standings import TeamRow, standings
from analysis.teams import team_page
from api.main import app
from api.models import LineupSpec, QuerySpec, RankingSpec
from api.service import answer_ranking_for_question, is_nba_name, ranking_in_own_league, with_own_league
from database.aliases import save_aliases
from database.repositories import save_game_bundle
from database.schema import create_tables
from ingestion import nba
from llm.question_parser import RankingRequest, build_instructions
from tests.test_stat_query import build_test_league

BOS, NYK, MIA, LAL, DEN = "2", "18", "14", "13", "7"
NAMES = {BOS: "Boston Celtics", NYK: "New York Knicks", MIA: "Miami Heat", LAL: "Los Angeles Lakers",
         DEN: "Denver Nuggets"}
STATS = {"points": 30, "efficiency": 35, "total_rebounds": 8, "assists": 5, "minutes": 40}


def _game(number, home, away, score, phase="regular_season", day=None):
    return {
        "source": nba.SOURCE, "source_game_id": str(number), "competition": nba.COMPETITION, "season": "2026-27",
        "start_time": f"2026-11-{day or number:02d}T00:30:00Z", "status": "finished", "phase": phase,
        "home_team": {"name": NAMES[home], "source_team_id": home, "aliases": [NAMES[home].split()[-1], NAMES[home].split()[0]]},
        "away_team": {"name": NAMES[away], "source_team_id": away, "aliases": [NAMES[away].split()[-1], NAMES[away].split()[0]]},
        "home_score": score[0], "away_score": score[1],
        "stats": [{"entity_type": "player", "team": "home", "player": {"name": f"Star {home}", "source_player_id": home},
                   "stat_name": name, "stat_value": value + number} for name, value in STATS.items()] + [
                      {"entity_type": "team", "team": side, "stat_name": "points", "stat_value": points}
                      for side, points in zip(("home", "away"), score)],
    }


@pytest.fixture
def league(tmp_path, monkeypatch):
    """A main database with a small Euroleague, and an NBA file beside it."""
    main, own = str(tmp_path / "main.db"), str(tmp_path / "nba.db")
    monkeypatch.setattr(db, "DATABASE_FILE", own)
    nba.use_database(own)
    for bundle in (
            _game(1, BOS, NYK, (100, 90)), _game(2, NYK, BOS, (100, 99)), _game(3, BOS, MIA, (100, 90)),
            _game(4, NYK, LAL, (100, 80)), _game(5, MIA, LAL, (100, 98)), _game(6, DEN, LAL, (90, 100)),
            _game(7, BOS, DEN, (120, 100), phase="cup_final")):
        save_game_bundle(bundle)
    monkeypatch.setattr(db, "NBA_DATABASE_FILE", own)
    monkeypatch.setattr(db, "DATABASE_FILE", main)
    create_tables()
    build_test_league()


def test_a_table_per_conference_without_the_cup_final(league):
    table = standings("nba")
    assert [(g.name, [t.team for t in g.teams]) for g in table.groups] == [
        ("East", ["Boston Celtics", "New York Knicks", "Miami Heat"]), ("West", ["Los Angeles Lakers", "Denver Nuggets"])]
    assert table.games == 6  # not the cup final
    # Boston and New York are 2-1 and split their games: Boston's record against the East is better.
    boston, new_york, miami = table.groups[0].teams
    assert (boston.wins, boston.losses, boston.conference_wins, boston.conference_losses) == (2, 1, 2, 1)
    assert (new_york.wins, new_york.losses, new_york.conference_wins, new_york.conference_losses) == (2, 1, 1, 1)
    assert (boston.games_behind, miami.games_behind) == (0, 0.5)


def test_overtime_points_count_and_a_neutral_floor_is_not_home(league):
    with db.get_connection("nba") as conn:  # Boston 100-90 New York: after overtime, on a neutral floor
        conn.execute("UPDATE games SET is_neutral_venue = 1 WHERE source_game_id = '1'")
        conn.executemany(
            """INSERT INTO game_stats (game_id, entity_type, team_id, stat_name, stat_value, period)
               SELECT id, 'team', home_team_id, 'points', ?, ? FROM games WHERE source_game_id = '1'""",
            [(88, "q1"), (12, "ot")])
    boston = standings("nba").groups[0].teams[0]
    assert (boston.wins, boston.home_wins, boston.points_for) == (2, 1, 299)


def test_the_endpoints_read_the_nba_file(league):
    client = TestClient(app)
    assert client.get("/session").json()["nba"] is True
    assert client.get("/seasons", params={"competition": "nba"}).json()["seasons"] == ["2026-27"]
    games = client.get("/games", params={"competition": "nba", "season": "latest"}).json()["games"]
    assert len(games) == 7 and all(g["game_id"] >= db.NBA_FIRST_ID for g in games)
    groups = client.get("/standings", params={"competition": "nba"}).json()["groups"]
    assert groups[0]["teams"][0]["games_behind"] == 0
    leaders = client.get("/performances", params={"competition": "nba", "scope": "season"}).json()["leaders"]
    assert list(leaders) == ["points", "efficiency", "total_rebounds", "assists"]
    assert leaders["efficiency"][0]["stats"]["efficiency"] == 42


def test_a_preview_reads_the_nba_file(league):
    client = TestClient(app)
    page = client.get("/previews/nba/3").json()  # Miami at Boston, the third game
    assert (page["home"]["team"]["name"], page["away"]["team"]["name"]) == ("Boston Celtics", "Miami Heat")
    assert "cup_final" in [g["phase"] for g in page["home"]["season_games"]]
    leader = {l["stat"]: l for l in page["home"]["leaders"]}
    assert leader["efficiency"]["value"] == 37 and "pir" not in leader  # 36 and 38: not the cup final's 42
    assert client.get("/previews/nba/3/projection").status_code == 400  # too few games to project from
    assert client.get("/previews/nba/999").status_code == 404


def test_who_steps_up_in_the_nba(league):
    with db.get_connection("nba") as conn:
        team, player = [conn.execute(f"SELECT id FROM {t} WHERE name = ?", (n,)).fetchone()[0]
                        for t, n in (("teams", "Boston Celtics"), ("players", "Star 2"))]
    found = TestClient(app).get(f"/teams/{team}/without/{player}").json()
    assert found["leagues"] == ["nba"] and found["missed"]["games"] == 1
    assert found["on_floor"]["games"] == 0


def test_previews_without_the_nba_file_are_not_found(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "NBA_DATABASE_FILE", str(tmp_path / "none.db"))
    monkeypatch.setattr(db, "DATABASE_FILE", str(tmp_path / "main.db"))
    create_tables()
    client = TestClient(app)
    for end in ("", "/projection", "/players"):
        assert client.get(f"/previews/nba/1{end}").status_code == 404
    assert not (tmp_path / "none.db").exists()


def test_the_calendar_has_every_league(league):
    everything = games_between("2026-11-01T00:00:00Z", "2026-11-09T00:00:00Z")
    assert {g.competition for g in everything} == {"nba"}
    assert games_between("2026-11-01T00:00:00Z", "2026-11-09T00:00:00Z", "euroleague") == []
    assert {g.competition for g in season_games("euroleague")[1]} == {"euroleague"}


def test_pictures_come_from_each_file(league):
    for file, first in ((None, 1), ("nba", db.NBA_FIRST_ID)):
        with db.get_connection(file) as conn:
            conn.execute("UPDATE teams SET logo_url = ? WHERE id = ?", (f"https://img/{first}", first))
    found = pictures(team_ids=[1, db.NBA_FIRST_ID, None])
    assert (found.team(1), found.team(db.NBA_FIRST_ID)) == ("https://img/1", f"https://img/{db.NBA_FIRST_ID}")


def test_without_the_file_there_is_no_nba():
    with pytest.raises(QueryError, match="isn't loaded"):
        season_names("nba")
    client = TestClient(app)
    assert client.get("/session").json()["nba"] is False
    assert client.get("/standings", params={"competition": "nba"}).status_code == 400


# --- Team, player and box score pages ----------------------------------------------------------------
def _ids(table):
    with db.get_connection("nba") as conn:
        return {name: i for i, name in conn.execute(f"SELECT id, name FROM {table}")}


def test_a_team_page_counts_the_regular_season(league):
    boston = _ids("teams")["Boston Celtics"]
    page = TestClient(app).get(f"/teams/{boston}").json()
    assert (page["competition"], page["season"], page["standings"]["name"]) == ("nba", "2026-27", "East")
    assert page["record"] == {"wins": 2, "losses": 1, "home_wins": 2, "home_losses": 0, "away_wins": 0, "away_losses": 1}
    # The Cup final is in the games, but leaves the record and the averages alone.
    assert [(g["phase"], g["wins"], g["losses"]) for g in page["games"]] == [
        ("regular_season", 1, 0), ("regular_season", 1, 1), ("regular_season", 2, 1), ("cup_final", 2, 1)]
    assert [(s["value"], s["rank"], s["opponent"]) for s in page["stats"] if s["stat"] == "points"] == [(99.7, 1, 93.3)]
    star = page["players"][0]["averages"]
    assert star["games"] == 2 and star["per_game"]["efficiency"] == 37  # his games 1 and 3: 36 and 38
    assert page["history"][0]["wins"] == 2 and page["history"][0]["playoff_rounds"] is None


def test_a_players_playoffs_have_their_own_row(league, monkeypatch):
    monkeypatch.setattr(db, "DATABASE_FILE", db.NBA_DATABASE_FILE)
    for number in range(20, 24):
        save_game_bundle(_game(number, BOS, MIA, (100, 90), phase="playoffs"))
    page = player_page(_ids("players")["Star 2"])
    assert [(s.season, s.phase, s.averages.games) for s in page.seasons] == [
        ("2026-27", "regular_season", 2), ("2026-27", "playoffs", 4)]
    assert [s.phase for s in page.career] == ["regular_season", "playoffs"]
    assert len(page.games) == 7 and page.games[0].phase == "playoffs"
    history = team_page(_ids("teams")["Boston Celtics"]).history[0]
    assert (history.wins, history.regular_wins, history.playoff_rounds, history.champion) == (6, 2, 1, False)


def test_box_scores_and_player_games_come_from_the_nba_file(league):
    client = TestClient(app)
    box = client.get(f"/games/{db.NBA_FIRST_ID}/boxscore").json()
    assert (box["competition"], box["home"]["team"]["name"], box["home"]["score"]) == ("nba", "Boston Celtics", 100)
    star = box["home"]["players"][0]["player"]["id"]
    assert client.get(f"/games/{db.NBA_FIRST_ID}/players/{star}").json()["stats"]["efficiency"] == 36
    assert client.get("/games/1/boxscore").json()["competition"] == "euroleague"


def test_nba_ids_without_the_file_are_not_found_and_make_no_file(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATABASE_FILE", str(tmp_path / "main.db"))
    create_tables()
    client = TestClient(app)
    for path in ("/games/1000000/boxscore", "/games/1000000/players/1000000", "/teams/1000000", "/players/1000000"):
        assert client.get(path).status_code == 404
    assert not db.has_nba()


def test_pace_is_per_48_minutes():
    line = dict(fg2_attempted=60, fg3_attempted=40, offensive_rebounds=10, turnovers=10, ft_attempted=0, minutes=240)
    assert game_advanced(line, line, 48)["pace"] == 100
    assert game_advanced({**line, "minutes": 200}, line)["pace"] == 100


def test_quarter_points():
    text = "[{'value': 30.0, 'period': 1.0}\n {'displayValue': '25', 'period': 2, 'value': 25.0}\n" \
           " {'value': 20.0, 'period': 3.0}\n {'value': 25.0, 'period': 4.0}\n {'value': 8.0, 'period': 5.0}\n" \
           " {'value': 4.0, 'period': 6.0}]"
    assert nba.quarter_points(text, 112) == {"q1": 30, "q2": 25, "q3": 20, "q4": 25, "ot": 12}
    assert nba.quarter_points(text, 111) == {} == nba.quarter_points("", 100)


# --- Tiebreakers, on hand-made results --------------------------------------------------------------
PLACES = {"A": ("East", "Atlantic"), "B": ("East", "Atlantic"), "C": ("East", "Central"), "D": ("East", "Central"),
          "X": ("West", "Pacific"), "Y": ("West", "Pacific")}


def _east(*results):
    """The East's order after these results: 'AB' = A beat B by one."""
    rows = {t: TeamRow(t, t) for t in PLACES}
    games = []
    for winner, loser in results:
        rows[winner].wins, rows[winner].played = rows[winner].wins + 1, rows[winner].played + 1
        rows[loser].losses, rows[loser].played = rows[loser].losses + 1, rows[loser].played + 1
        rows[winner].points_for += 1
        rows[loser].points_against += 1
        games.append((winner, loser, True, 1, 0))
    return "".join(r.team for r in Conferences(rows, games, PLACES).table("East"))


def test_win_percentage_not_wins_ranks():
    assert _east("AX", "AX", "XA", "BX", "CX", "XC", "XD")[0] == "B"  # 1-0 is ahead of 2-1


def test_a_nickname_finds_the_player(league):
    with db.get_connection("nba") as conn:
        conn.execute("UPDATE players SET name = 'Shai Gilgeous-Alexander' WHERE name = 'Star 2'")
        nba.save_player_nicknames(conn)
    assert is_nba_name("player", "SGA")


def test_two_level_teams_go_by_their_own_games_first():
    # A and C are 2-1 each and lead their divisions; C won their game.
    order = _east("CA", "AX", "AX", "CX", "XC", "XB", "XD")
    assert order.index("C") < order.index("A")


def test_a_division_leader_is_ahead_when_they_split():
    # B and C are both 1-1 and split their games; A leads B's division, C leads its own.
    order = _east("BC", "CB", "AX", "XD")
    assert order == "ACBD"


def test_three_level_teams_put_the_division_leader_first():
    # A (2-0) leads the Atlantic. B, C and D are 1-1: C leads the Central on its win over D.
    order = _east("AX", "AX", "CD", "XC", "DB", "BX")
    assert order == "ACDB"


# --- Questions ------------------------------------------------------------------

def test_a_name_picks_the_file(league):
    assert is_nba_name("team", "Celtics") and is_nba_name("team", "Lakers", ["2026-27"])
    assert not is_nba_name("team", "Alpha") and not is_nba_name("team", "Nobody")
    spec = with_own_league(QuerySpec(team="Boston", stats=["points"]))
    assert spec.competition == "nba"
    # Named by the user: kept, even when the name isn't there.
    assert with_own_league(QuerySpec(team="Boston", stats=["points"], competition="eurocup")).competition == "eurocup"


def test_a_name_in_both_files_goes_by_the_season(league):
    conn = db.get_connection("nba")
    with conn:
        save_aliases(conn.cursor(), "team", db.NBA_FIRST_ID, ["Alpha"])
    conn.close()
    ours = query_stats(["win_pct"], team="Alpha").games
    assert ours and not is_nba_name("team", "Alpha", ["2024-25"])  # the league with games that season
    assert is_nba_name("team", "Alpha", ["2026-27"]) and is_nba_name("team", "Alpha")  # the newer games


def test_an_nba_question_counts_the_regular_season(league):
    boston = query_stats(["points", "pir"], team="Celtics", competition="nba")
    assert [g.team_score for g in boston.games] == [100, 99, 100]  # not the Cup final
    assert boston.filters["phase"] == "regular_season"
    assert "The NBA data starts in 2026-27" in boston.notes[0]
    assert len(query_stats(["points"], team="Celtics", competition="nba", last_n=5).games) == 4
    star = query_stats(["pir"], player="Star 2", competition="nba")
    assert list(star.summary) == ["efficiency"]  # Europe's PIR is the NBA's own efficiency


def test_nba_rankings_and_what_it_cannot_answer(league):
    ranked = answer_ranking_for_question(
        RankingRequest("team_rankings", RankingSpec(stats=["points"], season="2026-27"), "Celtics"), True)
    assert "Boston Celtics (3 games), ranks out of 5 teams" in ranked.text
    players = player_rankings(["points"], competition="nba", min_games=1)
    assert players.ranked_count == 1 or players.players[0].values["points"] >= players.players[-1].values["points"]
    with pytest.raises(QueryError, match="NBA data doesn't have"):
        query_stats(["points"], competition="nba", team="Celtics", coach="Someone")
    assert ranking_in_own_league("lineups", LineupSpec(team="Celtics")).competition == "nba"


def test_the_agents_tools_know_the_nba(league):
    out = run_tool_output("query_stats", {"team": "Celtics", "stats": ["points"], "season": "2026-27"}, True)
    assert "competition=nba" in out.text and out.data["teams"][str(db.NBA_FIRST_ID)]["name"] == "Boston Celtics"
    assert "NBA" in run_tool("resolve_name", {"kind": "team", "name": "Lakers"})
    assert run_tool("team_roster", {"team": "Celtics", "season": "2026-27"}).startswith("Boston Celtics, NBA 2026-27: 4")


def test_prompts_name_the_nba_only_where_it_is_loaded(league, monkeypatch, tmp_path):
    assert "The NBA is loaded too, seasons 2026-27" in build_instructions()
    assert "The NBA is loaded too" in system_prompt()
    monkeypatch.setattr(db, "NBA_DATABASE_FILE", str(tmp_path / "none.db"))
    assert "NBA is loaded" not in build_instructions() + system_prompt()
    assert "another competition (NBA, Basketball" in build_instructions()
    with pytest.raises(QueryError, match="isn't loaded here"):
        query_stats(["points"], team="Celtics", competition="nba")
    assert not is_nba_name("team", "Celtics") and not (tmp_path / "none.db").exists()
