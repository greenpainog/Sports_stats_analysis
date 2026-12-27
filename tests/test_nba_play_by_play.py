"""The NBA's play-by-play: its plays as our events, and who was on the floor from the NBA's rotations."""
import csv

import pytest
from fastapi.testclient import TestClient

import database.db as db
from analysis.lineups import lineup_rankings
from analysis.stat_query import query_stats
from api.main import app
from database.repositories import save_game_bundle
from database.schema import create_tables
from ingestion import nba
from ingestion import nba_play_by_play as pbp

HOME, AWAY = "2", "18"
STARTERS = {side: [f"{side}{n}" for n in range(1, 6)] for side in ("h", "a")}  # and h6, a6 on the bench


def _row(period, clock, team=None, player=None, home=0, away=0, **values):
    row = dict.fromkeys(
        ("is_free_throw", "scoring_play", "is_field_goal", "is_made_shot", "is_block", "is_rebound", "is_turnover",
         "is_steal", "is_foul", "is_substitution", "is_end_period_heave"), "false")
    row |= dict.fromkeys(("assist_player_id", "shooter_player_id", "block_player_id", "steal_player_id",
                          "foul_player_id", "athlete_id_2", "points_attempted", "coordinate_x_raw", "coordinate_y_raw"), "")
    return row | {"game_id": "77", "season": "2027", "v3_game_id": "22600077", "type_text": "", "period_number": str(period),
                  "clock_display_value": clock, "team_id": team or "", "athlete_id_1": player or "",
                  "home_team_id": HOME, "away_team_id": AWAY, "home_score": str(home), "away_score": str(away)} | values


def _shot(period, clock, team, player, home, away, value=2, made=True, **more):
    return _row(period, clock, team, player, home, away, is_field_goal="true", points_attempted=str(value),
                is_made_shot=str(made).lower(), scoring_play=str(made).lower(), **more)


def _free_throw(period, clock, team, player, home, away, made=True):
    return _row(period, clock, team, player, home, away, is_free_throw="true", scoring_play=str(made).lower())


def _sub(period, clock, team, on, off):
    return _row(period, clock, team, on, is_substitution="true", athlete_id_2=off)


# h6 comes on for h5 between two free throws at 6:00 of the first quarter, and a6 for a1 between the 3rd and the 4th.
PLAYS = [
    _shot(1, "11:30", HOME, "h1", 2, 0, assist_player_id="h2", coordinate_x_raw="42.0", coordinate_y_raw="5.0"),
    _shot(1, "11:00", AWAY, "a1", 2, 0, value=3, made=False, is_block="true", block_player_id="h5"),
    _row(1, "10:58", HOME, None, 2, 0, is_rebound="true", type_text="Defensive Rebound"),
    _row(1, "6:00", AWAY, "a2", 2, 0, is_foul="true", type_text="Shooting Foul", foul_player_id="a2"),
    _free_throw(1, "6:00", HOME, "h1", 3, 0),
    _sub(1, "6:00", HOME, "h6", "h5"),
    _free_throw(1, "6:00", HOME, "h1", 4, 0),
    _row(1, "5:00", AWAY, "a3", 4, 0, is_turnover="true", type_text="Bad Pass", is_steal="true", steal_player_id="h6"),
    _shot(1, "0.4", HOME, "h1", 4, 0, value=3, made=False, is_end_period_heave="true"),
    _shot(4, "4:00", AWAY, "a6", 4, 3, value=3),
    _row(4, "3:00", HOME, "h3", 4, 3, is_foul="true", type_text="Technical Foul", foul_player_id="h3"),
    _row(4, "0.0", None, None, 4, 3, type_text="End Game"),
]
ROTATION = {"home": [(f"9{p}", f"Player {p.upper()}", start, end) for p, start, end in (
                ("h1", 0, 2880), ("h2", 0, 2880), ("h3", 0, 2880), ("h4", 0, 2880), ("h5", 0, 360.2), ("h6", 360.2, 2880))],
            "away": [(f"9{p}", f"Player {p.upper()}", start, end) for p, start, end in (
                ("a1", 0, 2160), ("a2", 0, 2880), ("a3", 0, 2880), ("a4", 0, 2880), ("a5", 0, 2880), ("a6", 2160, 2880))]}
