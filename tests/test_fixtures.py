"""Scores calendar: fixtures from the schedules, the games list and the /games endpoint.

No requests are made: round pages are small hand-made copies of esake's layout,
and the Euroleague game list is a fake.
"""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

import database.db as db
from analysis.schedule import games_between, season_games, season_names
from analysis.stat_query import QueryError
from api.main import app
from database.repositories import save_game_bundle
from ingestion import azure_upload, esake, euroleague, fixtures
from tests.test_stat_query import _game, build_test_league

PAOK, PROMITHEAS, DOXA = "0000000C", "2A25C696", "3CA10C07"  # esake team ids (esake.TEAMS)


def _block(idgame, round_number, when, home, away, score=None, venue="TEST ARENA"):
    """One game as esake's round pages show it (only the parts the parser reads)."""
    result = f"{score[0]}&nbsp;-&nbsp;{score[1]}" if score else "&nbsp;-&nbsp;"
    return f"""<div class="esake-program-game">
<h5>{round_number:02d}η Αγωνιστική</h5>
<div class="esake-program-game-info one-col"><img src="/skn/clock.svg" class="mr-xs">{when}</div>
<div class="esake-program-game-info one-col"><img src="/skn/pointer.svg" class="mr-xs">{venue}</div>
<a href="/el/action/EsakegameView?idgame={idgame}&mode=3">stats</a>
<div><span>HOME</span><img src="/dat/esaketeam/{home}/photo_new_1.png"></div>
<div><span>{result}</span></div>
<div><img src="/dat/esaketeam/{away}/photo_new_2.png"><span>AWAY</span></div>
</div>"""


def _page(*blocks):
    return "<html><body>" + "".join(blocks) + "</body></html>"


@pytest.fixture
def league(tmp_path):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path / "league.db")
    build_test_league()
    yield tmp_path
    db.DATABASE_FILE = original


# --- esake round pages ---------------------------------------------------------

def test_program_games_reads_timed_date_only_and_played_games():
    html = _page(
        _block("AAA1", 9, "Σαβ 5 Δεκ - 16:00", PAOK, PROMITHEAS, venue="PAOK  SPORTS ARENA"),
        _block("AAA2", 20, "Σαβ 6 Μαρτ", PROMITHEAS, DOXA),
        _block("AAA3", 7, "Σαβ 14 Νοε - 17:00", DOXA, PAOK, score=(73, 77)))
    timed, date_only, played = esake.program_games(html, "2026-27")
    assert timed == {"idgame": "AAA1", "round_number": 9, "start_time": "2026-12-05T14:00:00Z",
                     "time_confirmed": True, "venue": "PAOK SPORTS ARENA", "home_id": PAOK,
                     "away_id": PROMITHEAS, "score": None}
    # Only the day is known: noon in Athens (UTC+2 in winter), flagged as not confirmed.
    assert (date_only["start_time"], date_only["time_confirmed"]) == ("2027-03-06T10:00:00Z", False)
    assert played["score"] == (73, 77)


def test_program_games_on_an_empty_page():
    assert esake.program_games("<html>no games</html>", "2026-27") == []


# --- Greek fixtures ----------------------------------------------------------------

def _save_greek_game(idgame, day):
    team = lambda esake_id: {"name": esake.TEAMS[esake_id][0], "source_team_id": esake_id}
    save_game_bundle({
        "source": esake.SOURCE, "source_game_id": idgame, "competition": esake.COMPETITION,
        "season": {"name": "2026-27"}, "home_team": team(PAOK), "away_team": team(DOXA),
        "start_time": f"{day}T17:00:00Z", "home_score": 80, "away_score": 70,
        "phase": "regular_season", "is_neutral_venue": False, "stats": []})


@pytest.fixture
def greek_rounds(league, monkeypatch):
    """Round 1: a loaded game, an upcoming one, one with an unknown team. Round 2: date only."""
    _save_greek_game("PLAYED1", "2026-11-28")
    pages = {
        1: _page(_block("PLAYED1", 1, "Σαβ 28 Νοε - 19:00", PAOK, DOXA, score=(80, 70)),
                 _block("NEXT1", 1, "Σαβ 5 Δεκ - 16:00", PROMITHEAS, PAOK),
                 _block("ODD1", 1, "Σαβ 5 Δεκ - 18:00", "FFFFFFFF", PAOK)),
        2: _page(_block("LATER2", 2, "Σαβ 6 Μαρτ", DOXA, PROMITHEAS)),
    }
    asked = {}
    monkeypatch.setattr(esake, "RAW_DIR", league)
    for series, html in pages.items():
        (league / f"results_{esake.CHAMPIONSHIPS['2026-27']}_r{series:02d}.html").write_text(html, encoding="utf-8")

    def fake_round_page(championship, series, download=True, playoffs=False, max_age_hours=None):
        asked[series] = max_age_hours
        return pages.get(series, "<html></html>")

    monkeypatch.setattr(esake, "_round_page", fake_round_page)
    return asked


NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def test_greek_fixtures_skip_loaded_games_and_note_unknown_teams(greek_rounds):
    conn = db.get_connection()
    try:
        saved, notes = fixtures.greek_fixtures(conn, "2026-27", download=False, now=NOW)
        again, _ = fixtures.greek_fixtures(conn, "2026-27", download=False, now=NOW)  # replaces, never doubles
        rows = conn.execute("SELECT source_game_id, start_time, time_confirmed, round_number, venue "
                            "FROM fixtures ORDER BY start_time").fetchall()
    finally:
        conn.close()
    assert (saved, again) == (2, 2)
    assert rows == [("NEXT1", "2026-12-05T14:00:00Z", 1, 1, "TEST ARENA"),
                    ("LATER2", "2027-03-06T10:00:00Z", 0, 2, "TEST ARENA")]
    assert len(notes) == 1 and "ODD1" in notes[0] and "FFFFFFFF" in notes[0]


def test_only_rounds_starting_within_a_week_are_refreshed(greek_rounds):
    conn = db.get_connection()
    try:
        fixtures.greek_fixtures(conn, "2026-27", download=False, now=NOW)
    finally:
        conn.close()
    # Round 1 has games on 5 Dec (4 days away): re-read daily. Round 2 is in March: kept.
    # Round 3 has no saved page yet: downloaded once (no age limit).
    assert greek_rounds == {1: fixtures.REFRESH_EVERY_HOURS, 2: None, 3: None}


def test_no_greek_season_yet(league):
    conn = db.get_connection()
    try:
        assert fixtures.greek_fixtures(conn, "2026-27", download=False)[0] == 0
    finally:
        conn.close()


# --- Euroleague fixtures -------------------------------------------------------------

def _schedule_game(code, utc, phase="RS", home="HOM", away="ROD", virtual=False, hour_confirmed=True):
    return {"gameCode": code, "round": 15, "utcDate": utc, "phaseType": {"code": phase},
            "local": {"club": {"name": f"Club {home}", "code": home, "isVirtual": virtual}},
            "road": {"club": {"name": f"Club {away}", "code": away}},
            "venue": {"name": "Big Arena"}, "confirmedDate": True, "confirmedHour": hour_confirmed}


def test_euroleague_fixtures(league, monkeypatch):
    loaded = _game(8, "2024-12-02", "ALP", "BET", 80, 70)
    loaded.update(source="euroleague", source_game_id="E2024-136")
    save_game_bundle(loaded)
    games = {136: _schedule_game(136, "2024-12-02T19:00:00Z"),               # already loaded
             137: _schedule_game(137, "2024-12-03T19:00:00Z", hour_confirmed=False),
             138: _schedule_game(138, "2025-04-20T19:00:00Z", virtual=True),  # playoff slot, no teams yet
             139: _schedule_game(139, "2024-12-04T19:00:00Z", phase="ZZ")}    # unknown phase
    monkeypatch.setattr(euroleague, "fetch_season_games", lambda *a, **k: games)
    conn = db.get_connection()
    try:
        saved, notes = fixtures.euroleague_fixtures(conn, "E", 2024, download=False)
        row = conn.execute("SELECT f.source_game_id, f.start_time, f.time_confirmed, f.phase, f.venue, t.name "
                           "FROM fixtures f JOIN teams t ON t.id = f.home_team_id").fetchall()
    finally:
        conn.close()
    assert saved == 1
    assert row == [("E2024-137", "2024-12-03T19:00:00Z", 0, "regular_season", "Big Arena", "Club HOM")]
    assert any("E2024-138" in n for n in notes) and any("ZZ" in n for n in notes)


def test_euroleague_fixtures_without_the_season(league):
    conn = db.get_connection()
    try:
        saved, notes = fixtures.euroleague_fixtures(conn, "U", 2024, download=False)
    finally:
        conn.close()
    assert saved == 0 and "no EuroCup 2024 season" in notes[0]


