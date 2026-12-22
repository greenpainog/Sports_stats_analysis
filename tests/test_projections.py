"""Game projections: the math, the walk (earlier games only), the suggested lines and the endpoint.

The hand-made league has four teams playing each other many times. Strong scores
about 92 and allows about 70; Weak the opposite; the other two are in between. A
seeded random wobble gives the model misses to measure. Every game has the same
box-score shape, so about 75.8 possessions a game.
"""
import random
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

import analysis.projections as projections
import database.db as db
from analysis.player_projections import Absence
from analysis.advanced import possessions
from analysis.projections import (Model, Played, Settings, _above, _factor_parts, factor_points, half_point_above,
                                  half_point_below, model_before, suggest, walk, with_absences)
from api.main import app
from database.repositories import save_game_bundle
from database.schema import create_tables

TEAMS = {"Strong": (92, 70), "Upper": (84, 80), "Lower": (80, 84), "Weak": (70, 92)}  # scores, allows
BOX = {"fg2_attempted": 40, "fg3_attempted": 25, "offensive_rebounds": 10, "turnovers": 12, "ft_attempted": 20}


def _schedule(rounds=8, seed=1):
    """(day, home, away, home points, away points, quarters) for a few double round robins."""
    rng = random.Random(seed)
    names, games, day = list(TEAMS), [], 0
    for _ in range(rounds):
        for home in names:
            for away in names:
                if home == away:
                    continue
                day += 1
                h = round((TEAMS[home][0] + TEAMS[away][1]) / 2 + 3 + rng.gauss(0, 6))
                a = round((TEAMS[away][0] + TEAMS[home][1]) / 2 - 3 + rng.gauss(0, 6))
                games.append((day, home, away, h, a))
    return games


def _bundle(i, day, home, away, h, a):
    def stats(side, points):
        quarters = [points // 4] * 3 + [points - 3 * (points // 4)]
        rows = [{"entity_type": "team", "team": side, "stat_name": k, "stat_value": v} for k, v in BOX.items()]
        rows.append({"entity_type": "team", "team": side, "stat_name": "points", "stat_value": points})
        rows += [{"entity_type": "team", "team": side, "stat_name": "points", "stat_value": q, "period": f"q{n}"}
                 for n, q in enumerate(quarters, 1)]
        return rows

    season = "2025-26" if day <= 48 else "2026-27"
    return {
        "source": "test", "source_game_id": f"P{i}",
        "competition": {"name": "EuroLeague", "source_competition_id": "E"}, "season": {"name": season},
        "home_team": {"name": home, "source_team_id": home}, "away_team": {"name": away, "source_team_id": away},
        "start_time": f"2025-{1 + day // 28:02d}-{1 + day % 28:02d}T19:00:00Z",
        "home_score": h, "away_score": a, "phase": "regular_season", "is_neutral_venue": False,
        "stats": stats("home", h) + stats("away", a),
    }


@pytest.fixture
def league(tmp_path, monkeypatch):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path / "projections.db")
    create_tables()
    for i, game in enumerate(_schedule()):
        save_game_bundle(_bundle(i, *game))
    monkeypatch.setattr(projections, "MIN_RESIDUALS", 20)
    yield
    db.DATABASE_FILE = original


# --- The math ----------------------------------------------------------------

def test_line_probabilities_and_half_points():
    assert _above(80, 10, 80) == pytest.approx(0.5)
    assert _above(80, 10, 70) == pytest.approx(0.8413, abs=1e-4)  # one sd below
    assert half_point_below(78.3) == 77.5 and half_point_below(78.6) == 78.5 and half_point_below(79.0) == 78.5
    assert half_point_above(91.2) == 91.5 and half_point_above(91.6) == 92.5


def _played(n=60, seed=2):
    games = []
    for i, (day, home, away, h, a) in enumerate(_schedule(seed=seed)[:n]):
        games.append(Played(i, "2025-26", f"2025-01-01T{day:05d}", home, away, False, h, a, 75.8, {}))
    return games


def test_the_better_team_is_favoured_and_the_home_team_gets_the_edge():
    model = Model(Settings(half_life=12, previous_season_weight=0.5, prior_games=3))
    for game in _played():
        model.add(game)
    p = model.project("euroleague", "2025-26", "Strong", "Weak")
    assert p.means[("game", "home")] > 85 and p.means[("game", "away")] < 77
    flipped = model.project("euroleague", "2025-26", "Weak", "Strong")
    assert p.means[("game", "margin")] > -flipped.means[("game", "margin")]  # home edge both ways
    assert p.league.home_edge > 0
    assert ("game", "total") in p.means and p.sds[("game", "total")] is None  # no misses recorded yet


