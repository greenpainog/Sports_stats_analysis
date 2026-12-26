"""Older seasons: their formats in the loaders, and the downloader's rules. No network, no real data."""
import json
from datetime import date, datetime

import pytest
import requests

import database.db as db
from database.repositories import save_game_bundle
from database.schema import create_tables
from ingestion import esake, euroleague, history_download
from ingestion.history_download import Downloader, Missing, Refused, european_seasons, greek_seasons, seconds_to_wait
from ingestion.play_by_play import parse_events
from ingestion.shots import parse_shots


# --- Euroleague and EuroCup ---

def _phase(code, group):
    return euroleague._phase({"phaseType": {"code": code}, "group": {"rawName": group}}, "a game")


def test_second_group_stages_and_the_2007_knockout_rounds():
    assert _phase("TS", "E") == "second_round"
    assert _phase("L32", "G") == _phase("L16", "I") == "second_round"
    assert _phase("L32", "Eliminatory A") == _phase("L16", "Eliminatory VIII") == "playoffs"
    assert _phase("8F", "Eliminatory H") == "playoffs"


def test_old_shot_codes_read_as_todays():
    def shot(action):
        return {"ID_ACTION": action, "TEAM": "AAA", "ID_PLAYER": "P1", "COORD_X": 0, "COORD_Y": 0, "POINTS": 0}
    rows = [shot(a) for a in ("LAYUPMD", "DUNK", "2FGM", "LAYUPATT", "2FGAB", "3FGAB", "FTM")]
    box = {"FieldGoalsMade2": 3, "FieldGoalsAttempted2": 5, "FieldGoalsMade3": 0, "FieldGoalsAttempted3": 1, "FreeThrowsMade": 1}
    assert euroleague.check_shots_match_box(rows, "AAA", box)[1] == 0
    assert euroleague.shot_totals(rows)["paint_points"] == 6
    assert [(s["value"], s["made"]) for s in parse_shots(rows)] == [(2, 1), (2, 1), (2, 1), (2, 0), (2, 0), (3, 0)]
    events = parse_events({"FirstQuarter": [{"PLAYTYPE": "LAYUPMD ", "NUMBEROFPLAY": 1, "MARKERTIME": "09:30"}]})
    assert events[0]["play_type"] == "2FGM"


# --- Greek league ---

@pytest.mark.parametrize("season, link", [
    ("2025-26", "1052912363"), ("2023-24", "F45471499"), ("2022-23", "494448091"), ("2021-22", "1842586009"),
    ("2020-21", "67085228"), ("2018-19", "1490819379"), ("2014-15", "F40569720"), ("2007-08", "00000006")])
def test_championship_ids_in_player_links(season, link):
    assert esake._page_championship(f'<a href="?idplayer=X&idchampionship={link}">') == esake.CHAMPIONSHIPS[season]


def test_old_pages_write_afternoon_hours_as_morning_ones():
    assert esake._start_time("Κυρ 20 Νοε", "07:00", "2011-12") == "2011-11-20T17:00:00Z"
    assert esake._start_time("Κυρ 20 Νοε", "12:30", "2011-12") == "2011-11-20T10:30:00Z"


def test_a_date_the_site_mistyped_does_not_lose_the_game():
    html = ('<div class="esake-program-game"><img src="clock.svg"> Τετ 21 00 - 05:00</div>'
            '<a href="EsakegameView?idgame=41A2379E">101&nbsp;-&nbsp;72</a>')
    assert esake.list_games(html, "2011-12") == [{"idgame": "41A2379E", "score": (101, 72), "start_passed": False}]


def test_unlisted_playoff_rounds_are_tried_one_by_one(monkeypatch):
    pages = {"01", "02", "04"}  # 03 is empty, 05 and 06 end the search
    asked = []

    def page(downloader, championship, code, playoffs=False):
        assert playoffs
        asked.append(code)
        return '<a href="/el/action/EsakegameView?idgame=1">' if code in pages else "<html>"

    monkeypatch.setattr(history_download, "_greek_round", page)
    assert history_download._numbered_playoff_rounds(None, "DC917125") == ["01", "02", "04"]
    assert asked == ["01", "02", "03", "04", "05", "06"]


def test_a_page_with_a_score_but_no_player_lines():
    page = ('clock2.svg"><span>Σαβ 14 Νοε</span> 17:00 <div class="esake-pgame-view-final-score">'
            '<span>ΑΕΚ</span><img src="/dat/esaketeam/00000010/a.png">'
            '<span>80&nbsp;<span>vs</span>&nbsp;72</span>'
            '<img src="/dat/resize/esaketeam/00000008/b.png"><span>ΚΑΒΑΛΑ</span></div></div></div><table></table>')
    with pytest.raises(esake.NoBoxScore):
        esake.parse_game_page(page, "X", "2015-16")


