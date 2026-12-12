"""Basketnews injury reports (analysis/injuries.py, POST /injuries, DELETE /injuries/teams/{id}).

Hand-made Euroleague: Alpha (Ace Hunter, Cal Rivers) beat Beta (Bo Hunter) in
2026-27; Dan Old played for Beta in 2025-26. Eli Grey plays only in the Greek
league, so a Euroleague report can't find him. Alpha hosts Beta on 20 December
(fixture E2026-9), for the preview.
"""
import pytest
from fastapi.testclient import TestClient

import database.db as db
from analysis.game_preview import game_preview
from analysis.injuries import clear_team, store_report, status_of
from analysis.stat_query import QueryError
from api.main import app
from database.repositories import save_game_bundle
from database.schema import create_tables

NOW = "2026-12-12T10:00:00Z"
URL = "https://basketnews.com/news-212393-euroleague-injury-report-updated.html"
LEAGUES = {"E": {"name": "EuroLeague", "source_competition_id": "E"},
           "GBL": {"name": "Greek Basket League", "source_competition_id": "GBL"}}
ACE = {"name": "Ace Hunter", "source_player_id": "P000001"}
CAL = {"name": "Cal Rivers", "source_player_id": "P000002"}
BO = {"name": "Bo Hunter", "source_player_id": "P000003"}
DAN = {"name": "Dan Old", "source_player_id": "P000004"}
ELI = {"name": "Eli Grey", "source_player_id": "P000005"}


def _game(code, day, home, away, players, league="E", season="2026-27"):
    """players: [(side, player)]; every player scores 10."""
    stats = [{"entity_type": "team", "team": side, "stat_name": "points", "stat_value": points}
             for side, points in (("home", 80), ("away", 70))]
    stats += [{"entity_type": "player", "team": side, "player": player, "stat_name": "points", "stat_value": 10}
              for side, player in players]
    return {
        "source": "euroleague", "source_game_id": code, "competition": LEAGUES[league], "season": {"name": season},
        "home_team": {"name": home, "source_team_id": home.upper()},
        "away_team": {"name": away, "source_team_id": away.upper()},
        "start_time": f"{day}T19:00:00Z", "home_score": 80, "away_score": 70,
        "phase": "regular_season", "status": "finished",
        "appearances": [{"team": side, "player": player} for side, player in players],
        "stats": stats,
    }


@pytest.fixture(autouse=True)
def league(tmp_path):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path / "injuries.db")
    create_tables()
    save_game_bundle(_game("E2025-1", "2025-10-01", "Alpha", "Beta", [("away", DAN)], season="2025-26"))
    save_game_bundle(_game("E2026-1", "2026-10-01", "Alpha", "Beta",
                           [("home", ACE), ("home", CAL), ("away", BO)]))
    save_game_bundle(_game("GBL2026-1", "2026-10-04", "Gamma", "Alpha", [("home", ELI)], league="GBL"))
    conn = db.get_connection()
    team = lambda code: conn.execute("SELECT id FROM teams WHERE source_team_id = ?", (code,)).fetchone()[0]
    with conn:
        season = conn.execute("""SELECT s.id FROM seasons s JOIN competitions c ON c.id = s.competition_id
                                 WHERE c.source_competition_id = 'E' AND s.name = '2026-27'""").fetchone()[0]
        conn.execute("""INSERT INTO fixtures (season_id, source, source_game_id, start_time, home_team_id,
                        away_team_id, round_number, phase, venue, time_confirmed)
                        VALUES (?, 'euroleague', 'E2026-9', '2026-12-20T19:00:00Z', ?, ?, 9, 'regular_season',
                                'Hall', 1)""", (season, team("ALPHA"), team("BETA")))
        conn.execute("INSERT INTO team_aliases (team_id, alias, normalized) VALUES (?, 'ALP', 'alp')",
                     (team("ALPHA"),))
    ids = {name: team(name.upper()) for name in ("Alpha", "Beta", "Gamma")}
    ids.update({p["name"]: conn.execute("SELECT id FROM players WHERE source_player_id = ?",
                                        (p["source_player_id"],)).fetchone()[0] for p in (ACE, CAL, BO, DAN, ELI)})
    conn.close()
    yield ids
    db.DATABASE_FILE = original


def _stored(result):
    return {(i.name, i.status) for i in result.injuries}


@pytest.mark.parametrize("line, status", [
    ("Sasha Vezenkov (calf) - out", "out"),
    ("not available tonight", "out"),
    ("will miss 2-3 weeks", "out"),
    ("unlikely to play", "doubtful"),
    ("game-time decision", "questionable"),
    ("Day-to-day (ankle)", "questionable"),
    ("expected to play", "probable"),
    ("cleared to return", "available"),
    ("played without pain", None),  # 'without' is not 'out'
    ("knee soreness", None),
])
def test_status_words(line, status):
    from database.aliases import normalize_name
    assert status_of(normalize_name(line)) == status