def test_the_total_correction_adds_half_the_recent_total_miss_and_never_feeds_on_itself():
    settings = Settings(half_life=12, previous_season_weight=0.5, prior_games=3)
    plain, corrected = Model(replace(settings, total_correction=0)), Model(settings)
    for game in _played(40):
        plain.add(game)
        corrected.add(game)
    a = plain.project("euroleague", "2025-26", "Strong", "Weak")
    b = corrected.project("euroleague", "2025-26", "Strong", "Weak")
    assert b.total_shift == 0 and b.means == a.means  # no misses recorded yet: no correction
    for game in _played(40)[:30]:  # 30 games each scoring 10 more than projected
        louder = replace(game, home_points=game.home_points + 5, away_points=game.away_points + 5)
        corrected.add(louder, replace(b, means=dict(b.means), total_shift=4.0))
    expected = sum(corrected.total_misses) / len(corrected.total_misses) / 2
    c = corrected.project("euroleague", "2025-26", "Strong", "Weak")
    assert c.total_shift == pytest.approx(expected)
    # The misses are measured before the shift: the 4.0 recorded on the projection is taken out again.
    assert corrected.total_misses[-1] == pytest.approx(
        _played(40)[29].home_points + _played(40)[29].away_points + 10 - (b.means[("game", "total")] - 4.0))


def test_a_missing_top_scorer_moves_both_scores_in_every_period():
    quarters = lambda h, a: {**{f"q{n}": (h / 4, a / 4) for n in range(1, 5)},  # noqa: E731
                             "first_half": (h / 2, a / 2), "second_half": (h / 2, a / 2)}
    model = Model(Settings(half_life=12, previous_season_weight=0.5, prior_games=3,
                           absence_from=12, absence_own=0.5, absence_opponent=0.25))
    for game in _played():
        model.add(replace(game, periods=quarters(game.home_points, game.away_points)))
    p = model.project("euroleague", "2025-26", "Strong", "Weak")
    star = Absence(1, presence=1.0, minutes=30, missing=30, points=18)  # 6 points above 12
    back = Absence(2, presence=0.5, minutes=25, missing=12.5, points=16)  # 4 above, in half the recent games: 2
    bench = Absence(3, presence=1.0, minutes=20, missing=20, points=9)  # under 12: nothing
    moved = with_absences(p, [star, bench], [back])
    assert moved.absences["home"].value == pytest.approx(6) and moved.absences["away"].value == pytest.approx(2)
    # Home: -0.5 x 6 + 0.25 x 2 = -2.5. Away: -0.5 x 2 + 0.25 x 6 = +0.5.
    assert moved.absences["home"].own == pytest.approx(-3) and moved.absences["home"].opponent == pytest.approx(1.5)
    assert moved.means[("game", "home")] == pytest.approx(p.means[("game", "home")] - 2.5)
    assert moved.means[("game", "away")] == pytest.approx(p.means[("game", "away")] + 0.5)
    assert moved.means[("game", "margin")] == pytest.approx(p.means[("game", "margin")] - 3)
    assert moved.means[("game", "total")] == pytest.approx(p.means[("game", "total")] - 2)
    # A half moves by the league's share of points in it (half of them here).
    assert p.league.shares["first_half"] == pytest.approx(0.5)
    assert moved.means[("first_half", "home")] == pytest.approx(p.means[("first_half", "home")] - 1.25)
    assert moved.means[("q4", "away")] == pytest.approx(p.means[("q4", "away")] + 0.125)
    assert moved.sds == p.sds and p.absences == {}  # the walk's own projection is left as it was
    # Nobody missing, or only players under the line: the numbers stay.
    assert with_absences(p) is p
    only_bench = with_absences(p, [bench])
    assert only_bench.means == p.means and only_bench.absences["home"].value == 0


def test_the_walk_only_knows_earlier_games():
    games = _played()
    for model, game, projection in walk("euroleague", games):
        if game.game_id == 40:
            seen = projection.means
            break
    model = model_before("euroleague", before=games[40].start_time, games=games)
    again = model.project("euroleague", "2025-26", games[40].home_id, games[40].away_id)
    assert again.means == seen  # the same as on the day: later games changed nothing


