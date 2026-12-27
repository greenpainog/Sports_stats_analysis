"""The player projections (analysis/player_projections.py): the counting curve, the weights, pace, the data."""
import math
from datetime import datetime, timedelta, timezone

import pytest

import database.db as db
from analysis.game_player_picks import _picks, _row, game_player_picks
from analysis.player_projections import (CHANCE_SHRINK, COUNTED, DEFAULT_SETTINGS, MAX_MINUTES, PICK_FROM, PlayerLine,
                                         PlayerModel, PlayerProjection, PlayerSettings, _Misses, chance_over, load_player_lines, market_value, quantile,
                                         real_line_pick, roster, season_average_pick, walk_players)
from analysis import game_player_picks as picks_module, player_projections
from analysis.player_odds import PlayerOdds
from dataclasses import replace

from fastapi.testclient import TestClient

from analysis import projections
from analysis.projections import clear_cache, load_all_games
from api import main as api_main
from api.main import app
from database.repositories import save_game_bundle
from database.schema import INJURIES_TABLE_SQL, create_tables

# No decay, no prior, no other-league/team discount: plain averages, easy to check by hand.
FLAT = PlayerSettings(minutes_half_life=1e9, rate_half_life=1e9, other_league_minutes=1, other_league_rates=1,
                      previous_season=1, other_team_minutes=1, other_team_rates=1, minutes_prior_games=0,
                      prior_possessions=0, pace_weight=1)


def _line(game_id, minutes, team_id=1, player_id=7, fg2_made=0, possessions=None, game_possessions=80):
    counts = {stat: 0 for stat in COUNTED}
    counts["fg2_made"] = fg2_made
    on_floor = possessions if possessions is not None else minutes / 40 * game_possessions
    return PlayerLine(game_id, team_id, player_id, minutes, counts, on_floor, game_possessions)


def test_counting_curve():
    # Poisson when not wider: mean 2, P(X >= 2) = 1 - 3 e^-2.
    assert chance_over(2, 2, 1.5) == pytest.approx(1 - 3 * math.exp(-2))
    # Negative binomial, mean 2 and variance 4: r = 2, P(0) = P(1) = 0.25.
    assert chance_over(2, 4, 1.5) == pytest.approx(0.5)
    assert chance_over(2, 4, -0.5) == 1.0
    assert quantile(2, 4, 0.5) == 1  # P(X <= 1) = 0.5
    assert quantile(2, 4, 0.51) == 2
    assert chance_over(0, 0, 0.5) == 0.0


def test_chances_are_pulled_toward_even_where_the_backtest_said_so():
    projection = PlayerProjection(7, 1, "euroleague", "2026-27", None, 20, 5, 80, 40, 3, 3,
                                  means={"points": 2, "threes": 2}, variances={"points": 4, "threes": 4})
    # The curve alone: P(X > 0.5) = 1 - P(0) = 0.75.
    assert projection.chance("points", 0.5, shrink={}) == pytest.approx(0.75)
    pulled = 0.5 + CHANCE_SHRINK["points"] * 0.25
    assert projection.chance("points", 0.5) == pytest.approx(pulled)
    assert projection.chance("points", 0.5, side="under") == pytest.approx(1 - pulled)
    assert projection.chance("threes", 0.5) == pytest.approx(0.5 + CHANCE_SHRINK["threes"] * 0.25)
    assert projection.range("points") == (0, 5)  # P(X <= 4) = 0.89, P(X <= 5) = 0.94


def _projection(mean, variance, minutes=25):
    return PlayerProjection(7, 1, "euroleague", "2026-27", None, minutes, 5, 80, 40, 10, 10,
                            means={"rebounds": mean}, variances={"rebounds": variance})


def _offer(line, over, under, player_id=7, market="rebounds", bookmaker="Stoiximan"):
    return {"player_id": player_id, "market": market, "bookmaker": bookmaker, "line": line, "over_price": over,
            "under_price": under}


def test_picks_are_judged_at_the_bookmakers_real_line():
    projection = _projection(6.0, 6.0)
    assert real_line_pick(projection, "rebounds", []) is None  # no line, no pick
    pick = real_line_pick(projection, "rebounds", [_offer(4.5, 1.40, 2.75)])
    assert (pick.side, pick.line, pick.price, pick.bookmaker) == ("over", 4.5, 1.40, "Stoiximan")
    assert pick.chance == pytest.approx(projection.chance("rebounds", 4.5))
    assert pick.book_chance == pytest.approx((1 / 1.40) / (1 / 1.40 + 1 / 2.75))  # his margin taken out
    assert pick.matches
    # The same line at even money: the bookmaker sees him very differently, so it isn't to be trusted, even when
    # another bookmaker agrees with us.
    assert not real_line_pick(projection, "rebounds", [_offer(4.5, 1.90, 1.90)]).matches
    assert not real_line_pick(projection, "rebounds", [_offer(4.5, 1.40, 2.75), _offer(4.5, 1.90, 1.90)]).matches
    # Two bookmakers with the same line: the better price.
    assert real_line_pick(projection, "rebounds", [_offer(4.5, 1.38, 2.75), _offer(4.5, 1.40, 2.75)]).price == 1.40
    # Nothing at a line the model gives under 60% either way, one side only, a push line, a price too low.
    for offer in (_offer(5.5, 1.9, 1.9), _offer(4.5, 1.6, None), _offer(4, 1.6, 2.2), _offer(1.5, 1.02, 9.0)):
        assert real_line_pick(projection, "rebounds", [offer]) is None


