"""A round's projections: the team stat model, its picks, the round list, and the saved player picks."""
import random
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import analysis.round_player_picks as player_module
import database.db as db
from analysis.game_player_picks import GamePlayerPicks, Pick
from analysis.player_odds import PlayerOdds
from analysis.projections import clear_cache
from analysis.round_projections import SHOWN, best, current_round, round_projections, rounds_of
from analysis.schedule import ScheduledGame
from analysis.team_stat_model import (CONFIDENCE, STATS, StatPick, StatProjection, StatSettings, TeamStatModel, picks,
                                      won)
from api.main import app
from database.repositories import save_game_bundle
from database.schema import create_tables

TEAMS = ("Alpha", "Beta", "Gamma", "Delta")


def _stats(**more):
    return {**dict.fromkeys(STATS, 10), **more}


def test_the_model_learns_what_a_team_gets_and_allows():
    model = TeamStatModel({s: StatSettings(25, 2, 2) for s in STATS})
    assert model.project("euroleague", "2026-27", 1, 2, 75) == {}  # nothing known before the first game
    for _ in range(40):  # team 1 gets 40 rebounds against anyone, everybody else 30
        model.add("euroleague", "2026-27", 1, 2, 75, _stats(rebounds=40), _stats(rebounds=30))
        model.add("euroleague", "2026-27", 3, 4, 75, _stats(rebounds=30), _stats(rebounds=30))
        model.add("euroleague", "2026-27", 4, 1, 75, _stats(rebounds=30), _stats(rebounds=40))
    p = model.project("euroleague", "2026-27", 1, 3, 75)["rebounds"]
    assert p.home > 36 > p.usual > 31 > p.away
    faster = model.project("euroleague", "2026-27", 1, 3, 90)["rebounds"]
    assert faster.home == pytest.approx(p.home * 90 / 75)
    assert p.team_spread is None and picks(p) == []  # no past misses: no chances, no picks
    assert model.project("eurocup", "2026-27", 1, 3, 75) == {}  # each league its own


def test_last_season_fades_out():
    model = TeamStatModel({s: StatSettings(1000, 1, 1) for s in STATS})
    for _ in range(20):
        model.add("euroleague", "2025-26", 1, 2, 75, _stats(threes=20), _stats())
    before = model.project("euroleague", "2026-27", 1, 3, 75)["threes"].home
    for _ in range(15):
        model.add("euroleague", "2026-27", 1, 2, 75, _stats(threes=5), _stats())
    team = model.teams[("threes", "euroleague", 1)]
    assert before > 15 and team.sums("2026-27")[1] == pytest.approx(75, abs=1)  # only this season's 15 x 5


def test_picks_take_the_boldest_line_at_75_percent():
    projection = StatProjection("rebounds", 40, 30, 35, 1.0, 1.0, 7.0)
    found = {(p.kind, p.who): p for p in picks(projection)}
    assert set(found) == {("over", "home"), ("under", "away"), ("over", "total"), ("most", "home")}
    home = found[("over", "home")]
    assert home.probability >= CONFIDENCE > projection.over("home", home.line + 1)
    away = found[("under", "away")]
    assert away.probability >= CONFIDENCE > 1 - projection.over("away", away.line - 1)
    chances = projection.most()
    assert sum(chances) == pytest.approx(1) and chances[0] == found[("most", "home")].probability
    assert found[("most", "home")].level == chances[1] > 0
    box = (_stats(rebounds=36), _stats(rebounds=36))
    assert won(found[("most", "home")], *box) is False  # level: nobody got more
    assert won(home, *box) is (36 > home.line) and won(away, *box) is (36 < away.line)
    assert won(home, {}, {}) is None


def test_the_best_picks_come_first_one_line_per_game_and_stat():
    def pick(kind, stat="rebounds", chance=0.75, out=0.0, who="home"):
        return StatPick(stat, kind, who, 10.5, chance, 12, 11, out)
    games = {"A": [pick("most", chance=0.61), pick("over", out=0.2), pick("over", out=0.9, who="total")],
             "B": [pick("win", "points", 0.8), pick("under", "steals", out=0.5)]}
    lists = best(games)
    assert [(g, p.kind) for g, p in lists["matchups"]] == [("B", "win"), ("A", "most")]
    assert [(g, p.stands_out) for g, p in lists["over_unders"]] == [("A", 0.9), ("B", 0.5)]
    assert [g for g, _ in best(games, "steals")["over_unders"]] == ["B"] and best(games, "steals")["matchups"] == []


