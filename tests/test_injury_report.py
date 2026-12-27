"""The injury script's saved report (ingestion/injury_report.py) and what the preview shows of it.

The hand-made league of tests/test_injuries.py: Alpha (Ace Hunter, Cal Rivers) and Beta
(Bo Hunter) in the 2026-27 Euroleague, Alpha hosting Beta on 20 December (E2026-9).
"""
import json

import pytest
from fastapi.testclient import TestClient

import database.db as db
from api.main import app
from ingestion import injury_report
from tests.test_injuries import league  # noqa: F401 (the fixture)

SAVED = "2026-12-16T18:00:00Z"
LATER = "2099-01-01T00:00:00Z"  # still new whenever the test runs


def _entry(team, player, status, comments="", round_="Round 18", position="PG", new_until=None):
    entry = {"team": team, "position": position, "player": player, "status": status, "round": round_,
             "comments": comments, "label": "New" if new_until else "Normal"}
    if new_until:
        entry["new_until_utc"] = new_until
    return entry


REPORT = [
    _entry("Alpha", "Ace Hunter", "Out", "Right ankle injury", new_until=LATER),
    _entry("Alpha", "Mystery Kid", "Uncertain", "Not in the 12-man roster", position="SF"),
    _entry("Beta", "Rivers Hunter", "Game-time", "Illness"),  # Cal Rivers' surname, but Bo is Beta's Hunter
    _entry("Nowhere FC", "Zed Zero", "Out"),
]


def _rows(sql, *args):
    conn = db.get_connection()
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def test_the_report_is_stored_line_by_line(league):  # noqa: F811
    result = injury_report.load(REPORT, SAVED)
    assert (result.lines, result.found, result.unknown_teams) == (4, 2, ["Nowhere FC"])
    assert result.teams == sorted([league["Alpha"], league["Beta"]])
    assert result.not_found == ["Alpha: Mystery Kid"]
    assert _rows("SELECT name, player_id, status, status_text, comment FROM injury_report ORDER BY name") == [
        ("Ace Hunter", league["Ace Hunter"], "out", "Out", "Right ankle injury"),
        ("Mystery Kid", None, "questionable", "Uncertain", "Not in the 12-man roster"),
        ("Rivers Hunter", league["Bo Hunter"], "questionable", "Game-time", "Illness"),
    ]
    # What the projections read: the found players, at the report's team.
    assert sorted(_rows("SELECT player_id, team_id, status, note, reported_at FROM injuries")) == sorted([
        (league["Ace Hunter"], league["Alpha"], "out", "Right ankle injury", SAVED),
        (league["Bo Hunter"], league["Beta"], "questionable", "Illness", SAVED),
    ])


def test_a_new_report_replaces_the_old_one(league):  # noqa: F811
    injury_report.load(REPORT, SAVED)
    injury_report.load([_entry("Alpha", "Cal Rivers", "Doubtful")], "2026-12-17T09:00:00Z")
    assert _rows("SELECT name FROM injury_report") == [("Cal Rivers",)]
    assert _rows("SELECT player_id, status FROM injuries") == [(league["Cal Rivers"], "doubtful")]
    # Beta isn't on the new report: nobody is injured there now.
    assert _rows("SELECT COUNT(*) FROM injury_report WHERE team_id = ?", league["Beta"]) == [(0,)]


def test_status_words():
    assert [injury_report.our_status(s) for s in
            ("Out", "Out for season", "Doubtful", "Uncertain", "Game-time", "Expected", "Ready", "Whatever", None)] == [
        "out", "out", "doubtful", "questionable", "questionable", "probable", "available", "listed", "listed"]


def test_the_file_and_no_file(league, tmp_path):  # noqa: F811
    assert injury_report.load_file(tmp_path / "missing.json") is None
    path = tmp_path / "injuries.json"
    path.write_text(json.dumps(REPORT[:1]), encoding="utf-8")
    result = injury_report.load_file(path)
    assert result.found == 1 and result.reported_at.endswith("Z") and len(result.reported_at) == 20


def test_the_preview_shows_the_report(league):  # noqa: F811
    injury_report.load(REPORT, SAVED)
    preview = TestClient(app).get("/previews/euroleague/E2026-9").json()
    home, away = preview["home"], preview["away"]
    ace = home["injuries"][0]
    assert (ace["player"]["name"], ace["status"], ace["status_text"], ace["round"], ace["position"]) == (
        "Ace Hunter", "out", "Out", "Round 18", "PG")
    assert (ace["comment"], ace["note"], ace["new"], ace["reported_at"]) == (
        "Right ankle injury", "Right ankle injury", True, SAVED)
    assert home["report_only"] == [{"name": "Mystery Kid", "position": "SF", "status": "questionable",
                                    "status_text": "Uncertain", "round": "Round 18",
                                    "comment": "Not in the 12-man roster", "new": False}]
    assert [(i["player"]["name"], i["status_text"], i["new"]) for i in away["injuries"]] == [
        ("Bo Hunter", "Game-time", False)]
    assert away["report_only"] == []


def test_each_entry_keeps_its_league_and_page(league):  # noqa: F811
    injury_report.load(REPORT, SAVED)
    page = "https://basketnews.com/teams/1-beta/injuries.html"
    seen = []
    original = injury_report.latest_season
    injury_report.latest_season = lambda c, code: seen.append(code) or original(c, injury_report.COMPETITIONS["euroleague"])
    try:
        injury_report.load([_entry("Alpha", "Ace Hunter", "Out") | {"competition": "euroleague"},
                            _entry("Beta", "Bo Hunter", "Out") | {"competition": "greek_league", "source_url": page},
                            _entry("Beta", "New Man", "Out") | {"competition": "greek_league",
                                                               "source_url": "https://elsewhere.example/x"}], SAVED)
    finally:
        injury_report.latest_season = original
    assert seen == [injury_report.COMPETITIONS["euroleague"], injury_report.COMPETITIONS["greek_league"]]
    assert _rows("SELECT name, competition, source_url FROM injury_report ORDER BY name") == [
        ("Ace Hunter", "euroleague", injury_report.REPORT_URL), ("Bo Hunter", "greek_league", page),
        ("New Man", "greek_league", injury_report.REPORT_URL)]  # only Basketnews's own pages are linked
    assert _rows("SELECT source_url FROM injuries WHERE team_id = ?", league["Beta"]) == [(page,)]
    # The next file without the Greek League part empties it: the file is the whole report.
    injury_report.load(REPORT[:1], SAVED)
    assert _rows("SELECT DISTINCT competition FROM injury_report") == [("euroleague",)]


def test_an_unknown_league_changes_nothing(league):  # noqa: F811
    injury_report.load(REPORT, SAVED)
    with pytest.raises(ValueError, match="moon_league"):
        injury_report.load([_entry("Alpha", "Ace Hunter", "Out") | {"competition": "moon_league"}], LATER)
    assert _rows("SELECT COUNT(*) FROM injury_report WHERE reported_at = ?", SAVED) == [(3,)]
