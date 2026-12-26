"""NBA projections, player picks and odds: read from its own file, with its own settings, away from Europe's."""
import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

import analysis.projections as projections
import database.db as db
from analysis.market_lines import market_lines_for
from analysis.player_projections import DEFAULT_SETTINGS, NBA_SETTINGS, settings_for
from analysis.projections import LEAGUE_SETTINGS, Played, clear_cache, load_all_games, models_before
from api.main import app
from database.repositories import save_game_bundle
from database.schema import create_tables
from ingestion import daily_update, nba, nba_play_by_play, odds_api
from tests.test_market_lines import BOOKS
from tests.test_projections import _bundle, _schedule

PLAYERS = [("Ace", 36, 10), ("Bo", 30, 6), ("Cy", 24, 4)]


def _nba_bundle(i, *game):
    bundle = _bundle(i, *game)
    bundle["competition"] = nba.COMPETITION
    for side, team in (("home", bundle["home_team"]["name"]), ("away", bundle["away_team"]["name"])):
        for name, minutes, made in PLAYERS:
            player = {"name": f"{name} {team}", "source_player_id": f"{name} {team}"}
            bundle.setdefault("appearances", []).append({"team": side, "player": player})
            bundle["stats"] += [
                {"entity_type": "player", "team": side, "player": player, "stat_name": stat, "stat_value": value}
                for stat, value in (("minutes", minutes + i % 3), ("fg2_made", made + i % 2),
                                    ("fg2_attempted", 2 * made), ("points", 2 * (made + i % 2)), ("efficiency", 15))]
    return bundle


@pytest.fixture
def league(tmp_path, monkeypatch):
    main, own = str(tmp_path / "main.db"), str(tmp_path / "nba.db")
    monkeypatch.setattr(db, "DATABASE_FILE", own)
    nba.use_database(own)
    for i, game in enumerate(_schedule()):
        save_game_bundle(_nba_bundle(i, *game))
    monkeypatch.setattr(db, "NBA_DATABASE_FILE", own)
    monkeypatch.setattr(db, "DATABASE_FILE", main)
    create_tables()
    monkeypatch.setattr(projections, "MIN_RESIDUALS", 20)
    clear_cache()
    yield own
    clear_cache()


def test_the_nba_is_never_in_the_european_models(league):
    assert {c: len(games) for c, games in load_all_games().items()} == {
        "euroleague": 0, "eurocup": 0, "greek_league": 0}
    games = load_all_games("nba")
    assert list(games) == ["nba"] and len(games["nba"]) == 96
    assert all(g.home_id >= db.NBA_FIRST_ID for g in games["nba"])


def test_an_nba_projection(league):
    client = TestClient(app)
    body = client.get("/previews/nba/P90/projection").json()
    assert (body["home"]["team"]["name"], body["away"]["team"]["name"]) == ("Lower", "Strong")
    assert body["periods"][0]["margin"] < 0
    text = " ".join(body["method"] + body["context"])
    assert "36 hours" in text and "Basketnews" not in text and "every league" not in text and "(NBA)" not in text
    assert client.get("/previews/nba/NOPE/projection").status_code == 404
    assert client.get("/previews/euroleague/P90/projection").status_code == 404


def test_nba_player_picks_use_its_longer_games(league):
    body = TestClient(app).get("/previews/nba/P90/players").json()
    rows = {row["player"]["name"]: row for row in body["home"]["players"]}
    assert list(rows) == ["Ace Lower", "Bo Lower", "Cy Lower"]
    assert 34 < rows["Ace Lower"]["minutes"] <= NBA_SETTINGS.max_minutes
    assert settings_for("nba") is NBA_SETTINGS and settings_for("euroleague") is DEFAULT_SETTINGS
    assert (NBA_SETTINGS.game_minutes, DEFAULT_SETTINGS.game_minutes) == (48, 40)