def test_no_picks_on_a_player_the_model_is_far_off_on():
    projection = _projection(6.0, 6.0)
    projection.means = {market: 6.0 for market in player_projections.MARKETS}
    projection.variances = dict(projection.means)
    game = picks_module._Game("2026-12-01T18:00:00Z", "euroleague", 9, 72, 25, {m: 6 for m in projection.means})
    history = [game] * 3
    row = _row("Rog", projection, history, 9)

    def run(offers):
        return _picks({"home": [row], "away": []}, {7: projection}, {7: history}, None, {1: "A", 9: "B"},
                      {"home": 9, "away": 1}, {"home": [], "away": []}, offers=offers)

    assert run([]) == ([], [])  # his season average is never a line
    (pick,), far = run([_offer(4.5, 1.40, 2.75)])
    assert (pick.text, pick.price, far) == ("Rog: Over 4.5 rebounds", 1.40, [])
    picks, (far,) = run([_offer(4.5, 1.40, 2.75), _offer(4.5, 1.9, 1.9, market="assists")])
    assert picks == [] and (far.name, far.label, far.line, far.mean) == ("Rog", "assists", 4.5, 6.0)


def test_picks_need_a_real_move_from_his_season_average():
    # No variance wider than the Poisson: rebounds curve with mean 6.0, variance 6.0 (shrink 0.95).
    side, line, chance = season_average_pick(_projection(6.0, 6.0), "rebounds", 4.3)
    assert (side, line) == ("over", 4.5)  # the half point next to 4.3
    assert chance == pytest.approx(0.5 + CHANCE_SHRINK["rebounds"] * (chance_over(6.0, 6.0, 4.5) - 0.5))
    # Under: an average of exactly 7 is judged at under 6.5 (7 itself would be a push).
    side, line, _ = season_average_pick(_projection(5.0, 5.0), "rebounds", 7.0)
    assert (side, line) == ("under", 6.5)
    # A projection close to his average is no pick, however the curve's shape tilts the half point.
    assert season_average_pick(_projection(1.1, 1.1), "rebounds", 1.04) is None
    # Nor a side under PICK_FROM, a 0.5 line, too few minutes or an unknown spread.
    assert season_average_pick(_projection(4.6, 30.0), "rebounds", 4.3) is None
    assert PICK_FROM == 0.6
    assert season_average_pick(_projection(0.1, 0.1), "rebounds", 0.6) is None
    assert season_average_pick(_projection(6.0, 6.0, minutes=10), "rebounds", 4.3) is None
    assert season_average_pick(_projection(6.0, None), "rebounds", 4.3) is None


def test_markets_are_sums():
    counts = {"fg2_made": 4, "fg3_made": 2, "ft_made": 3, "total_rebounds": 5, "assists": 6}
    assert market_value("points", counts) == 17
    assert market_value("pra", counts) == 28
    assert market_value("rebounds_assists", counts) == 11
    assert market_value("steals", counts) == 0


def test_misses_keep_running_totals():
    misses = _Misses(2)
    for item in ((1.0, 2.0), (3.0, 4.0), (5.0, 6.0)):
        misses.append(item)
    assert (len(misses), misses.totals) == (2, [8.0, 10.0])


def test_minutes_by_league_season_and_age():
    settings = PlayerSettings(**{**FLAT.__dict__, "other_league_minutes": 0.5})
    model = PlayerModel(settings)
    for game_id, competition, minutes in ((1, "greek_league", 20), (2, "euroleague", 30), (3, "greek_league", 20),
                                          (4, "euroleague", 30)):
        model.add(_line(game_id, minutes), competition, "2026-27")
    # Greek league game: its two 20s count fully, the Euroleague 30s half: (40 + 30) / 3.
    assert model.project(7, 1, "greek_league", "2026-27", 80).minutes == pytest.approx(70 / 3)
    assert model.project(7, 1, "euroleague", "2026-27", 80).minutes == pytest.approx(80 / 3)
    projection = model.project(7, 1, "euroleague", "2026-27", 80)
    assert (projection.games, projection.league_games) == (4, 2)

    # A game counts half per half-life of his games back, across leagues too.
    model = PlayerModel(PlayerSettings(**{**FLAT.__dict__, "minutes_half_life": 1}))
    model.add(_line(1, 10), "euroleague", "2026-27")
    model.add(_line(2, 20), "greek_league", "2026-27")
    assert model.project(7, 1, "euroleague", "2026-27", 80).minutes == pytest.approx((20 + 0.5 * 10) / 1.5)

    # Last season's games count `previous_season` as much.
    model = PlayerModel(PlayerSettings(**{**FLAT.__dict__, "previous_season": 0.25}))
    model.add(_line(1, 10), "euroleague", "2025-26")
    model.add(_line(2, 30), "euroleague", "2026-27")
    assert model.project(7, 1, "euroleague", "2026-27", 80).minutes == pytest.approx((30 + 0.25 * 10) / 1.25)