MINUTES = {"h5": 6, "h6": 42, "a1": 36, "a6": 12}
PLUS_MINUS = {"h5": 4, "h6": -3, "a1": -4, "a6": 3, **{f"h{n}": 1 for n in range(1, 5)}, **{f"a{n}": -1 for n in range(2, 6)}}


def test_the_clock():
    assert pbp.elapsed_seconds(1, "12:00") == 0 and pbp.elapsed_seconds(2, "11:42") == 738
    assert pbp.elapsed_seconds(4, "0.4") == 2880 and pbp.elapsed_seconds(5, "5:00") == 2880


def test_plays_as_our_events():
    kinds = [[kind for kind, _, _ in pbp.play_events(row)] for row in PLAYS]
    assert kinds == [["2FGM", "AS"], ["3FGA", "FV", "AG"], ["TEAM_REBOUND"], ["CM"], ["FTM"], [], ["FTM"], ["TO", "ST"],
                     ["HEAVE"], ["3FGM"], ["TECHNICAL"], ["EG"]]
    assert pbp.play_events(PLAYS[1]) == [("3FGA", AWAY, "a1"), ("FV", HOME, "h5"), ("AG", AWAY, "a1")]
    # Before 2025-26 a missed heave was the player's attempt.
    assert pbp.play_events(PLAYS[8] | {"season": "2026"})[0][0] == "HEAVE"
    assert pbp.play_events(PLAYS[8] | {"season": "2025"})[0][0] == "3FGA"


def test_a_change_between_free_throws_counts_after_them():
    codes = {HOME: [(p[1:], s, e) for p, _, s, e in ROTATION["home"]], AWAY: [(p[1:], s, e) for p, _, s, e in ROTATION["away"]]}
    events, starters = pbp.build_events(PLAYS, codes, HOME, AWAY)
    assert starters == {HOME: set(STARTERS["h"]), AWAY: set(STARTERS["a"])}
    kinds = [(e["play_type"], e["player_code"]) for e in events]
    last_free_throw = max(i for i, (kind, _) in enumerate(kinds) if kind == "FTM")
    assert kinds[last_free_throw + 1:last_free_throw + 3] == [("OUT", "h5"), ("IN", "h6")]
    # The change between quarters isn't among the plays: it comes before the fourth quarter's first event.
    at = kinds.index(("IN", "a6"))
    assert events[at]["elapsed"] == 2160 and kinds[at + 1] == ("3FGM", "a6")


def test_players_are_matched_by_name_then_by_minutes():
    names = {"1": "Nikola Jokić", "2": "Jimmy Butler III", "3": "Nene"}
    rotation = [("11", "Nikola Jokic", 0, 600), ("12", "Jimmy Butler", 0, 300), ("13", "Maybyner Hilario", 0, 1200)]
    known = {}
    assert pbp.match_players(rotation, names, {"1": 600, "2": 300, "3": 1200}, known) == {"11": "1", "12": "2", "13": "3"}
    assert known == {"11": "1", "12": "2"}  # a match by minutes alone isn't kept for other games
    assert pbp.match_players(rotation[2:], {"3": "Nene"}, {"3": 60}, {}) == {}


def _bundle():
    people = {"home": [f"h{n}" for n in range(1, 7)], "away": [f"a{n}" for n in range(1, 7)]}
    return {
        "source": nba.SOURCE, "source_game_id": "77", "competition": nba.COMPETITION, "season": "2026-27",
        "start_time": "2026-11-01T00:00:00Z", "status": "finished", "phase": "regular_season",
        "home_team": {"name": "Boston Celtics", "source_team_id": HOME, "aliases": ["Celtics"]},
        "away_team": {"name": "New York Knicks", "source_team_id": AWAY, "aliases": ["Knicks"]},
        "home_score": 4, "away_score": 3,
        "appearances": [{"team": side, "player": {"name": f"Player {p.upper()}", "source_player_id": p}}
                        for side, players in people.items() for p in players],
        "stats": [{"entity_type": "player", "team": side, "player": {"name": f"Player {p.upper()}", "source_player_id": p},
                   "stat_name": stat, "stat_value": value} for side, players in people.items() for p in players
                  for stat, value in (("minutes", MINUTES.get(p, 48)), ("plus_minus", PLUS_MINUS[p]))]}