def test_only_a_back_to_back_is_short_rest_in_the_nba():
    games = {"nba": [Played(i, "2026-27", f"2026-11-0{i}T00:00:00Z", home, away, False, 110, 110, 99, {})
                     for i, (home, away) in enumerate([(1, 2), (3, 4)], 1)]}
    model = models_before(games_by_competition=games)["nba"]

    def adjustment(start):  # team 3 played on 2 November
        return model.project("nba", "2026-27", 3, 1, start_time=start).form["home"].adjustment

    assert adjustment("2026-11-03T00:00:00Z") == -LEAGUE_SETTINGS["nba"].rest_penalty  # 24 hours later
    assert adjustment("2026-11-04T00:00:00Z") == 0  # 48 hours: normal in the NBA


def _event(start="2025-04-07T19:00:00Z"):
    return {"id": "x", "home_team": "Lower", "away_team": "Strong", "commence_time": start, "bookmakers": BOOKS}


def test_nba_odds_go_into_the_nba_file(league):
    with db.get_connection("nba") as conn:
        start = conn.execute("SELECT start_time FROM games WHERE source_game_id = 'P90'").fetchone()[0]
    result = odds_api.store([_event(start)], "2025-01-01T00:00:00Z", "nba")
    assert len(result.stored) == 1 and not result.skipped
    assert market_lines_for("nba", "P90").books == 3
    with db.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM market_lines").fetchone()[0] == 0
    body = TestClient(app).get("/previews/nba/P90/projection").json()
    assert body["market"]["source"] == "The Odds API"


def test_an_nba_game_must_start_within_hours_of_the_odds_time(league):
    # The same two teams can meet again the next day: a game a day off isn't the one.
    assert odds_api.MATCH_WINDOWS["nba"] < timedelta(hours=12)
    with db.get_connection("nba") as conn:
        conn.execute("DELETE FROM games WHERE source_game_id != 'P90'")
        start = conn.execute("SELECT start_time FROM games WHERE source_game_id = 'P90'").fetchone()[0]
    day_before = f"{start[:8]}{int(start[8:10]) - 1:02d}{start[10:]}"
    assert not odds_api.store([_event(day_before)], "2025-01-01T00:00:00Z", "nba").stored


def test_every_loaded_league_is_fetched_and_one_failing_leaves_the_other(league, tmp_path, monkeypatch):
    asked = []

    def fetch(key, competition):
        asked.append(competition)
        if competition == "euroleague":
            raise OSError("https://example.test/?apiKey=secret")
        path = tmp_path / "nba_20250101T000000Z.json"
        path.write_text(json.dumps([]), encoding="utf-8")
        return path, "497"

    monkeypatch.setattr(odds_api, "fetch", fetch)
    monkeypatch.setattr(odds_api, "api_key", lambda: "secret")
    monkeypatch.setattr(odds_api, "_player_lines", lambda: None)
    monkeypatch.setattr(odds_api, "_upload", lambda: 0)
    assert odds_api.main([]) == 1 and asked == ["euroleague", "nba"]
    monkeypatch.setattr(db, "NBA_DATABASE_FILE", str(tmp_path / "none.db"))
    assert odds_api._leagues() == ["euroleague"]


def test_a_saved_answers_league_is_in_its_name():
    assert odds_api.file_league("data/nba_20261227T190000Z.json") == "nba"
    with pytest.raises(ValueError):
        odds_api.file_league("props_us.json")


def test_the_daily_update_loads_the_nba_into_its_own_file(league, monkeypatch, tmp_path):
    seen = []

    def load_season(conn, year, current):
        seen.append((year, current, conn.execute("PRAGMA database_list").fetchone()[2].endswith("nba.db")))
        return 2, 5, ["2026-27 game 9: no box score in the files yet"]

    monkeypatch.setattr(nba, "load_season", load_season)
    monkeypatch.setattr(nba_play_by_play, "load_season", lambda conn, year, current: [])
    main = db.DATABASE_FILE
    assert daily_update.update_nba("2026-27") == 0
    assert seen == [(2027, True, True)] and db.DATABASE_FILE == main
    monkeypatch.setattr(db, "NBA_DATABASE_FILE", str(tmp_path / "none.db"))
    assert daily_update.update_nba("2026-27") == 0 and len(seen) == 1  # not on this PC: nothing to do