def test_suggested_lines_are_at_least_75_percent_and_signed_per_team():
    model = Model()
    for game in _played(120):
        model.add(game, model.project("euroleague", game.season, game.home_id, game.away_id))
    p = model.project("euroleague", "2025-26", "Strong", "Weak")  # 120 games: enough misses for every spread
    lines = suggest(p)
    assert lines and all(line.probability >= 0.75 - 1e-9 for line in lines)
    kinds = {(line.kind, line.side) for line in lines if line.period == "game"}
    assert {("total", "over"), ("total", "under"), ("team_total", "home_over"), ("handicap", "away")} <= kinds
    strong = next(line for line in lines if line.kind == "handicap" and line.side == "home" and line.period == "game")
    weak = next(line for line in lines if line.kind == "handicap" and line.side == "away" and line.period == "game")
    assert strong.mean == pytest.approx(-weak.mean) and strong.mean > 0
    assert strong.line < 0 < weak.line  # Strong gives points, Weak gets them
    winner = [line for line in lines if line.kind == "winner"]
    assert all(line.probability <= projections.OBVIOUS for line in winner)  # no 1.09-type picks


# --- The endpoint ------------------------------------------------------------

def test_projection_endpoint(league):
    client = TestClient(app)
    response = client.get("/previews/euroleague/P90/projection")
    assert response.status_code == 200
    body = response.json()
    assert body["home"]["team"]["name"] == "Lower" and body["away"]["team"]["name"] == "Strong"
    game = body["periods"][0]
    assert game["period"] == "game" and game["margin"] < 0  # Strong wins even away
    assert {p["period"] for p in body["periods"]} >= {"first_half", "q4"}
    assert body["suggestions"] and all(s["probability"] >= 0.75 - 1e-9 for s in body["suggestions"])
    assert all(s["reasons"] and "projection" in s["reasons"][0] for s in body["suggestions"])
    assert any("Strong" in s["text"] for s in body["suggestions"])
    assert body["method"] and "earlier games only" in body["method"][0]
    assert client.get("/previews/euroleague/NOPE/projection").status_code == 404


def test_the_backtest_measures_the_lines(league):
    from eval.backtest_projections import backtest

    seasons = backtest("euroleague", Settings(12, 0.5, 3))
    assert seasons and all(s["games"] > 0 for s in seasons.values())
    newest = seasons[max(seasons)]
    assert newest["all_lines"]["bets"] > 0 and 0 <= newest["all_lines"]["hit_pct"] <= 100
    assert newest["team_points"] > 0 and "base_team_points" in newest


def test_edges_show_where_an_attack_meets_a_soft_defence(league):
    from analysis.edges import team_edges
    from database.aliases import resolve_team

    strong, weak = resolve_team("Strong").id, resolve_team("Weak").id
    edges = team_edges("euroleague", "2026-27", strong, weak)
    assert edges and edges[0].strength > 0 and {e.stat for e in edges} >= {"points", "off_rating"}
    assert "Strong" in edges[0].text and "1st best of 4" in edges[0].text and "Weak allows" in edges[0].text
    weaknesses = team_edges("euroleague", "2026-27", weak, strong)
    assert weaknesses and all(e.strength < 0 for e in weaknesses)
    assert "only" in weaknesses[0].text and "1st best" in weaknesses[0].text  # Strong allows the fewest


# --- Form, venue form, rest and bookmaker lines --------------------------------

def _iso(day, hour=19):
    return f"2025-{1 + day // 28:02d}-{1 + day % 28:02d}T{hour:02d}:00:00Z"


def _two_leagues():
    """A league of the four teams, plus a second league where Weak plays one midweek game."""
    league = [Played(i, "2025-26", _iso(day), home, away, False, h, a, 75.8, {})
              for i, (day, home, away, h, a) in enumerate(_schedule(rounds=4))]
    last_day = max(day for day, *_ in _schedule(rounds=4))
    cup = [Played(999, "2025-26", _iso(1), "Other", "Another", False, 80, 80, 75.8, {}),  # a league's first game
           Played(1000, "2025-26", _iso(last_day + 1), "Other", "Weak", False, 100, 60, 75.8, {})]  # has no projection
    return {"greek_league": league, "eurocup": cup}, last_day + 2


def test_form_counts_every_league_and_short_rest():
    from analysis.projections import models_before

    games, next_day = _two_leagues()
    models = models_before(games_by_competition=games)
    p = models["greek_league"].project("greek_league", "2025-26", "Strong", "Weak", start_time=_iso(next_day, 14))
    weak = p.form["away"]
    assert weak.recent[0].opponent_id == "Other" and weak.recent[0].margin == -40  # the cup game counts
    assert weak.rest_hours == pytest.approx(19)  # 19:00 the day before -> 14:00
    assert weak.venue == "away" and all(g.venue == "away" for g in weak.venue_games)
    assert p.form["home"].adjustment == 0  # weights are 0 by default: context only


