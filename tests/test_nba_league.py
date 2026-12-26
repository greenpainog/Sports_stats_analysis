"""The NBA on the league pages: its own database file, conference tables and their tiebreakers."""
import pytest
from fastapi.testclient import TestClient

import database.db as db
from analysis.images import pictures
from analysis.nba import Conferences
from analysis.schedule import games_between, season_games, season_names
from analysis.stat_query import QueryError
from analysis.standings import TeamRow, standings
from api.main import app
from database.repositories import save_game_bundle
from database.schema import create_tables
from ingestion import nba
from tests.test_stat_query import build_test_league

BOS, NYK, MIA, LAL, DEN = "2", "18", "14", "13", "7"
NAMES = {BOS: "Boston Celtics", NYK: "New York Knicks", MIA: "Miami Heat", LAL: "Los Angeles Lakers",
         DEN: "Denver Nuggets"}
STATS = {"points": 30, "efficiency": 35, "total_rebounds": 8, "assists": 5, "minutes": 40}


def _game(number, home, away, score, phase="regular_season", day=None):
    return {
        "source": nba.SOURCE, "source_game_id": str(number), "competition": nba.COMPETITION, "season": "2026-27",
        "start_time": f"2026-11-{day or number:02d}T00:30:00Z", "status": "finished", "phase": phase,
        "home_team": {"name": NAMES[home], "source_team_id": home},
        "away_team": {"name": NAMES[away], "source_team_id": away},
        "home_score": score[0], "away_score": score[1],
        "stats": [{"entity_type": "player", "team": "home", "player": {"name": f"Star {home}", "source_player_id": home},
                   "stat_name": name, "stat_value": value + number} for name, value in STATS.items()],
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
    for path in ("/previews/nba/1", "/projections/nba/1"):
        assert client.get(path).status_code in (404, 422)  # not yet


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