# --- Names ---

def _save(game_id, start, name, player):
    save_game_bundle({
        "source": "euroleague", "source_game_id": game_id, "competition": {"name": "EuroLeague", "source_competition_id": "E"},
        "season": "x", "start_time": start, "status": "finished", "home_score": 1, "away_score": 0,
        "home_team": {"name": name, "source_team_id": "IST", "aliases": []},
        "away_team": {"name": "Other", "source_team_id": "OTH", "aliases": []},
        "appearances": [{"team": "home", "player": {"name": player, "source_player_id": "P1"}}], "stats": []})


def test_an_older_game_never_renames_a_club_or_a_player(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATABASE_FILE", str(tmp_path / "t.db"))
    create_tables()
    _save("new", "2026-10-01T18:00:00Z", "Anadolu Efes Istanbul", "Shane Larkin")
    _save("old", "2007-10-01T18:00:00Z", "Efes Pilsen", "Larkin Shane")
    conn = db.get_connection()
    try:
        names = [conn.execute(f"SELECT name FROM {table} ORDER BY id").fetchone()[0] for table in ("teams", "players")]
        aliases = {row[0] for row in conn.execute("SELECT alias FROM team_aliases")}
    finally:
        conn.close()
    assert names == ["Anadolu Efes Istanbul", "Shane Larkin"]
    assert "Efes Pilsen" in aliases  # still found by its old name
    _save("newer", "2026-11-01T18:00:00Z", "Efes New Sponsor", "Shane Larkin")
    conn = db.get_connection()
    try:
        assert conn.execute("SELECT name FROM teams ORDER BY id").fetchone()[0] == "Efes New Sponsor"
    finally:
        conn.close()


# --- Downloader ---

def test_when_it_waits():
    morning, evening = datetime(2026, 12, 28, 10), datetime(2026, 12, 28, 16, 30)
    assert seconds_to_wait(morning) and not seconds_to_wait(evening)
    assert not seconds_to_wait(morning, no_quiet_until=date(2026, 12, 28))
    assert seconds_to_wait(morning, no_quiet_until=date(2026, 12, 27))
    assert seconds_to_wait(evening, lock_age_hours=0.1)  # the daily update is running
    assert not seconds_to_wait(evening, lock_age_hours=9)  # left by a run that crashed


def test_seasons():
    assert european_seasons()[:3] == [("U", 2024), ("E", 2023), ("U", 2023)]
    assert european_seasons()[-1] == ("U", 2007)
    assert greek_seasons()[0] == "2023-24" and greek_seasons()[-1] == "2007-08"
    assert all(season in esake.CHAMPIONSHIPS for season in greek_seasons())


@pytest.fixture
def downloader(tmp_path, monkeypatch):
    monkeypatch.setattr(history_download, "MISSING_FILE", tmp_path / "missing.json")
    monkeypatch.setattr(history_download, "UPDATE_LOCK", tmp_path / "update.lock")
    waits = []
    made = Downloader(date.max, sleep=waits.append)
    made.waits = waits
    return made


def _answers(*answers):
    left = list(answers)

    def fetch():
        answer = left.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    return fetch


def _http(status):
    response = requests.Response()
    response.status_code = status
    return requests.HTTPError(response=response)


def test_a_dropped_connection_is_tried_again(downloader):
    assert downloader.get(_answers(requests.ConnectionError(), _http(503), _http(429), "page")) == "page"
    assert downloader.waits == list(history_download.RETRY_WAITS[:3])


def test_a_refusal_stops_at_once_and_an_empty_answer_is_missing(downloader):
    with pytest.raises(Refused):
        downloader.get(_answers(_http(403)))
    with pytest.raises(Refused):
        downloader.get(_answers(*[requests.ConnectionError()] * 20))
    empty = json.JSONDecodeError("Expecting value", "", 0)
    with pytest.raises(Missing):
        downloader.get(_answers(empty, empty))
    assert downloader.get(_answers(empty, "page")) == "page"
    downloader.note_missing("header_E2007_1.json", "empty answer")
    assert Downloader().missing == {"header_E2007_1.json": "empty answer"}


# --- Projections ---

def test_projections_read_only_the_newest_three_seasons(tmp_path, monkeypatch):
    from analysis.projections import load_games, recent_seasons
    monkeypatch.setattr(db, "DATABASE_FILE", str(tmp_path / "t.db"))
    create_tables()
    box = {"fg2_made": 20, "fg2_attempted": 40, "fg3_made": 8, "fg3_attempted": 20, "ft_made": 10, "ft_attempted": 14,
           "offensive_rebounds": 9, "defensive_rebounds": 24, "turnovers": 11, "steals": 5, "blocks": 2,
           "assists": 15, "points": 74}
    for year in (2007, 2023, 2024, 2025, 2026):
        save_game_bundle({
            "source": "euroleague", "source_game_id": f"E{year}-1",
            "competition": {"name": "EuroLeague", "source_competition_id": "E"}, "season": euroleague.season_name(year),
            "start_time": f"{year}-10-10T18:00:00Z", "status": "finished", "home_score": 74, "away_score": 70,
            "home_team": {"name": "A", "source_team_id": "A"}, "away_team": {"name": "B", "source_team_id": "B"},
            "stats": [{"entity_type": "team", "team": side, "stat_name": name, "stat_value": value}
                      for side in ("home", "away") for name, value in box.items()]})
    conn = db.get_connection()
    try:
        assert recent_seasons(conn) == ["2026-27", "2025-26", "2024-25"]
    finally:
        conn.close()
    assert [g.season for g in load_games("euroleague")] == ["2024-25", "2025-26", "2026-27"]
    assert len(load_games("euroleague", seasons=None)) == 5


def test_last_season_fades_out_as_this_one_is_played():
    from analysis.projections import LEAGUE_SETTINGS, Model, Settings
    model = Model(Settings(previous_season_weight=0.5, previous_season_until=10))
    last, this = [("2025-26",)] * 30, ("2026-27",)
    assert model._previous_weight(last, "2026-27") == 0.5  # nothing played yet: last season leads
    assert model._previous_weight(last + [this] * 5, "2026-27") == 0.25
    assert model._previous_weight(last + [this] * 10, "2026-27") == model._previous_weight(last + [this] * 12, "2026-27") == 0
    assert Model(Settings(previous_season_weight=0.5))._previous_weight(last + [this] * 12, "2026-27") == 0.5
    assert all(s.previous_season_until == 15 for s in LEAGUE_SETTINGS.values())


# --- Loading ---

def _box(points, lines, total=None):
    """A team's box score: one player per entry of `lines` (his points)."""
    def values(n):
        return dict.fromkeys(esake.COLUMNS) | {"points": n, "minutes": 40.0, "ft": (n, n)}
    box = esake.TeamBox("X", "00000008", [esake.Line(values(n), name=f"P {i}", raw_name=f"P {i}", source_player_id=f"{points}{i}")
                                          for i, n in enumerate(lines)])
    box.totals = esake.Line(values(sum(lines) if total is None else total))
    return box


def test_what_is_kept_of_an_incomplete_greek_page():
    assert esake.box_state(_box(80, [50, 30]), 80) == "complete"
    assert esake.box_state(_box(80, [50, 20]), 80) == "player missing"
    assert esake.box_state(_box(80, [50, 40]), 80) == "unusable"
    assert esake.box_state(_box(80, [50, 20], total=80), 80) == "unusable"
    assert esake.box_state(esake.TeamBox("X", "00000008"), 80) == "unusable"
    game = esake.EsakeGame("G", 1, "2012-01-21T15:00:00Z", None, _box(80, [50, 20]), _box(70, [40, 30]), 80, 70, [])
    with pytest.raises(ValueError):
        esake.build_game_bundle(game, "2011-12")
    stats = esake.build_game_bundle(game, "2011-12", incomplete=True)["stats"]
    assert {(s["team"], s["entity_type"]) for s in stats} == {("home", "player"), ("away", "player"), ("away", "team")}


def test_a_shots_cell_that_cannot_be_right():
    assert esake._made_attempted("3 - 7") == (3, 7) and esake._made_attempted("-") is None
    with pytest.raises(esake.MalformedShots):
        esake._made_attempted("0--1")


def test_a_club_with_only_greek_games_folds_into_its_european_row(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATABASE_FILE", str(tmp_path / "t.db"))
    create_tables()
    save_game_bundle({
        "source": "esake", "source_game_id": "G1", "competition": {"name": "GBL", "source_competition_id": "GBL"},
        "season": "2026-27", "start_time": "2026-10-01T18:00:00Z", "home_score": 80, "away_score": 70,
        "home_team": {"name": "AEK Athens", "source_team_id": "00000010", "aliases": ["AEK"]},
        "away_team": {"name": "Kavala", "source_team_id": "00000008"},
        "stats": [{"entity_type": "team", "team": "home", "stat_name": "points", "stat_value": 80}]})
    conn = db.get_connection()
    try:
        esake.link_teams(conn)  # no European AEK yet: nothing to do
        assert conn.execute("SELECT COUNT(*) FROM source_links").fetchone()[0] == 0
        save_game_bundle({
            "source": "euroleague", "source_game_id": "U2015-1", "competition": {"name": "EuroCup", "source_competition_id": "U"},
            "season": "2015-16", "start_time": "2015-10-01T18:00:00Z", "home_score": 1, "away_score": 0,
            "home_team": {"name": "AEK Athens", "source_team_id": "AEK", "aliases": ["AEK"]},
            "away_team": {"name": "Other", "source_team_id": "OTH"}}, conn)
        esake.link_teams(conn)
        esake.link_teams(conn)  # again: nothing changes
        rows = conn.execute("SELECT id, source FROM teams WHERE name = 'AEK Athens'").fetchall()
        assert [source for _, source in rows] == ["euroleague"]
        aek = rows[0][0]
        assert conn.execute("SELECT COUNT(*) FROM games WHERE home_team_id = ?", (aek,)).fetchone()[0] == 2
        assert conn.execute("SELECT team_id FROM game_stats").fetchall() == [(aek,)]
        assert conn.execute("SELECT source_id, entity_id FROM source_links").fetchall() == [("00000010", aek)]
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        conn.close()


def test_a_failed_game_in_a_bulk_load_undoes_only_itself(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATABASE_FILE", str(tmp_path / "t.db"))
    create_tables()
    game = {"source": "s", "competition": {"name": "C"}, "season": "x", "start_time": "2015-10-01T18:00:00Z",
            "home_team": {"name": "A"}, "away_team": {"name": "B"}}
    conn = db.get_connection()
    try:
        save_game_bundle({**game, "source_game_id": "1"}, conn)
        with pytest.raises(ValueError):
            save_game_bundle({**game, "source_game_id": "2", "stats": [{"entity_type": "team", "team": "nobody"}]}, conn)
        save_game_bundle({**game, "source_game_id": "3"}, conn)
        conn.commit()
        assert [r[0] for r in conn.execute("SELECT source_game_id FROM games ORDER BY id")] == ["1", "3"]
    finally:
        conn.close()


# --- The same player in both sources ---

@pytest.mark.parametrize("greek, european, dates, together, verdict", [
    ("Tzeims Nanali", "James Nunnally", "same", False, "link"),
    ("Kenny Williams", "Deane Williams", "near", False, None),  # the same birth year isn't enough
    ("Giorgos Papagiannis", "Georgios Papagiannis", "near", False, "link"),
    ("Milos Teontosits", "Milos Teodosic", None, True, "link"),  # both had him at Olympiacos that season
    ("Milos Teontosits", "Milos Teodosic", None, False, "look"),
    ("Jordan Walker", "Jordan Walker", "different", False, None),
    ("Panagiotis Papadopoulos", "Panagiotis Vasilopoulos", None, True, "look")])
def test_when_two_names_are_one_player(greek, european, dates, together, verdict):
    from ingestion.match_players import judge, name_likeness, sound_key
    assert judge(name_likeness(sound_key(greek), sound_key(european)), dates, together) == verdict


def test_birth_dates_with_a_slip_are_near():
    from ingestion.match_players import compare_birth_dates
    assert compare_birth_dates("1995-01-02", "1995-02-01") == "near"
    assert compare_birth_dates("1995-01-02", "1995-01-02") == "same"
    assert compare_birth_dates("1999-08-11", "1997-10-19") == "different"
    assert compare_birth_dates(None, "1997-10-19") is None


def test_a_code_the_source_wrote_by_mistake_is_read_as_the_players_own():
    assert euroleague._player_code("MAD991    ") == "PKSF"
    assert not set(euroleague.PLAYER_CODE_FIXES) & set(euroleague.PLAYER_CODE_FIXES.values())


# --- Clocks that can't be used ---

def test_an_event_without_a_time_takes_the_one_before_it():
    def play(number, clock):
        return {"PLAYTYPE": "2FGM", "NUMBEROFPLAY": number, "MARKERTIME": clock}
    events = parse_events({"FirstQuarter": [play(1, "ND"), play(2, "09:30"), play(3, "ND")],
                           "SecondQuarter": [play(4, "ND")]})
    assert [e["elapsed"] for e in events] == [0, 30, 30, 600]


def test_games_with_a_wrong_clock_are_left_out_only_where_time_matters():
    import sqlite3
    from analysis.pbp_query import usable_games
    from ingestion.play_by_play import CLOCK_PROBLEM
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE pbp_checks (game_id INTEGER, problems TEXT)")
    conn.executemany("INSERT INTO pbp_checks VALUES (?, ?)",
                     [(1, None), (2, f"{CLOCK_PROBLEM}: minutes up to 900 s off"), (3, "six players on the floor")])

    def usable(**needs):
        notes = []
        return usable_games(conn, [1, 2, 3], needs.pop("need_lineups", False), notes, **needs), notes
    assert usable() == ([1, 2, 3], [])
    games, notes = usable(need_clock=True)
    assert games == [1, 3] and len(notes) == 1 and "game clock" in notes[0]
    games, notes = usable(need_lineups=True)
    assert games == [1] and len(notes) == 2  # each game counted under one reason


# --- A box score that stops before the end ---

@pytest.mark.parametrize("points, whole", [([80, 75], True), ([61, 75], False)])
def test_box_score_points_must_reach_the_final_score(monkeypatch, points, whole):
    from ingestion import history_load
    monkeypatch.setattr(euroleague, "fetch_json",
                        lambda *a, **k: {"Stats": [{"totr": {"Points": p}} for p in points]})
    game = {"local": {"score": 80}, "road": {"score": 75}}
    if whole:
        history_load._check_whole_game("E", 2016, 1, game)
    else:
        with pytest.raises(ValueError):
            history_load._check_whole_game("E", 2016, 1, game)


# --- Lookup of the stored stats ---

def test_stored_stats_by_kind(tmp_path, monkeypatch):
    from analysis import stat_query
    monkeypatch.setattr(db, "DATABASE_FILE", tmp_path / "t.db")
    create_tables()
    with db.get_connection() as conn:
        with pytest.raises(ValueError):
            stat_query.stored_stats(conn, "euroleague", "coach")


def test_two_players_of_one_game_are_never_joined(tmp_path, monkeypatch):
    """Twins: the same birth date, club and surname."""
    from ingestion import history_load
    monkeypatch.setattr(db, "DATABASE_FILE", tmp_path / "t.db")
    create_tables()
    with db.get_connection() as conn:
        ids = {}
        for name, source in (("Angelos Lagios", "euroleague"), ("Antonis Lagios", "esake"), ("Aggelos Lagios", "esake")):
            ids[name] = conn.execute("INSERT INTO players (name, source, source_player_id) VALUES (?, ?, ?)",
                                     (name, source, name)).lastrowid
        conn.commit()
        conn.execute("PRAGMA foreign_keys = OFF")  # the games themselves don't matter here
        conn.executemany("INSERT INTO game_appearances (game_id, player_id, team_id) VALUES (?, ?, 1)",
                         [(1, ids["Angelos Lagios"]), (1, ids["Antonis Lagios"]), (2, ids["Aggelos Lagios"])])
        conn.commit()
        links = [{"greek_id": ids[n], "european_id": ids["Angelos Lagios"]} for n in ("Antonis Lagios", "Aggelos Lagios")]
        monkeypatch.setattr(history_load.match_players, "match", lambda _: (links, []))
        assert history_load.fold_matched_players(conn) == ([links[1]], [links[0]])
        assert conn.execute("SELECT COUNT(*) FROM players").fetchone()[0] == 2


def test_a_shared_name_means_the_recent_player(tmp_path, monkeypatch):
    from database.aliases import resolve_player
    monkeypatch.setattr(db, "DATABASE_FILE", tmp_path / "t.db")
    create_tables()

    def play(number, season, *names):
        players = [{"name": n, "source_player_id": n} for n in names]
        save_game_bundle({
            "source": "euroleague", "source_game_id": f"G{number}", "season": {"name": season},
            "competition": {"name": "Euroleague", "source_competition_id": "E"},
            "start_time": f"{season[:4]}-10-20T18:00:00Z", "home_score": 80, "away_score": 70,
            "home_team": {"name": "Home", "source_team_id": "H"}, "away_team": {"name": "Away", "source_team_id": "A"},
            "appearances": [{"team": "home", "player": p} for p in players], "stats": []})
    play(1, "2010-11", "Edgar Dorsey", "Joey Dorsey", "Jaycee Carroll", "Matt Carroll")
    for number, season in enumerate(("2024-25", "2025-26", "2026-27"), start=2):
        play(number, season, "Tyler Dorsey", "Nikos Zisis")
    assert resolve_player("Dorsey").name == "Tyler Dorsey"
    assert resolve_player("Joey Dorsey").name == "Joey Dorsey"
    assert resolve_player("Carroll").status == "ambiguous"  # neither is recent: ask which one
