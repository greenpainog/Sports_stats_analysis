"""What a page asks for when it's opened: the NBA's injury report and the bookmakers' lines on its players.

No request is made: PropLine's answers are written here in its shape, and the odds file is a temporary one.
"""
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

import database.db as db
from analysis import odds
from analysis.cache import database_version
from analysis.injuries import team_injuries
from analysis.injury_report import team_report
from api.main import app
from ingestion import nba_injuries, propline
from tests.test_nba_projections import league  # noqa: F401  (the fixture)

NOW = datetime(2025, 4, 7, 12, tzinfo=timezone.utc)


def _line(name="Ace Strong", status="Out", official=None, game=None, team="Strong", **more):
    return {"player_name": name, "espn_athlete_id": name, "team": team, "team_abbr": "", "position": "G", "status": status,
            "injury_type": "Ankle", "side": "Left", "detail": None, "expected_return": None, "official_status": official,
            "official_reason": None, "official_game_at": game} | more


@pytest.mark.parametrize("status, official, game, ours", [
    ("Day-To-Day", "Out", "2025-04-08T00:00:00Z", "out"),  # official, for a game still to come
    ("Day-To-Day", "Out", "2025-04-06T00:00:00Z", "questionable"),  # that game is over: ESPN's
    ("Out", "Probable", "2025-04-08T00:00:00Z", "probable"),
    ("Out", None, None, "out"), ("Suspended", None, None, "listed"),
])
def test_the_official_status_counts_until_its_game(status, official, game, ours):
    assert nba_injuries.status_of(_line(status=status, official=official, game=game), "2025-04-07T12:00:00Z")[0] == ours


def test_the_reason_and_the_return():
    now = "2025-04-07T12:00:00Z"
    sprain = _line(official_reason="Injury/Illness - Left Ankle Sprain", expected_return="2025-04-20")
    assert nba_injuries.comment_of(sprain, now) == "Left Ankle Sprain; expected back 20 Apr 2025"
    assert nba_injuries.comment_of(sprain, "2025-05-01T00:00:00Z") == "Left Ankle Sprain"  # that date is past
    assert nba_injuries.comment_of(_line(), now) == "Left Ankle"