def _scheduled(i, start, round_number, played=False, competition="euroleague"):
    return ScheduledGame(competition, f"G{i}", i if played else None, start, True, round_number, "regular_season", None,
                         1, "A", 2, "B", None, None, "final" if played else "scheduled")


def test_the_current_round_ignores_a_game_put_off():
    games = [_scheduled(1, "2026-12-01T19:00:00Z", 1, True), _scheduled(2, "2026-12-01T19:00:00Z", 1, True),
             _scheduled(3, "2027-02-01T19:00:00Z", 1), _scheduled(4, "2026-12-08T19:00:00Z", 2),
             _scheduled(5, "2026-12-15T19:00:00Z", 10)]
    rounds = rounds_of(games)
    assert [r.title for r, _ in rounds] == ["Round 1", "Round 2", "Round 10"]
    assert current_round(rounds).title == "Round 2"
    # The NBA goes by the American night: 03:30 UTC on the 29th is still the 28th there.
    nba = rounds_of([_scheduled(1, "2026-12-29T00:30:00Z", None, competition="nba"),
                     _scheduled(2, "2026-12-29T03:30:00Z", None, competition="nba"),
                     _scheduled(3, "2026-12-29T18:00:00Z", None, competition="nba")])
    assert [(r.key, r.title, r.games) for r, _ in nba] == [("2026-12-28", "Mon, Dec 28", 2), ("2026-12-29", "Tue, Dec 29", 1)]


def _bundle(i, day, round_number, home, away, rng):
    stored = {key: name for key, (_, name) in STATS.items()}
    stats = []
    for side, name in (("home", home), ("away", away)):
        box = {"fg2_attempted": 40, "fg3_attempted": 25, "ft_attempted": 20, "turnovers": 12, "offensive_rebounds": 10,
               "defensive_rebounds": 24, "fg2_made": 20, "fg3_made": 9, "ft_made": 15, "assists": 18, "steals": 6,
               "blocks": 2, "fouls_committed": 20, "total_rebounds": 34 + (8 if name == "Alpha" else 0) + rng.randint(-3, 3)}
        assert set(stored.values()) <= set(box)
        stats += [{"entity_type": "team", "team": side, "stat_name": s, "stat_value": v} for s, v in box.items()]
    return {"source": "euroleague", "source_game_id": f"E{i}",
            "competition": {"name": "EuroLeague", "source_competition_id": "E"}, "season": {"name": "2026-27"},
            "home_team": {"name": home, "source_team_id": home.upper()},
            "away_team": {"name": away, "source_team_id": away.upper()}, "start_time": f"{day}T19:00:00Z",
            "home_score": 82 + rng.randint(-8, 8), "away_score": 77 + rng.randint(-8, 8), "phase": "regular_season",
            "round_number": round_number, "status": "finished", "stats": stats,
            "appearances": [{"team": "home", "player": {"name": "Ace", "source_player_id": "ACE"}}] if home == "Alpha" else []}


