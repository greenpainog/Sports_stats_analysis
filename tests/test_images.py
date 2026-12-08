"""Links to team logos and player photos: ingestion/images.py fills them, the API returns them.

Two hand-made Euroleague seasons (2025-26 and 2026-27) with saved game lists and
people lists in a temporary data/raw, and one saved esake page, so no request is
ever made.
"""
import json

import pytest
from fastapi.testclient import TestClient

import database.db as db
from analysis.images import pictures
from api.main import app
from database.repositories import link_source_id, save_game_bundle
from database.schema import create_tables
from ingestion import esake, euroleague, images

ALPHA = {"name": "Alpha", "source_team_id": "ALP"}
BETA = {"name": "Beta", "source_team_id": "BET"}
CREST = "https://crests.example/{}.png"
SHOT = "https://shots.example/{}.png"


def _game(season, code):
    return {
        "source": "euroleague", "source_game_id": f"E{season[:4]}-{code}",
        "competition": {"name": "EuroLeague", "source_competition_id": "E"}, "season": {"name": season},
        "home_team": ALPHA, "away_team": BETA, "start_time": f"{season[:4]}-10-01T19:00:00Z",
        "home_score": 80, "away_score": 70,
        "appearances": [{"team": "home", "player": {"name": "Old Timer", "source_player_id": "P000001"}},
                        {"team": "away", "player": {"name": "New Face", "source_player_id": "P000002"}}],
        "stats": [{"entity_type": "player", "team": "home", "stat_name": "points", "stat_value": 80,
                   "player": {"name": "Old Timer", "source_player_id": "P000001"}}],
    }


def _season_list(raw, year, crest_version):
    clubs = [{"code": code, "images": {"crest": CREST.format(f"{code}-{crest_version}")}} for code in ("ALP", "BET")]
    (raw / f"games_E{year}.json").write_text(json.dumps(
        {"data": [{"gameCode": 1, "local": {"club": clubs[0]}, "road": {"club": clubs[1]}}], "total": 1}))


def _person(code, kind="J", images_=None):
    return {"person": {"code": code}, "type": kind, "images": images_ or {}}


@pytest.fixture
def league(tmp_path, monkeypatch):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path / "league.db")
    create_tables()
    game_id = save_game_bundle(_game("2025-26", 1))
    save_game_bundle(_game("2026-27", 1))

    raw = tmp_path / "euroleague"
    raw.mkdir()
    monkeypatch.setattr(euroleague, "RAW_DIR", raw)
    _season_list(raw, 2025, "old")
    _season_list(raw, 2026, "new")
    # 2025-26: one page. Old Timer has an action shot only; a coach's photo is ignored.
    (raw / "people_E2025.json").write_text(json.dumps({"total": 2, "data": [
        _person("000001", images_={"action": SHOT.format("old-action")}),
        _person("000099", kind="E", images_={"headshot": SHOT.format("coach")})]}))
    # 2026-27: two pages; the newer headshot replaces the older picture.
    (raw / "people_E2026.json").write_text(json.dumps({"total": 2, "data": [
        _person("000001", images_={"headshot": SHOT.format("old-2026")})]}))
    (raw / "people_E2026_offset1.json").write_text(json.dumps({"total": 2, "data": [
        _person("2", images_={"headshot": SHOT.format("new-2026")})]}))

    # esake: Alpha is linked to its Euroleague row; Gamma and one Greek player are esake-only.
    conn = db.get_connection()
    with conn:
        alpha = conn.execute("SELECT id FROM teams WHERE source_team_id = 'ALP'").fetchone()[0]
        old_timer = conn.execute("SELECT id FROM players WHERE source_player_id = 'P000001'").fetchone()[0]
        link_source_id(conn.cursor(), "team", "esake", "0000000A", alpha, "manual")
        link_source_id(conn.cursor(), "player", "esake", "AAAA0001", old_timer, "manual")
        conn.execute("INSERT INTO teams (name, source, source_team_id) VALUES ('Gamma', 'esake', '0000000B')")
        conn.execute("INSERT INTO players (name, source, source_player_id) VALUES ('Greek Star', 'esake', 'BBBB0002')")
    conn.close()
    esake_raw = tmp_path / "esake"
    esake_raw.mkdir()
    monkeypatch.setattr(esake, "RAW_DIR", esake_raw)
    (esake_raw / "game_X_mode3.html").write_text(
        "<div style=\"background:url('/dat/esaketeam/0000000A/photo_new_AAA.png')\"></div>"
        "<div style=\"background:url('/dat/esaketeam/0000000B/photo_new_BBB.png')\"></div>"
        '<img src="/dat/esakeplayer/AAAA0001/photo_new_C1.png"><img src="/dat/esakeplayer/BBBB0002/photo_new_C2.png">',
        encoding="utf-8")
    yield game_id
    db.DATABASE_FILE = original


def _saved(table, column):
    conn = db.get_connection()
    try:
        return dict(conn.execute(f"SELECT name, {column} FROM {table}").fetchall())
    finally:
        conn.close()


def test_people_lists_are_read_page_by_page(league):
    assert [p["person"]["code"] for p in images.people("E", 2026, download=False)] == ["000001", "2"]


def test_logos_and_photos_newest_season_first_then_esake(league):
    conn = db.get_connection()
    try:
        assert images.fill_pictures(conn) == (3, 3)
    finally:
        conn.close()
    assert _saved("teams", "logo_url") == {
        "Alpha": CREST.format("ALP-new"), "Beta": CREST.format("BET-new"),
        "Gamma": "https://www.esake.gr/dat/esaketeam/0000000B/photo_new_BBB.png"}
    assert _saved("players", "photo_url") == {
        "Old Timer": SHOT.format("old-2026"),  # linked: keeps the Euroleague picture over esake's
        "New Face": SHOT.format("new-2026"),
        "Greek Star": "https://www.esake.gr/dat/esakeplayer/BBBB0002/photo_new_C2.png"}


def test_nothing_saved_means_no_pictures(league, monkeypatch, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setattr(euroleague, "RAW_DIR", empty)
    monkeypatch.setattr(esake, "RAW_DIR", empty)
    conn = db.get_connection()
    try:
        assert images.fill_pictures(conn) == (0, 0)  # download=False never makes a request
    finally:
        conn.close()


def test_the_api_returns_the_addresses(league):
    conn = db.get_connection()
    try:
        images.fill_pictures(conn)
    finally:
        conn.close()
    found = pictures(team_ids=[1, 2, None, 999], player_ids=[1])
    assert found.teams.keys() == {1, 2} and found.player(1) == SHOT.format("old-2026") and found.team(999) is None

    body = TestClient(app).get(f"/games/{league}/boxscore").json()
    assert body["home"]["team"]["image"] == CREST.format("ALP-new")
    assert body["home"]["players"][0]["player"]["image"] == SHOT.format("old-2026")


def test_a_database_without_the_columns_gives_no_pictures(tmp_path):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path / "old.db")
    try:
        conn = db.get_connection()
        conn.execute("CREATE TABLE teams (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("CREATE TABLE players (id INTEGER PRIMARY KEY, name TEXT)")
        conn.close()
        found = pictures(team_ids=[1], player_ids=[1])
        assert (found.teams, found.players) == ({}, {})
    finally:
        db.DATABASE_FILE = original