def test_output_per_possession_and_pace():
    model = PlayerModel(FLAT)
    model.add(_line(1, 20, fg2_made=8, game_possessions=80), "euroleague", "2026-27")  # 40 possessions on the floor
    # 0.2 2-pointers per possession; 20 minutes at a pace of 80 -> 40 possessions -> 8 made, 16 points.
    assert model.project(7, 1, "euroleague", "2026-27", None).means["points"] == pytest.approx(16)
    # The team model expects 100 possessions: 50 on the floor -> 20 points.
    assert model.project(7, 1, "euroleague", "2026-27", 100).means["points"] == pytest.approx(20)
    half = PlayerModel(PlayerSettings(**{**FLAT.__dict__, "pace_weight": 0.5}))
    half.add(_line(1, 20, fg2_made=8, game_possessions=80), "euroleague", "2026-27")
    projection = half.project(7, 1, "euroleague", "2026-27", 100)
    assert (projection.pace, projection.means["points"]) == (pytest.approx(90), pytest.approx(18))
    assert projection.variances["points"] is None  # no past misses yet: no chances
    assert projection.chance("points", 17.5) is None


def test_newcomer_gets_the_league_average_for_his_position():
    model = PlayerModel(PlayerSettings(**{**FLAT.__dict__, "prior_possessions": 40, "minutes_prior_games": 1}))
    model.positions = {7: "Center", 8: "Center"}
    model.add(_line(1, 20, player_id=7, fg2_made=8), "euroleague", "2026-27")
    newcomer = model.project(8, 1, "euroleague", "2026-27", 80)
    assert newcomer.minutes == pytest.approx(20)  # the league's average minutes
    assert newcomer.means["twos"] == pytest.approx(8)  # the centres' 0.2 per possession, over 40 possessions
    assert PlayerModel(FLAT).project(9, 1, "euroleague", "2026-27", 80) is None  # nothing known at all


def _shooter(game_id, player_id, minutes, made, attempted, team_id=1):
    line = _line(game_id, minutes, team_id=team_id, player_id=player_id, fg2_made=made)
    line.counts["fg2_attempted"] = attempted
    return line


# Absences at full strength, so the hand-worked numbers show the mechanics (the defaults hand out less).
FULL_ABSENCES = PlayerSettings(**{**FLAT.__dict__, "absence_minutes": 1, "absence_rates": 1})


def _team_without_its_guard(settings=FULL_ABSENCES):
    """Two games of team 1: guard 1 (30 min, 6/12), guard 2 (10 min, 1/2), forward 3 (30 min, 4/8)."""
    model = PlayerModel(settings)
    model.positions = {1: "Guard", 2: "Guard", 3: "Forward"}
    for game_id in (1, 2):
        for player_id, minutes, made, attempted in ((1, 30, 6, 12), (2, 10, 1, 2), (3, 30, 4, 8)):
            model.add(_shooter(game_id, player_id, minutes, made, attempted), "euroleague", "2026-27")
        model.add_team_game(1, "euroleague", "2026-27", [1, 2, 3])
    return model


def test_a_missing_regular_leaves_his_minutes_and_shots(monkeypatch):
    monkeypatch.setattr(player_projections, "SAME_POSITION", 2.0)
    model = _team_without_its_guard()
    projections, (absence,) = model.project_team(1, "euroleague", "2026-27", [2, 3], [1], 80)
    assert (absence.presence, absence.minutes, absence.missing) == pytest.approx((1, 30, 30))
    guard, forward = projections[2], projections[3]
    # His 30 minutes, by weight position x minutes x room left under 38: guard 2 x 10 x 28 = 560, forward
    # 1 x 30 x 8 = 240. The guard gets 21; the forward's 9 stop at 38.
    assert (guard.minutes, forward.minutes) == (pytest.approx(31), pytest.approx(38))
    assert guard.absence["minutes"] == pytest.approx(21) and guard.absence["absent"] == [1]
    # His 12 attempts: the extra minutes cover 4.2 + 2.13 at their own rates, the rest goes to both in
    # proportion, so the team still takes its 22 and nobody's percentage moves.
    assert guard.means["twos_attempted"] + forward.means["twos_attempted"] == pytest.approx(22)
    assert guard.means["twos"] / guard.means["twos_attempted"] == pytest.approx(0.5)
    assert forward.means["twos"] / forward.means["twos_attempted"] == pytest.approx(0.5)
    assert guard.absence["factors"]["fg2_attempted"] == pytest.approx(1 + (12 - 4.2 - 32 / 15) / (6.2 + 152 / 15))

    # Knobs at 0: as if everyone played; nobody missing: plain projections.
    off = _team_without_its_guard(PlayerSettings(**{**FLAT.__dict__, "absence_minutes": 0, "absence_rates": 0}))
    still, _ = off.project_team(1, "euroleague", "2026-27", [2, 3], [1], 80)
    assert still[3].means == pytest.approx(off.project(3, 1, "euroleague", "2026-27", 80).means)
    plain, none = model.project_team(1, "euroleague", "2026-27", [2, 3], [], 80)
    assert none == [] and plain[2].absence is None and plain[2].minutes == pytest.approx(10)