@pytest.fixture
def league(tmp_path, monkeypatch):
    main, own = str(tmp_path / "main.db"), str(tmp_path / "nba.db")
    monkeypatch.setattr(db, "DATABASE_FILE", own)
    nba.use_database(own)
    save_game_bundle(_bundle())
    monkeypatch.setattr(db, "NBA_DATABASE_FILE", own)
    monkeypatch.setattr(db, "DATABASE_FILE", main)
    create_tables()
    monkeypatch.setattr(nba, "RAW_DIR", tmp_path)
    return tmp_path


def _write(path, rows):
    with open(path, "w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _files(folder, monkeypatch, with_rotation=True):
    _write(folder / "plays.csv", [PLAYS[0] | {"game_id": "1"}, *PLAYS])  # another game, not loaded, is skipped
    _write(folder / "game_rotations_2027.csv", [
        {"game_id": "0022600077" if with_rotation else "0022600078", "person_id": person, "player_first": name.split()[0],
         "player_last": name.split()[1], "in_time_real": start * 10, "out_time_real": end * 10, "side": side,
         "rotation_complete": "true"} for side, stints in ROTATION.items() for person, name, start, end in stints])
    monkeypatch.setattr(pbp, "fetch_plays", lambda *args: folder / "plays.csv")


def test_a_season_is_stored_with_sound_lineups(league, monkeypatch):
    _files(league, monkeypatch)
    conn = db.get_connection("nba")
    checks = pbp.load_season(conn, 2027, download=False)
    assert [(c["problems"], c["plus_minus_mismatches"], c["minutes_max_diff"]) for c in checks] == [(None, 0, 0)]
    assert pbp.load_season(conn, 2027, download=False) == []  # already there
    conn.close()
    best = lineup_rankings("Celtics", 5, competition="nba", season="2026-27", sort="minutes")
    assert [(round(l.minutes), l.plus_minus) for l in best.lineups] == [(42, -3), (6, 4)]
    clutch = query_stats(["points"], player="Player A6", competition="nba", season="2026-27", clutch=True)
    assert clutch.games and "3.0 per game" in clutch.describe()
    with db.get_connection("nba") as conn:
        game, player = conn.execute("SELECT g.id, p.id FROM games g, players p WHERE p.name = 'Player A6'").fetchone()
    lines = TestClient(app).get(f"/games/{game}/players/{player}").json()["periods"]
    assert [(line["period"], line["stats"]["minutes"], line["stats"]["points"]) for line in lines] == [
        (1, 0, 0), (2, 0, 0), (3, 0, 0), (4, 12, 3)]
    with db.get_connection("nba") as conn:
        shooter = conn.execute("SELECT id FROM players WHERE name = 'Player H1'").fetchone()[0]
    # 17 feet to the right of the basket and 5 in front, in cm; his heave has no spot and isn't an attempt.
    shots = TestClient(app).get(f"/games/{game}/players/{shooter}").json()["shots"]
    assert shots == [{"x": 518, "y": 152, "value": 2, "made": True, "period": 1, "clock": "11:30", "zone": None}]


def test_a_game_without_its_rotation_is_tried_again(league, monkeypatch):
    _files(league, monkeypatch, with_rotation=False)
    conn = db.get_connection("nba")
    first = pbp.load_season(conn, 2027, download=False)
    assert pbp.NO_ROTATION in first[0]["problems"]
    _files(league, monkeypatch)
    assert pbp.load_season(conn, 2027, download=False)[0]["problems"] is None
    conn.close()