def test_team_headings_surnames_and_status_headings(league):
    text = """Injury report, updated
Alpha
Hunter (ankle) - out
Cal Rivers: questionable
Beta:
Doubtful:
Hunter (back)
Dan Old - day-to-day
Eli Grey (knee) out
Some line about the weekend."""
    result = store_report("euroleague", "2026-27", text, URL, now=NOW)
    assert _stored(result) == {("Ace Hunter", "out"), ("Cal Rivers", "questionable"),
                               ("Bo Hunter", "doubtful"), ("Dan Old", "questionable")}
    assert sorted(result.team_ids) == sorted([league["Alpha"], league["Beta"]])
    assert [i.status for i in result.injuries] == ["out", "doubtful", "questionable", "questionable"]
    assert result.unmatched == ["Injury report, updated", "Eli Grey (knee) out", "Some line about the weekend."]
    ace = next(i for i in result.injuries if i.name == "Ace Hunter")
    assert (ace.team_id, ace.note, ace.reported_at) == (league["Alpha"], "Hunter (ankle) - out", NOW)


def test_shared_surname_without_a_team_is_not_guessed(league):
    result = store_report("euroleague", "2026-27", "Hunter is out\nALP: Rivers (calf)", URL, now=NOW)
    assert result.ambiguous == [("Hunter is out", ["Ace Hunter", "Bo Hunter"])]
    assert _stored(result) == {("Cal Rivers", "listed")}  # short alias at the start of the line names the team


def test_a_new_report_replaces_the_teams_it_mentions(league):
    store_report("euroleague", "2026-27", "Ace Hunter out\nBo Hunter doubtful", URL, now=NOW)
    store_report("euroleague", "2026-27", "Alpha\nCal Rivers out", URL, now=NOW)
    p = game_preview("euroleague", "E2026-9", now=NOW)
    assert [(i.name, i.status) for i in p.home.injuries] == [("Cal Rivers", "out")]  # Ace is off Alpha's list
    assert [(i.name, i.status) for i in p.away.injuries] == [("Bo Hunter", "doubtful")]  # Beta untouched
    assert clear_team(league["Beta"]) == 1
    assert game_preview("euroleague", "E2026-9", now=NOW).away.injuries == []


def test_bad_input(league):
    with pytest.raises(QueryError):
        store_report("nba", "2026-27", "x", URL)
    with pytest.raises(QueryError):
        store_report("euroleague", "2026", "x", URL)
    with pytest.raises(QueryError):
        store_report("euroleague", "2026-27", "x" * 50001, URL)


@pytest.mark.parametrize("url", [
    "http://basketnews.com/news-1.html",  # not https
    "https://basketnews.com.evil.example/news-1.html",
    "https://www.euroleaguebasketball.net/injuries",
    "",
])
def test_only_basketnews_reports(league, url):
    with pytest.raises(QueryError):
        store_report("euroleague", "2026-27", "Ace Hunter out", url)


def test_source_and_default_season(league):
    result = store_report("euroleague", None, "Ace Hunter out", "https://www.basketnews.com/news-1.html", now=NOW)
    assert [(i.name, i.source, i.source_url) for i in result.injuries] == [
        ("Ace Hunter", "basketnews", "https://www.basketnews.com/news-1.html")]  # 2026-27, the newest season


def test_endpoints(league):
    client = TestClient(app)
    body = client.post("/injuries", json={"competition": "euroleague", "source_url": URL,
                                          "text": "Beta\nHunter - questionable\nwho knows"}).json()
    assert [(i["player"]["name"], i["status"], i["team_id"]) for i in body["injuries"]] == [
        ("Bo Hunter", "questionable", league["Beta"])]
    assert body["teams"] == [{"id": league["Beta"], "name": "Beta", "image": None}]
    assert (body["ambiguous"], body["unmatched"]) == ([], ["who knows"])
    assert (body["injuries"][0]["source"], body["injuries"][0]["source_url"]) == ("Basketnews", URL)
    preview = client.get("/previews/euroleague/E2026-9").json()
    assert [(i["player"]["name"], i["source"]) for i in preview["away"]["injuries"]] == [("Bo Hunter", "Basketnews")]
    assert preview["home"]["injuries"] == []
    assert client.delete(f"/injuries/teams/{league['Beta']}").json() == {"removed": 1}
    assert client.post("/injuries", json={"competition": "euroleague", "source_url": URL, "text": ""}
                       ).status_code == 422
    assert client.post("/injuries", json={"competition": "euroleague", "text": "Ace Hunter out",
                                          "source_url": "https://example.com/x"}).status_code == 400