def test_his_minutes_go_to_who_comes_on_when_he_sits(monkeypatch):
    monkeypatch.setattr(player_projections, "SAME_POSITION", 2.0)
    settings = PlayerSettings(**{**FLAT.__dict__, "absence_minutes": 1, "absence_rates": 0,
                                 "absence_replacement": 0.5})
    model = _team_without_its_guard(settings)
    # The play-by-play: 20 minutes of guard 1 with guard 2, then 10 minutes with him on the bench, when the
    # forward comes on. The guard's floor share is the same either way; the forward's goes from 0 to all.
    model.add_floor_time(1, "2026-27", [(1200, frozenset({1, 2})), (600, frozenset({2, 3}))])
    assert model.floor[(1, "2026-27", 1)][:2] == [1200, 600]
    assert model.replacements(1, "2026-27", 1, [2, 3]) == {3: 1.0}
    assert model.replacements(1, "2025-26", 1, [2, 3]) == {}  # no play-by-play that season
    projections, _ = model.project_team(1, "euroleague", "2026-27", [2, 3], [1], 80)
    # By position the guard would get 0.7 of his 30 minutes (560 of 800, as above) and the forward 0.3; half of
    # that share goes by who came on instead: guard 0.35, forward 0.65. The forward stops at 38.
    assert projections[2].minutes == pytest.approx(10 + 0.35 * 30)
    assert projections[3].minutes == pytest.approx(38)
    # Off (0): by position only, as before.
    off = _team_without_its_guard(PlayerSettings(**{**settings.__dict__, "absence_replacement": 0}))
    off.floor = model.floor
    assert off.project_team(1, "euroleague", "2026-27", [2, 3], [1], 80)[0][2].minutes == pytest.approx(31)


def test_a_lopsided_game_trims_the_starters_minutes():
    settings = PlayerSettings(**{**FLAT.__dict__, "blowout_weight": 0.02, "blowout_from": 5, "blowout_pivot": 18,
                                 "blowout_cap": 0.5, "blowout_underdog": 0.5})
    model = _team_without_its_guard(settings)
    # 2% for each point of the margin above 5, at most half; the underdog's is half the favourite's.
    assert model.blowout_share(None) == 0 and model.blowout_share(4) == 0
    assert model.blowout_share(15) == pytest.approx(0.2) and model.blowout_share(-15) == pytest.approx(0.1)
    assert model.blowout_share(60) == pytest.approx(0.5)
    plain, _ = model.project_team(1, "euroleague", "2026-27", [1, 2, 3], [], 80)
    lopsided, _ = model.project_team(1, "euroleague", "2026-27", [1, 2, 3], [], 80, expected_margin=15)
    # The starters' 30 minutes: 20% of the 12 above 18 come off, so 27.6. The bench player's 10 stay.
    starter = lopsided[1]
    assert starter.minutes == pytest.approx(27.6)
    assert (starter.blowout["margin"], starter.blowout["share"], starter.blowout["minutes"]) == \
        (15, pytest.approx(0.2), pytest.approx(-2.4))
    assert lopsided[2].minutes == pytest.approx(10) and lopsided[2].blowout is None
    # His output per minute stays: fewer minutes, fewer points.
    assert starter.means["points"] == pytest.approx(plain[1].means["points"] * 27.6 / 30)
    assert plain[1].blowout is None and plain[1].minutes == pytest.approx(30)
    # Off (weight 0): nothing moves, whatever the margin.
    off = _team_without_its_guard(PlayerSettings(**{**FLAT.__dict__, "blowout_weight": 0}))
    assert off.project_team(1, "euroleague", "2026-27", [1, 2, 3], [], 80, expected_margin=30)[0][1].minutes == \
        pytest.approx(30)