@pytest.fixture
def league(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATABASE_FILE", str(tmp_path / "rounds.db"))
    create_tables()
    rng, day = random.Random(3), datetime(2026, 9, 1)
    pairings = [((0, 1), (2, 3)), ((0, 2), (3, 1)), ((3, 0), (1, 2)), ((1, 0), (3, 2)), ((2, 0), (1, 3)), ((0, 3), (2, 1))]
    i = 0
    for number in range(1, 37):
        for home, away in pairings[number % 6]:
            i += 1
            save_game_bundle(_bundle(i, f"{day + timedelta(days=2 * number):%Y-%m-%d}", number, TEAMS[home], TEAMS[away], rng))
    conn = db.get_connection()
    ids = dict(conn.execute("SELECT name, id FROM teams").fetchall())
    ids.update(conn.execute("SELECT name, id FROM players").fetchall())
    soon = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with conn:
        conn.execute("""INSERT INTO fixtures (season_id, source, source_game_id, start_time, home_team_id, away_team_id,
                                              round_number, phase)
                        SELECT season_id, 'euroleague', 'NEXT', ?, ?, ?, 37, 'regular_season' FROM games LIMIT 1""",
                     (soon, ids["Alpha"], ids["Beta"]))
    conn.close()
    clear_cache()
    yield ids
    clear_cache()


def test_the_round_endpoint(league):
    client = TestClient(app)
    body = client.get("/rounds/euroleague/projections").json()
    assert (body["round"]["title"], body["round"]["played"], len(body["rounds"])) == ("Round 37", 0, 37)
    (game,) = body["games"]
    assert game["projected_home"] > game["projected_away"] and 0.5 < game["home_wins"] < 1
    assert game["stats"]["rebounds"][0] > game["stats"]["rebounds"][1] + 5  # Alpha's rebounds
    most = next(p for p in body["matchups"] if p["stat"] == "rebounds")
    assert most["text"] == "Alpha: more rebounds than Beta" and most["result"] is None and most["actual"] is None
    assert [p["probability"] for p in body["matchups"]] == sorted((p["probability"] for p in body["matchups"]), reverse=True)
    record = body["record"]["matchups"]
    assert 0 < record["won"] <= record["picks"] <= SHOWN * record["rounds"]

    played = client.get("/rounds/euroleague/projections?round=regular_season-36&stat=rebounds").json()
    assert played["round"]["played"] == 2 and {p["stat"] for p in played["matchups"]} == {"rebounds"}
    pick = next(p for p in played["matchups"] if p["text"].startswith("Alpha"))
    home, away = map(int, pick["actual"].split("-"))
    assert pick["result"] is (home > away if pick["who"] == "home" else away > home)
    assert client.get("/rounds/euroleague/projections?round=nope").status_code == 404


def test_a_played_round_knows_only_what_came_before(league):
    before = round_projections("euroleague", "regular_season-30").games[0]
    conn = db.get_connection()
    with conn:  # change what happened afterwards
        conn.execute("""UPDATE games SET home_score = 150 WHERE round_number > 30""")
        conn.execute("""UPDATE game_stats SET stat_value = 90 WHERE stat_name = 'total_rebounds'
                        AND game_id IN (SELECT id FROM games WHERE round_number > 30)""")
    conn.close()
    clear_cache()
    after = round_projections("euroleague", "regular_season-30").games[0]
    assert (after.home, after.stats["rebounds"]) == (before.home, before.stats["rebounds"])


def test_player_picks_are_saved_before_tip_off_and_scored_after(league, monkeypatch):
    lines = PlayerOdds("2026-12-28T10:00:00Z", [{"player_id": league["Ace"]}])
    monkeypatch.setattr(player_module, "player_odds", lambda *_: lines)
    pick = Pick(league["Ace"], "Ace", "home", "points", "over", 9.5, "", 0.64, 11.2, "Stoiximan", 1.7, 0.57)
    made = GamePlayerPicks("euroleague", "2026-27", "NEXT", "", 1, 2, {}, None, {}, [pick], [])
    monkeypatch.setattr(player_module, "game_player_picks", lambda *_: made)
    client = TestClient(app)
    body = client.get("/rounds/euroleague/player-picks").json()
    assert body["available"] and body["priced"] == 1 and body["record"]["picks"] == 0
    assert body["picks"][0]["text"] == "Ace over 9.5 points" and body["picks"][0]["result"] is None
    client.get("/rounds/euroleague/player-picks")  # made again: replaced, not doubled
    assert len(player_module._saved("euroleague")["NEXT"]) == 1

    # The game is played: he scores 12. The pick isn't made again.
    monkeypatch.setattr(player_module, "game_player_picks", lambda *_: pytest.fail("made after the game"))
    bundle = _bundle(99, "2026-12-20", 37, "Alpha", "Beta", random.Random(1))
    bundle["source_game_id"] = "NEXT"
    bundle["stats"] += [{"entity_type": "player", "team": "home", "player": {"name": "Ace", "source_player_id": "ACE"},
                         "stat_name": s, "stat_value": v} for s, v in (("minutes", 25), ("fg2_made", 6))]
    save_game_bundle(bundle)
    clear_cache()
    body = client.get("/rounds/euroleague/player-picks?round=regular_season-37").json()
    assert (body["picks"][0]["result"], body["picks"][0]["actual"]) == ("won", 12)
    assert body["record"] == {"picks": 1, "won": 1, "void": 0, "expected": 0.64, "book_expected": 0.57, "returned": 1.7}

    conn = db.get_connection()
    with conn:
        conn.execute("DELETE FROM game_stats WHERE player_id = ?", (league["Ace"],))
    conn.close()
    clear_cache()
    body = client.get("/rounds/euroleague/player-picks?round=regular_season-37").json()
    assert body["picks"][0]["result"] == "void" and body["record"]["picks"] == 0 and body["record"]["void"] == 1

    # Never on the public site, nor for a league nobody prices.
    monkeypatch.setenv("SPORTS_API_KEY", "test-key")
    public = client.get("/rounds/euroleague/player-picks", headers={"X-API-Key": "test-key"}).json()
    assert public["available"] is False and public["picks"] == []
    monkeypatch.delenv("SPORTS_API_KEY")
    assert client.get("/rounds/eurocup/player-picks").json()["available"] is False