def test_form_weights_move_the_margin_not_the_total():
    from dataclasses import replace

    from analysis.projections import LEAGUE_SETTINGS, models_before

    games, next_day = _two_leagues()
    plain = models_before(games_by_competition=games)["greek_league"]
    weighted = {c: replace(LEAGUE_SETTINGS[c], form_weight=0.5, rest_penalty=3) for c in games}
    tilted = models_before(settings_by_competition=weighted, games_by_competition=games)["greek_league"]
    a = plain.project("greek_league", "2025-26", "Strong", "Weak", start_time=_iso(next_day, 14))
    b = tilted.project("greek_league", "2025-26", "Strong", "Weak", start_time=_iso(next_day, 14))
    assert b.form["away"].adjustment < 0  # Weak: a 40-point loss the day before, on short rest
    assert b.means[("game", "margin")] > a.means[("game", "margin")]
    assert b.means[("game", "total")] == pytest.approx(a.means[("game", "total")])


def test_a_bookmaker_line_gets_both_sides(league):
    body = TestClient(app).get("/previews/euroleague/P90/projection", params={"handicap": 6.5, "total": 150.5}).json()
    handicap, total = body["line_checks"]
    assert [s["text"] for s in handicap["sides"]] == ["Lower +6.5", "Strong -6.5"]
    assert sum(s["probability"] for s in handicap["sides"]) == pytest.approx(1, abs=0.002)
    assert handicap["favoured"].startswith("The stats favour ")
    assert [s["text"] for s in total["sides"]] == ["Over 150.5", "Under 150.5"]
    assert any(line.startswith("Lower at home this season") for line in body["context"])
    assert any("meetings" in line for line in body["context"])
    assert set(body["factors"]) == {"home", "away"} and body["factors"]["home"][0].startswith("Lower: ")
    assert any("don't move the numbers" in m for m in body["method"])


# --- The Four Factors ----------------------------------------------------------

def _box(points_from_threes=0):
    """A team's box score; points_from_threes turns two-point makes into made threes (a hot shooting night)."""
    threes = 8 + points_from_threes
    return {"fg2_made": 22 - points_from_threes, "fg2_attempted": 44, "fg3_made": threes, "fg3_attempted": 26,
            "ft_made": 15, "ft_attempted": 20, "offensive_rebounds": 10, "defensive_rebounds": 30, "turnovers": 12}


def test_the_four_factors_rebuild_points_per_100():
    own = _box()
    misses = 44 + 26 - 22 - 8
    opp = dict(_box(), defensive_rebounds=misses - own["offensive_rebounds"])  # every miss rebounded
    own_poss = 70 - 10 + 12 + 0.44 * 20
    parts = _factor_parts(own, opp, own_poss)
    f = {name: n / d for name, (n, d) in parts.items()}
    points = 2 * 22 + 3 * 8 + 15
    assert factor_points(f) == pytest.approx(100 * points / own_poss)


def _boxed_games(hot_team="Strong", hot=6):
    """Every team's box is the same except `hot_team`, which turns `hot` twos into threes each game."""
    games = []
    for i, (day, home, away, _h, _a) in enumerate(_schedule()[:60]):
        boxes = []
        for team in (home, away):
            boxes.append(_box(hot if team == hot_team else 0))
        h = sum(boxes[0][k] * m for k, m in (("fg2_made", 2), ("fg3_made", 3), ("ft_made", 1)))
        a = sum(boxes[1][k] * m for k, m in (("fg2_made", 2), ("fg3_made", 3), ("ft_made", 1)))
        games.append(Played(i, "2025-26", f"2025-01-01T{day:05d}", home, away, False, h, a,
                            possessions(boxes[0], boxes[1]), {}, tuple(boxes)))
    return games


def test_the_four_factors_move_the_total_not_the_margin():
    settings = Settings(half_life=12, previous_season_weight=0.5, prior_games=3, total_correction=0)
    plain = Model(replace(settings, factor_total_weight=0))
    total_only = Model(replace(settings, factor_total_weight=1.0, shoot_prior=8))
    for game in _boxed_games():
        plain.add(game)
        total_only.add(game)
    a = plain.project("euroleague", "2025-26", "Strong", "Weak")
    b = total_only.project("euroleague", "2025-26", "Strong", "Weak")
    assert b.means[("game", "margin")] == pytest.approx(a.means[("game", "margin")])
    # Strong's hot shooting is pulled toward the league's (8 x the usual prior games): a lower total.
    assert b.means[("game", "total")] < a.means[("game", "total")] - 0.5