def test_presence_says_how_much_of_an_absence_is_already_in_the_numbers():
    model = _team_without_its_guard()
    # Game 3 without him, and a bench player's 4 minutes.
    for player_id, minutes, made, attempted in ((2, 31, 3, 6), (3, 38, 6, 12), (4, 4, 0, 1)):
        model.add(_shooter(3, player_id, minutes, made, attempted), "euroleague", "2026-27")
    model.add_team_game(1, "euroleague", "2026-27", [2, 3, 4])
    assert model.presence(1, "euroleague", "2026-27", 1) == pytest.approx(2 / 3)
    # Under MIN_PRESENCE the backtest doesn't count him as missing (he might be sitting by turns)...
    assert model.missing_regulars(1, "euroleague", "2026-27", [2, 3, 4]) == []
    model.team_games[(1, "euroleague", "2026-27")][1][1] += 1  # (as if he'd played one more)
    assert model.missing_regulars(1, "euroleague", "2026-27", [2, 3, 4]) == [1]
    model.team_games[(1, "euroleague", "2026-27")][1][1] -= 1
    # ... but the report's out always counts: 2/3 of his 30, as a third is already in their minutes. The bench
    # player is under REGULAR_MINUTES: not missed.
    _, (absence,) = model.project_team(1, "euroleague", "2026-27", [2, 3], [1, 4], 80)
    assert (absence.player_id, absence.missing) == (1, pytest.approx(20))
    # Moving on isn't missing: his latest game was for another team.
    model.add(_shooter(4, 1, 30, 6, 12, team_id=2), "euroleague", "2026-27")
    assert model.missing_regulars(1, "euroleague", "2026-27", [2, 3, 4]) == []


# --- the data, on a hand-made league ---------------------------------------------

TEAM_BOX = {"points": 80, "fg2_attempted": 50, "fg3_attempted": 20, "offensive_rebounds": 10, "turnovers": 10,
            "ft_attempted": 25}  # possessions: 50 + 20 - 10 + 10 + 0.44 x 25 = 81 each


def test_the_opponent_moves_what_it_allows():
    settings = PlayerSettings(**{**FLAT.__dict__, "opponent_weight": 1, "opponent_prior": 10, "position_prior": 10,
                                 "opponent_half_life": 1e9, "opponent_other_league": 0.5})
    model = PlayerModel(settings)
    model.positions = {1: "Guard", 3: "Forward"}
    usual = {stat: 0.0 for stat in COUNTED}
    usual["fg2_made"] = 0.05  # per possession: 2 made in his 40 possessions
    # Against team 9 the guard made 4 where he usually makes 2; the forward his usual 2.
    model.add_opponent_game(9, "euroleague", "2026-27", [(_shooter(1, 1, 20, 4, 8), usual),
                                                          (_shooter(1, 3, 20, 2, 4), usual)])
    factors = lambda position, competition="euroleague": \
        model.opponent_factors(9, competition, "2026-27", position)["factors"]
    # Everyone: (6 + 10) / (4 + 10) = 8/7 (10 expected made of "as usual" mixed in). By position: 10 of that mixed in.
    assert factors(None)["fg2_made"] == pytest.approx(8 / 7)
    assert factors("Guard")["fg2_made"] == pytest.approx((4 + 10 * 8 / 7) / (2 + 10))  # 9/7
    assert factors("Forward")["fg2_made"] == pytest.approx((2 + 10 * 8 / 7) / (2 + 10))
    assert factors("Guard")["assists"] == pytest.approx(1)  # nothing seen: as usual
    assert model.opponent_factors(9, "euroleague", "2026-27", "Guard")["games"] == pytest.approx(1)
    assert model.opponent_factors(8, "euroleague", "2026-27", "Guard")["factors"]["fg2_made"] == 1  # not seen yet

    # His own game against them: with h2h_prior 2, (4 + 2 x 9/7) / (2 + 2), all of it with h2h_weight 1.
    model.settings = PlayerSettings(**{**settings.__dict__, "h2h_weight": 1, "h2h_prior": 2})
    h2h = model.opponent_factors(9, "euroleague", "2026-27", "Guard", player_id=1)
    assert h2h["factors"]["fg2_made"] == pytest.approx((4 + 2 * 9 / 7) / 4)
    assert h2h["h2h_games"] == 1
    model.settings = settings

    # Its games in another league count half: a Greek league game where the guard made 0 of his usual 2.
    model.add_opponent_game(9, "greek_league", "2026-27", [(_shooter(2, 1, 20, 0, 4), usual)])
    overall = (6 + 10) / (4 + 1 + 10)
    assert factors("Guard")["fg2_made"] == pytest.approx((4 + 10 * overall) / (2 + 1 + 10))
    # ... and from the Greek league side, the Euroleague game is the other league.
    assert factors(None, "greek_league")["fg2_made"] == pytest.approx((0 + 3 + 10) / (2 + 2 + 10))

    # A projection against them: his made twos x the factor, and what they'd be without it.
    for game_id in (5, 6):
        model.add(_shooter(game_id, 1, 30, 3, 6, team_id=2), "euroleague", "2026-27")
    plain = model.project(1, 2, "euroleague", "2026-27", 80)
    against = model.project(1, 2, "euroleague", "2026-27", 80, opponent_id=9)
    assert plain.opponent is None
    assert against.means["twos"] == pytest.approx(plain.means["twos"] * factors("Guard")["fg2_made"])
    assert against.opponent["without"]["twos"] == pytest.approx(plain.means["twos"])
    assert against.own_rates == plain.own_rates
    # Off (weight 0): nothing moves.
    model.settings = PlayerSettings(**{**settings.__dict__, "opponent_weight": 0})
    assert model.project(1, 2, "euroleague", "2026-27", 80, opponent_id=9).means == plain.means