def _coming_game():
    """A game to come between Strong and Lower."""
    start = (datetime.now(timezone.utc) + timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.get_connection("nba") as conn:
        season, home, away = conn.execute(
            "SELECT season_id, home_team_id, away_team_id FROM games WHERE source_game_id = 'P90'").fetchone()
        conn.execute("""INSERT INTO fixtures (source, source_game_id, season_id, start_time, time_confirmed, home_team_id,
                                              away_team_id) VALUES ('test', 'NEXT', ?, ?, 1, ?, ?)""",
                     (season, start, home, away))
    return start


def _answers(monkeypatch, answer):
    """PropLine answers this to every request; the list of the addresses asked."""
    asked = []

    def get(url, **_):
        asked.append(url)
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(200, text=json.dumps(answer))
    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(nba_injuries, "api_key", lambda **_: "secret")
    monkeypatch.setattr(propline, "api_key", lambda **_: "secret")
    monkeypatch.setattr(nba_injuries, "_failed_at", None)
    monkeypatch.setattr(propline, "_failed_at", {})
    return asked


def test_opening_a_coming_game_asks_once_and_the_missing_player_counts(league, monkeypatch):  # noqa: F811
    _coming_game()
    asked = _answers(monkeypatch, {"players": [_line(), _line("Nobody Yet", espn_athlete_id=None),
                                               _line("Bo Strong", "Day-To-Day"), _line("Lost", team="Nowhere")]})
    client = TestClient(app)
    assert client.get("/previews/nba/P90/players").status_code == 200 and asked == []  # already played
    body = client.get("/previews/nba/NEXT/players").json()
    assert [(m["player"]["name"], m["status"]) for m in body["away"]["missing"]] == [("Ace Strong", "out")]
    assert "Ace Strong" not in [r["player"]["name"] for r in body["away"]["players"]]
    assert "the NBA's injury report and ESPN" in " ".join(body["method"]) and "Basketnews" not in " ".join(body["method"])
    with db.get_connection("nba") as conn:  # the preview page reads these
        team_id = conn.execute("SELECT id FROM teams WHERE name = 'Strong'").fetchone()[0]
        assert [(i.name, i.status, i.note) for i in team_injuries(conn, team_id)] == [
            ("Ace Strong", "out", "Left Ankle"), ("Bo Strong", "questionable", "Left Ankle")]
        assert [line.name for line in team_report(conn, team_id, "2025") if line.player_id is None] == ["Nobody Yet"]
    assert len(asked) == 1  # the stored report is fresh


def test_a_new_report_doesnt_throw_away_the_models(league, monkeypatch):  # noqa: F811
    nba_injuries.last_report()  # the tables exist
    _answers(monkeypatch, {"players": [_line()]})
    before = database_version()
    nba_injuries.refresh(NOW)
    assert nba_injuries.last_report() and database_version() == before
    with db.get_connection("nba") as conn:
        conn.execute("UPDATE games SET home_score = home_score + 1")
    assert database_version() != before  # a game changed: everything is made again


def test_a_failed_or_empty_report_keeps_the_last_one(league, monkeypatch):  # noqa: F811
    nba_injuries.store([_line()], "2025-04-07T06:00:00Z")
    asked = _answers(monkeypatch, {"players": []})
    nba_injuries.refresh(NOW)
    nba_injuries.refresh(NOW + timedelta(minutes=1))  # not again so soon
    assert len(asked) == 1 and nba_injuries.last_report() == "2025-04-07T06:00:00Z"


def _event(start, player="Ace Strong"):
    outcomes = [{"name": side, "description": player, "price": price, "point": 20.5}
                for side, price in (("Over", -118), ("Under", 105))]
    return {"home_team": "Lower", "away_team": "Strong", "commence_time": start, "bookmakers": [
        {"key": "stoiximan", "title": "Stoiximan", "markets": [
            {"key": "player_points", "line_type": "main", "period": None, "outcomes": outcomes}]}]}


@pytest.fixture
def files(tmp_path, monkeypatch):
    monkeypatch.setattr(odds, "ODDS_DB", tmp_path / "odds.db")
    monkeypatch.setattr(propline, "RAW_DIR", tmp_path / "propline")
    monkeypatch.setattr(propline, "ROSTER_DAYS", 100000)  # the made-up season is years old


def test_player_lines_are_asked_for_when_the_page_is(league, files, monkeypatch):  # noqa: F811
    asked = _answers(monkeypatch, [_event(_coming_game())])
    client = TestClient(app)
    first = client.get("/previews/nba/NEXT/player-odds").json()
    assert first["status"] == "fetched" and [(x["market"], x["bookmaker"], x["line"], x["over_price"], x["under_price"])
                                             for x in first["lines"]] == [("points", "Stoiximan", 20.5, 1.85, 2.05)]
    again = client.get("/previews/nba/NEXT/player-odds").json()
    assert again["status"] == "fresh" and again["lines"] == first["lines"] and len(asked) == 1
    assert "basketball_nba" in asked[0]
    assert client.get("/previews/nba/P90/player-odds").json()["status"] == "closed" and len(asked) == 1
    assert client.get("/previews/greek_league/P90/player-odds").json()["available"] is False


def test_an_unanswered_request_leaves_the_page_without_lines(league, files, monkeypatch):  # noqa: F811
    _coming_game()
    asked = _answers(monkeypatch, httpx.ReadTimeout("slow"))
    body = TestClient(app).get("/previews/nba/NEXT/player-odds").json()
    assert (body["status"], body["lines"]) == ("failed", []) and len(asked) == 1


def test_the_public_site_never_asks_or_shows(league, files, monkeypatch):  # noqa: F811
    asked = _answers(monkeypatch, [_event(_coming_game())])
    monkeypatch.setenv("SPORTS_API_KEY", "site")
    assert TestClient(app).get("/previews/nba/NEXT/player-odds").json() == {
        "available": False, "status": None, "fetched_at": None, "lines": []}
    assert asked == []