# --- games_between -----------------------------------------------------------------------

def _add_fixture(source, source_game_id, start, home="ALP", away="GAM", confirmed=1):
    conn = db.get_connection()
    try:
        with conn:
            season = conn.execute("SELECT id FROM seasons WHERE name = '2024-25'").fetchone()[0]
            team = lambda code: conn.execute("SELECT id FROM teams WHERE source_team_id = ?", (code,)).fetchone()[0]
            conn.execute("""INSERT INTO fixtures (season_id, source, source_game_id, start_time, home_team_id,
                            away_team_id, round_number, phase, venue, time_confirmed)
                            VALUES (?, ?, ?, ?, ?, ?, 9, 'regular_season', 'Hall', ?)""",
                         (season, source, source_game_id, start, team(home), team(away), confirmed))
    finally:
        conn.close()


def test_played_and_scheduled_games_together_without_doubles(league):
    _add_fixture("test", "g2", "2024-10-08T19:00:00Z")   # already played: shown once, as final
    _add_fixture("test", "g9", "2024-10-30T19:00:00Z", confirmed=0)
    found = games_between("2024-10-07T00:00:00Z", "2024-11-01T00:00:00Z",
                          now=datetime(2024, 10, 29, tzinfo=timezone.utc))
    assert [g.source_game_id for g in found] == ["g2", "g3", "g4", "g7", "g5", "g9"]
    g2, upcoming = found[0], found[-1]
    assert (g2.status, g2.game_id is not None, g2.home_team, g2.home_score, g2.away_score) == \
        ("final", True, "Alpha", 70, 75)
    assert (upcoming.status, upcoming.game_id, upcoming.home_score, upcoming.time_confirmed,
            upcoming.venue, upcoming.competition) == ("scheduled", None, None, False, "Hall", "euroleague")


@pytest.mark.parametrize("now, status", [
    (datetime(2024, 10, 30, 18, tzinfo=timezone.utc), "scheduled"),
    (datetime(2024, 10, 30, 21, tzinfo=timezone.utc), "in_progress"),       # 2 hours after tip-off
    (datetime(2024, 10, 31, 9, tzinfo=timezone.utc), "awaiting_result"),    # over, not loaded yet
])
def test_status_of_an_unplayed_game(league, now, status):
    _add_fixture("test", "g9", "2024-10-30T19:00:00Z")
    (game,) = games_between("2024-10-30T00:00:00Z", "2024-10-31T00:00:00Z", now=now)
    assert game.status == status


def test_competition_filter_and_offsets(league):
    assert games_between("2024-10-01T00:00:00+03:00", "2024-11-01T00:00:00", "eurocup") == []
    # 2024-10-02T00:00+03:00 is 1 Oct 21:00 UTC, after g1's 19:00 tip-off.
    assert [g.source_game_id for g in games_between("2024-10-02T00:00:00+03:00", "2024-10-09T00:00:00Z")] == ["g2"]


@pytest.mark.parametrize("start, end, competition, message", [
    ("yesterday", "2024-10-09T00:00:00Z", None, "ISO date-time"),
    ("2024-10-09T00:00:00Z", "2024-10-01T00:00:00Z", None, "after start"),
    ("2024-10-01T00:00:00Z", "2025-01-01T00:00:00Z", None, "at most 62 days"),
    ("2024-10-01T00:00:00Z", "2024-10-09T00:00:00Z", "nfl", "competition must be"),
])
def test_bad_ranges_are_refused(league, start, end, competition, message):
    with pytest.raises(QueryError, match=message):
        games_between(start, end, competition)


# --- a league's seasons -----------------------------------------------------------------

def _add_season(name):
    conn = db.get_connection()
    try:
        with conn:
            conn.execute("INSERT INTO seasons (competition_id, name) SELECT id, ? FROM competitions "
                         "WHERE source_competition_id = 'E'", (name,))
            return conn.execute("SELECT id FROM seasons WHERE name = ?", (name,)).fetchone()[0]
    finally:
        conn.close()