def _game(code, day, home, away, players):
    """players: [(side, name, minutes, 2PM)]."""
    stats = [{"entity_type": "team", "team": side, "stat_name": stat, "stat_value": value}
             for side in ("home", "away") for stat, value in TEAM_BOX.items()]
    for side, name, minutes, made in players:
        player = {"name": name, "source_player_id": name.upper()}
        stats += [{"entity_type": "player", "team": side, "player": player, "stat_name": stat, "stat_value": value}
                  for stat, value in (("minutes", minutes), ("fg2_made", made), ("fg2_attempted", 2 * made))]
    return {
        "source": "euroleague", "source_game_id": code,
        "competition": {"name": "EuroLeague", "source_competition_id": "E"}, "season": {"name": "2026-27"},
        "home_team": {"name": home, "source_team_id": home.upper()},
        "away_team": {"name": away, "source_team_id": away.upper()},
        "start_time": f"{day}T19:00:00Z", "home_score": 80, "away_score": 80, "phase": "regular_season",
        "status": "finished",
        "appearances": [{"team": side, "player": {"name": name, "source_player_id": name.upper()}}
                        for side, name, _, _ in players],
        "stats": stats,
    }


@pytest.fixture
def league(tmp_path):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path / "players.db")
    create_tables()
    # Ace plays for Alpha throughout; Mover plays for Alpha, then moves to Beta.
    save_game_bundle(_game("E1", "2026-10-01", "Alpha", "Beta", [("home", "Ace", 30, 6), ("home", "Mover", 10, 1),
                                                                  ("away", "Bo", 40, 5)]))
    save_game_bundle(_game("E2", "2026-10-08", "Beta", "Alpha", [("away", "Ace", 20, 4), ("home", "Bo", 40, 5)]))
    save_game_bundle(_game("E3", "2026-10-15", "Beta", "Alpha", [("home", "Mover", 25, 2), ("away", "Ace", 25, 5)]))
    conn = db.get_connection()
    ids = dict(conn.execute("SELECT name, id FROM teams").fetchall())
    ids.update(conn.execute("SELECT name, id FROM players").fetchall())
    conn.close()
    yield ids
    db.DATABASE_FILE = original


def test_lines_and_possessions_on_the_floor(league):
    games = load_all_games()
    lines, _ = load_player_lines(games)
    first = {line.player_id: line for line in lines[min(lines)]}
    ace = first[league["Ace"]]
    # Alpha's box has only 40 minutes in this test league (under 3/4 of 200), so the full 200 is used:
    # 30 minutes of 200, x5 players, x 81 possessions.
    assert (ace.minutes, ace.counts["fg2_made"], ace.game_possessions) == (30, 6, pytest.approx(81))
    assert ace.possessions == pytest.approx(30 / 200 * 5 * 81)


def test_the_walk_projects_from_earlier_games_only(league):
    games = load_all_games()
    lines, positions = load_player_lines(games)
    seen = [(game.start_time[:10], line.player_id, projection) for _, game, line, projection
            in walk_players(games, lines, positions)]
    first_day = [p for day, _, p in seen if day == "2026-10-01"]
    assert first_day == [None, None, None]  # nothing known before the first game
    ace_third = next(p for day, player, p in seen if day == "2026-10-15" and player == league["Ace"])
    assert ace_third.games == 2 and ace_third.league_games == 2
    assert 20 < ace_third.minutes < 30


def test_game_player_picks(league):
    clear_cache()
    found = game_player_picks("euroleague", "E3")  # Beta (Mover) at home to Alpha (Ace)
    assert found.names == {league["Beta"]: "Beta", league["Alpha"]: "Alpha"}
    home = {row.name: row for row in found.players["home"]}
    away = {row.name: row for row in found.players["away"]}
    # Mover still counts as Alpha's: before this game his latest one was for them (a signing shows after his first game).
    assert sorted(home) == ["Bo"] and sorted(away) == ["Ace", "Mover"]
    ace = {m.market: m for m in away["Ace"].markets}
    # His two earlier games, latest first: 4 and 6 two-pointers, so 8 and 12 points.
    assert ace["points"].last_games == [8, 12] and ace["points"].season_average == 10
    assert ace["points"].versus == [8, 12]  # both against Beta
    assert away["Ace"].games == 2 and away["Ace"].note == "Only 2 games this season: a rough guess."
    assert away["Ace"].injury is None
    assert found.picks == []  # too few games, and no spread yet in a three-game league
    assert found.out_from == "report" and found.missing == {"home": [], "away": []}
    assert away["Mover"].everyone_minutes is None  # nobody missing: nothing moved
    # Alpha's players face Beta's defence: what Beta allowed in its two earlier games, per position and market.
    beta = found.allows["away"]
    assert beta["games"] == 2
    # (This league only has 2-pointers: markets nobody gets are left out.)
    assert {(a.position, a.market) for a in beta["items"]} == {(p, "points") for p in ("Guard", "Forward", "Center")}
    assert ace["points"].without_opponent is None or ace["points"].without_opponent != ace["points"].mean
    assert game_player_picks("euroleague", "NOPE") is None


def test_what_if_he_is_out(league):
    clear_cache()
    found = game_player_picks("euroleague", "E3", out=[league["Ace"]])
    assert found.out_from == "page"
    assert [row.name for row in found.players["away"]] == ["Mover"]
    (ace,) = found.missing["away"]
    # He played both of Alpha's games (presence 1): the model hands out its share of his minutes, all to Mover.
    assert (ace.name, ace.note) == ("Ace", None)
    assert ace.handed_out == pytest.approx(DEFAULT_SETTINGS.absence_minutes * ace.minutes, abs=0.1)
    (mover,) = found.players["away"]
    assert mover.minutes == pytest.approx(min(MAX_MINUTES, mover.everyone_minutes + ace.handed_out), abs=0.1)
    points = next(m for m in mover.markets if m.market == "points")
    assert points.everyone_mean < points.mean  # more minutes, more points at his own rate
    nobody = game_player_picks("euroleague", "E3", out=[])
    assert nobody.out_from == "page" and nobody.missing == {"home": [], "away": []}
    assert sorted(row.name for row in nobody.players["away"]) == ["Ace", "Mover"]


def test_an_uncertain_player_without_a_bookmakers_line_counts_as_out(league, monkeypatch):
    conn = db.get_connection()
    conn.execute(INJURIES_TABLE_SQL)
    ace, mover = league["Ace"], league["Mover"]
    with conn:
        conn.execute("""INSERT INTO fixtures (season_id, source, source_game_id, start_time, home_team_id, away_team_id)
                        SELECT season_id, source, 'E4', '2026-10-22T18:00:00Z', ?, ? FROM games LIMIT 1""",
                     (league["Alpha"], league["Beta"]))
        conn.execute("INSERT INTO injuries VALUES (?, ?, 'questionable', '', '2026-10-21T10:00:00Z', 'basketnews', 'x')",
                     (ace, league["Alpha"]))
    conn.close()
    clear_cache()
    monkeypatch.setattr(picks_module, "PRICED_TEAMMATES", 1)

    def missing(player_id, hours=1, **more):
        read = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
        odds = PlayerOdds(read, [_offer(4.5, 1.9, 1.9, player_id=player_id)])
        return [m.name for m in game_player_picks("euroleague", "E4", odds=odds, **more).missing["home"]]

    assert game_player_picks("euroleague", "E4").missing["home"] == []  # no lines at all say nothing
    assert missing(mover) == ["Ace"]  # his teammate is priced, he isn't
    assert missing(ace) == []  # priced: expected to play
    assert missing(league["Bo"]) == []  # only the other team is priced so far
    assert missing(mover, hours=30) == []  # old lines
    # Through the API the lines come from this PC's file; the public site never uses them.
    odds = PlayerOdds(datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), [_offer(4.5, 1.9, 1.9, player_id=mover)])
    monkeypatch.setattr(api_main, "player_odds", lambda *_: odds)
    for kind in ("players", "projection"):
        body = TestClient(app).get(f"/previews/euroleague/E4/{kind}").json()
        assert [(m["player"]["name"], m["status"]) for m in body["home"]["missing"]] == [("Ace", "questionable")]
    with monkeypatch.context() as public:
        public.setenv("SPORTS_API_KEY", "test-key")
        body = TestClient(app).get("/previews/euroleague/E4/players", headers={"X-API-Key": "test-key"}).json()
        assert body["home"]["missing"] == [] and body["picks"] == [] and body["far_off"] == []
    assert missing(mover, removed=[ace]) == [] and missing(mover, out=[]) == []  # the reader knows better