def test_a_whole_season_with_its_games_to_come(league):
    _add_fixture("test", "g2", "2024-10-08T19:00:00Z")   # already played: shown once
    _add_fixture("test", "g9", "2025-04-30T19:00:00Z")   # far more than 62 days after the first game
    season, games = season_games("euroleague", "2024-25", now=datetime(2024, 12, 1, tzinfo=timezone.utc))
    ids = [g.source_game_id for g in games]
    assert season == "2024-25" and ids[0] == "g1" and ids[-1] == "g9" and ids.count("g2") == 1
    assert {g.competition for g in games} == {"euroleague"}
    assert [g.status for g in games if g.source_game_id in ("g1", "g9")] == ["final", "scheduled"]
    assert [g.source_game_id for g in season_games("euroleague", "2025-26")[1]] == ["g6"]
    assert season_games("euroleague", "1999-00") == ("1999-00", [])


def test_the_season_opened_first_is_the_newest_with_a_played_game(league):
    _add_season("2023-24")  # nothing in it: not listed
    coming = _add_season("2026-27")
    conn = db.get_connection()
    try:
        with conn:  # next season's schedule is out, but no game is played yet
            conn.execute("""INSERT INTO fixtures (season_id, source, source_game_id, start_time, home_team_id,
                            away_team_id, round_number, phase, venue, time_confirmed)
                            SELECT ?, 'test', 'n1', '2026-10-01T19:00:00Z', MIN(id), MAX(id), 1, 'regular_season',
                                   'Hall', 1 FROM teams""", (coming,))
    finally:
        conn.close()
    assert season_names("euroleague") == (["2026-27", "2025-26", "2024-25"], "2025-26")
    assert season_games("euroleague")[0] == "2025-26"
    with pytest.raises(QueryError, match="competition must be"):
        season_names("nfl")


def test_season_endpoints(league):
    client = TestClient(app)
    assert client.get("/seasons", params={"competition": "euroleague"}).json() == \
        {"competition": "euroleague", "seasons": ["2025-26", "2024-25"], "latest": "2025-26"}
    assert client.get("/seasons", params={"competition": "nfl"}).status_code == 422
    latest = client.get("/games", params={"competition": "euroleague", "season": "latest"}).json()
    named = client.get("/games", params={"competition": "euroleague", "season": "2025-26"}).json()
    assert latest == named and (latest["season"], latest["start"]) == ("2025-26", None) and latest["games"]
    assert client.get("/games", params={"season": "2024-25"}).status_code == 400  # which league?
    assert client.get("/games", params={"competition": "euroleague", "season": "2024"}).status_code == 422


# --- /games endpoint --------------------------------------------------------------------

def test_games_endpoint(league):
    _add_fixture("test", "g9", "2099-10-30T19:00:00Z")
    client = TestClient(app)
    body = client.get("/games", params={"start": "2024-10-01T00:00:00Z", "end": "2024-10-09T00:00:00Z"}).json()
    assert [g["source_game_id"] for g in body["games"]] == ["g1", "g2"]
    g1 = body["games"][0]
    assert (g1["home"]["name"], g1["away"]["name"], g1["home_score"], g1["status"]) == ("Beta", "Gamma", 80, "final")
    assert isinstance(g1["home"]["id"], int) and g1["game_id"] is not None
    upcoming = client.get("/games", params={"start": "2099-10-01T00:00:00Z", "end": "2099-11-01T00:00:00Z",
                                            "competition": "euroleague"}).json()
    assert [(g["source_game_id"], g["status"], g["home_score"]) for g in upcoming["games"]] == [("g9", "scheduled", None)]


def test_games_endpoint_errors(league):
    client = TestClient(app)
    bad = client.get("/games", params={"start": "2024-10-09T00:00:00Z", "end": "2024-10-01T00:00:00Z"})
    assert bad.status_code == 400 and "after start" in bad.json()["detail"]
    assert client.get("/games", params={"start": "2024-10-01T00:00:00Z", "end": "2024-10-09T00:00:00Z",
                                        "competition": "nfl"}).status_code == 422
    assert client.get("/games", params={"start": "2024-10-01T00:00:00Z"}).status_code == 400  # no end


# --- Azure upload -------------------------------------------------------------------------

def test_a_moved_game_changes_the_upload_fingerprint(league):
    _add_fixture("test", "g9", "2024-10-30T19:00:00Z")
    before = azure_upload.data_fingerprint()
    conn = db.get_connection()
    try:
        with conn:
            conn.execute("UPDATE fixtures SET start_time = '2024-10-31T19:00:00Z'")
    finally:
        conn.close()
    after = azure_upload.data_fingerprint()
    assert before["fixtures"] != after["fixtures"]
    assert {k: v for k, v in before.items() if k != "fixtures"} == {k: v for k, v in after.items() if k != "fixtures"}