def test_my_own_changes_to_the_injury_report(league):
    conn = db.get_connection()
    conn.execute(INJURIES_TABLE_SQL)
    with conn:
        conn.execute("""INSERT INTO fixtures (season_id, source, source_game_id, start_time, home_team_id, away_team_id)
                        SELECT season_id, source, 'E4', '2026-10-22T18:00:00Z', ?, ? FROM games LIMIT 1""",
                     (league["Alpha"], league["Beta"]))
        conn.execute("INSERT INTO injuries VALUES (?, ?, 'out', '', '2026-10-21T10:00:00Z', 'basketnews', 'https://basketnews.com/x')",
                     (league["Bo"], league["Beta"]))
    conn.close()
    clear_cache()
    client = TestClient(app)

    def missing(kind, query="", game="E4"):
        response = client.get(f"/previews/euroleague/{game}/{kind}{query}")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["out_from"] == "report"
        return {side: [(m["player"]["name"], m["status"]) for m in body[side]["missing"]] for side in ("home", "away")}, body

    ace, bo = league["Ace"], league["Bo"]
    for kind in ("players", "projection"):
        assert missing(kind)[0] == {"home": [], "away": [("Bo", "out")]}
        assert missing(kind, f"?add={ace}")[0] == {"home": [("Ace", "out")], "away": [("Bo", "out")]}
        assert missing(kind, f"?add={ace}&remove={bo}")[0] == {"home": [("Ace", "out")], "away": []}
        assert missing(kind, "?add=99999")[0] == {"home": [], "away": [("Bo", "out")]}  # nobody of these teams
        assert missing(kind, f"?add={ace}", game="E3")[0] == {"home": [], "away": []}  # already played: nothing to change
        assert client.get(f"/previews/euroleague/E4/{kind}?add=ace").status_code == 422
    factors = missing("projection", f"?add={ace}&remove={bo}")[1]["factors"]
    assert "Alpha, marked out by you: Ace." in factors["home"]
    assert not any("injury report" in s for s in factors["away"])
    # Nothing was stored: the next reader gets the report as it is.
    assert missing("players")[0] == {"home": [], "away": [("Bo", "out")]}
    clear_cache()


def test_a_missing_scorer_moves_the_team_projection(league, monkeypatch):
    # From 0 points up, so the test league's modest scorers count (the real line is for top scorers).
    monkeypatch.setitem(projections.LEAGUE_SETTINGS, "euroleague", replace(
        projections.LEAGUE_SETTINGS["euroleague"], absence_from=0, absence_own=0.5, absence_opponent=0.25))
    clear_cache()
    client = TestClient(app)
    plain = client.get("/previews/euroleague/E3/projection").json()  # played: no report, nobody missing
    out = client.get(f"/previews/euroleague/E3/projection?out={league['Ace']}").json()
    assert plain["out_from"] == "report" and plain["away"]["missing"] == [] and plain["away"]["absence_points"] == 0
    assert out["out_from"] == "page"
    (ace,) = out["away"]["missing"]
    assert ace["player"]["name"] == "Ace" and ace["presence"] == 1 and ace["note"] is None
    assert ace["points"] > 5 and ace["value"] == pytest.approx(ace["points"], abs=0.06)
    # Alpha (away) scores half his points less, Beta a quarter of them more.
    assert out["away"]["absence_points"] == pytest.approx(-0.5 * ace["points"], abs=0.1)
    assert out["home"]["absence_points"] == pytest.approx(0.25 * ace["points"], abs=0.1)
    before, after = plain["periods"][0], out["periods"][0]
    assert after["away"] == pytest.approx(before["away"] - 0.5 * ace["points"], abs=0.1)
    assert after["margin"] == pytest.approx(before["margin"] + 0.75 * ace["points"], abs=0.15)
    assert any("Missing players" in m for m in out["method"])
    clear_cache()


def test_blowout_risk_reaches_the_page(league, monkeypatch):
    # Half of every player's minutes above 18 off, whatever the margin (the test league's games are close).
    monkeypatch.setattr(player_projections.PlayerModel, "blowout_share", lambda self, margin: 0.0 if margin is None else 0.5)
    clear_cache()
    found = TestClient(app).get("/previews/euroleague/E3/players?out=").json()
    alpha = found["away"]
    assert alpha["blowout"]["share"] == 0.5 and alpha["blowout"]["margin"] == -found["home"]["blowout"]["margin"]
    rows = alpha["players"] + found["home"]["players"]
    assert any(row["blowout_minutes"] for row in rows)  # Ace's 25 or so
    for row in rows:
        if row["minutes"] + (row["blowout_minutes"] or 0) > 18:
            # What came off is half of what was above 18.
            assert row["blowout_minutes"] == pytest.approx((row["minutes"] + row["blowout_minutes"] - 18) / 2, abs=0.1)
        else:
            assert row["blowout_minutes"] is None
    assert any("Blowout risk" in m for m in found["method"])
    clear_cache()


def test_roster_leaves_out_players_who_moved(league):
    conn = db.get_connection()
    try:
        alpha = roster(conn, league["Alpha"], "2026-27", "2026-12-01")
        beta = roster(conn, league["Beta"], "2026-27", "2026-12-01")
        before_move = roster(conn, league["Alpha"], "2026-27", "2026-10-10")
    finally:
        conn.close()
    assert [name for _, name in alpha] == ["Ace"]
    assert sorted(name for _, name in beta) == ["Bo", "Mover"]
    assert [name for _, name in before_move] == ["Ace", "Mover"]  # most minutes first
