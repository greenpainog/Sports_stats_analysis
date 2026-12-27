"""Backtest the player projections: how far off were they, and did their chances come true?

    python -m eval.backtest_player_projections            # the report + data/projections/player_backtest.json
    python -m eval.backtest_player_projections --tune     # also pick the settings (on older seasons only)
    python -m eval.backtest_player_projections --nba      # the NBA alone, into player_backtest_nba.json

Every played game is replayed in date order (analysis/player_projections.walk_players): each player
who played is projected from his earlier games only, as on the day. Then:
- the average miss (MAE) of each market, next to a plain baseline: his average so far this season
  (every league), the number a bookmaker's line usually sits near;
- calibration: a line at that baseline (rounded to x.5), the model's chance of the over, and how
  often the over came in, by band of chance. An honest model's 70% comes in about 70% of the time;
- picks: the side the model favours, by how strongly, and how often it won;
- the same again for the player-games where his team was missing a regular ("with_absences": the
  regulars who didn't play, as if the injury report was right), where absences can earn their place.
  Tuning the absences (2026-12-13, older seasons, then held on 2026-27): handing out a missing player's
  whole minutes, or sharing his shots, rebounds and assists among his teammates, made every league
  worse; a share of his minutes, mostly to his own position, made it better (see PlayerSettings).
  Who comes on when he sits (2026-12-18): half of those minutes by the play-by-play's replacements
  helped a little; moving teammates' output by their numbers with him on the bench did worse.
  The opponent (2026-12-13, the same way): what a team allows next to what its opponents usually
  get, by position, helped every season; a player's own games against the opponent didn't.

Counted: players with MIN_GAMES games this season before the game and MIN_MINUTES minutes a game,
the ones bookmakers price. No bookmaker line history exists, so the baseline stands in for the line.
The newest season is the honest test: --tune compares settings on the older seasons only, then fits
each market's pull toward 50-50 (CHANCE_SHRINK) on the same seasons.
"""
import argparse
import json
import math
from dataclasses import asdict, replace
from pathlib import Path

from analysis.player_projections import (DEFAULT_SETTINGS, MARKETS, PICK_MARKETS, load_floor_time,
                                         load_player_lines,
                                         market_value, season_average_pick, settings_for, walk_players)
from analysis.projections import load_all_games
from database.db import NBA

MIN_GAMES = 3
MIN_MINUTES = 15
TEST_SEASON = "2026-27"
KEY_MARKETS = ("minutes", "points", "rebounds", "assists", "threes", "pra")
BANDS = [i / 10 for i in range(11)]
PICK_BANDS = ((0.55, 0.60), (0.60, 0.65), (0.65, 0.70), (0.70, 1.01))
SHRINKS = tuple(round(0.5 + 0.05 * i, 2) for i in range(11))  # 0.5 ... 1.0
OUTPUT = Path(__file__).resolve().parent.parent / "data" / "projections" / "player_backtest.json"
NBA_OUTPUT = OUTPUT.with_name("player_backtest_nba.json")
# Each knob's candidates for --tune (one knob at a time, twice round).
CANDIDATES = {
    "blowout_weight": (0, 0.01, 0.02, 0.03),
    "blowout_from": (0, 3, 5, 8),
    "blowout_pivot": (15, 18, 21),
    "minutes_half_life": (4, 6, 8, 12, 20),
    "rate_half_life": (10, 20, 30, 50, 80),
    "other_league_minutes": (0.1, 0.3, 0.6, 1.0),
    "other_league_rates": (0.4, 0.7, 1.0),
    "previous_season": (0.25, 0.5, 0.75),
    "other_team_minutes": (0.1, 0.3, 0.6),
    "other_team_rates": (0.4, 0.7, 1.0),
    "minutes_prior_games": (0.5, 1, 2, 4),
    "prior_possessions": (20, 60, 120, 200),
    "pace_weight": (0.0, 0.5, 1.0),
    "absence_minutes": (0.0, 0.5, 1.0),
    "absence_rates": (0.0, 0.5, 1.0),
    "absence_replacement": (0.0, 0.25, 0.5, 0.75, 1.0),
    "opponent_weight": (0.0, 0.5, 0.75, 1.0),
    "opponent_prior": (50, 150, 300),
    "position_prior": (150, 500, 1500),
    "h2h_weight": (0.0, 0.5, 1.0),
}


class _Tally:
    def __init__(self, shrink):
        self.shrink = shrink
        self.pairs = {m: [] for m in MARKETS}  # (the curve's own chance, over?) for fitting the shrink
        self.count = 0
        self.model = {m: 0.0 for m in KEY_MARKETS + MARKETS}
        self.base = {m: 0.0 for m in KEY_MARKETS + MARKETS}
        self.bands = {m: [[0, 0.0, 0] for _ in BANDS[:-1]] for m in MARKETS}  # [lines, chance sum, overs]
        self.picks = {m: [[0, 0.0, 0] for _ in PICK_BANDS] for m in MARKETS}  # [picks, chance sum, wins]
        self.rule = {"over": [0, 0.0, 0], "under": [0, 0.0, 0]}  # the page's picks (season_average_pick)

    def add(self, projection, line, baseline):
        self.count += 1
        self.model["minutes"] += abs(line.minutes - projection.minutes)
        self.base["minutes"] += abs(line.minutes - baseline["minutes"])
        for market in MARKETS:
            actual = market_value(market, line.counts)
            self.model[market] += abs(actual - projection.means[market])
            self.base[market] += abs(actual - baseline[market])
            line_at = math.floor(baseline[market]) + 0.5
            raw = projection.chance(market, line_at, shrink={})
            if raw is None:
                continue
            over = actual > line_at
            self.pairs[market].append((raw, over))
            chance = 0.5 + self.shrink.get(market, 1.0) * (raw - 0.5)
            band = self.bands[market][min(int(chance * 10), 9)]
            band[0], band[1], band[2] = band[0] + 1, band[1] + chance, band[2] + over
            sure, won = (chance, over) if chance >= 0.5 else (1 - chance, not over)
            for i, (low, high) in enumerate(PICK_BANDS):
                if low <= sure < high:
                    pick = self.picks[market][i]
                    pick[0], pick[1], pick[2] = pick[0] + 1, pick[1] + sure, pick[2] + won
            if market in PICK_MARKETS:
                found = season_average_pick(projection, market, baseline[market], self.shrink)
                if found:
                    side, line_at, chance = found
                    rule = self.rule[side]
                    won = actual > line_at if side == "over" else actual < line_at
                    rule[0], rule[1], rule[2] = rule[0] + 1, rule[1] + chance, rule[2] + won

    def summary(self, affected=None):
        """The tally's numbers; `affected`: the _Tally of the player-games with a teammate missing."""
        if not self.count:
            return None
        n = self.count
        markets = {}
        for market in KEY_MARKETS + MARKETS:
            if market in markets:
                continue
            entry = {"mae": round(self.model[market] / n, 2), "base_mae": round(self.base[market] / n, 2)}
            if market in self.bands:
                bands = self.bands[market]
                lines = sum(b[0] for b in bands)
                if lines:
                    entry["calibration_error"] = round(100 * sum(abs(b[1] - b[2]) for b in bands) / lines, 1)
                    entry["bands"] = [{"from": BANDS[i], "lines": b[0], "expected_pct": round(100 * b[1] / b[0], 1),
                                       "over_pct": round(100 * b[2] / b[0], 1)} for i, b in enumerate(bands) if b[0]]
                    entry["picks"] = [{"from": low, "picks": p[0], "expected_pct": round(100 * p[1] / p[0], 1),
                                       "hit_pct": round(100 * p[2] / p[0], 1)}
                                      for (low, _), p in zip(PICK_BANDS, self.picks[market]) if p[0]]
            markets[market] = entry
        picks = sum(r[0] for r in self.rule.values())
        rule = None
        if picks:
            rule = {"picks": picks, "overs": self.rule["over"][0], "unders": self.rule["under"][0],
                    "expected_pct": round(100 * sum(r[1] for r in self.rule.values()) / picks, 1),
                    "hit_pct": round(100 * sum(r[2] for r in self.rule.values()) / picks, 1)}
        result = {"player_games": n, "markets": markets, "page_picks": rule}
        if affected is not None and affected.count:
            part = affected.summary()
            result["with_absences"] = {"player_games": part["player_games"], "page_picks": part["page_picks"],
                                       "markets": {m: {k: v for k, v in part["markets"][m].items() if k != "bands"}
                                                   for m in KEY_MARKETS}}
        return result


def backtest(settings=DEFAULT_SETTINGS, data=None, shrink=None, pairs=None):
    """{competition: {season: summary}} for these settings. data: (games, lines, positions, expected, floor),
    shared across calls (expected fills on the first). shrink: each market's pull toward 50-50
    (the settings' own by default). pairs: a dict to fill with {(competition, season): {market: [(chance, over)]}}."""
    games, lines, positions, expected, floor = data if data is not None else load_data()
    shrink = {market: settings.shrink(market) for market in MARKETS} if shrink is None else shrink
    tallies, affected = {}, {}
    so_far = {}  # (player_id, season) -> [games, minutes, *market totals]
    for competition, game, line, projection in walk_players(games, lines, positions, settings, expected=expected,
                                                                    floor=floor):
        key = (line.player_id, game.season)
        totals = so_far.get(key)
        if projection is not None and totals and totals[0] >= MIN_GAMES and totals[1] / totals[0] >= MIN_MINUTES \
                and projection.variances.get("points") is not None:
            n = totals[0]
            baseline = {"minutes": totals[1] / n, **{m: totals[2 + i] / n for i, m in enumerate(MARKETS)}}
            tallies.setdefault((competition, game.season), _Tally(shrink)).add(projection, line, baseline)
            if projection.absence:
                affected.setdefault((competition, game.season), _Tally(shrink)).add(projection, line, baseline)
        if totals is None:
            totals = so_far[key] = [0, 0.0] + [0.0] * len(MARKETS)
        totals[0] += 1
        totals[1] += line.minutes
        for i, market in enumerate(MARKETS):
            totals[2 + i] += market_value(market, line.counts)
    if pairs is not None:
        pairs.update({key: tally.pairs for key, tally in tallies.items()})
    result = {}
    for (competition, season), tally in sorted(tallies.items()):
        summary = tally.summary(affected.get((competition, season)))
        if summary:
            result.setdefault(competition, {})[season] = summary
    return result


def load_data(competition=None):
    games = load_all_games(competition)
    lines, positions = load_player_lines(games)
    return games, lines, positions, {}, load_floor_time(games)


def score(result, seasons):
    """Lower is better: the model's MAE over the baseline's, averaged over KEY_MARKETS, weighted by
    player-games, in these seasons only."""
    total = weight = 0.0
    for by_season in result.values():
        for season, summary in by_season.items():
            if season not in seasons:
                continue
            n = summary["player_games"]
            ratios = [summary["markets"][m]["mae"] / summary["markets"][m]["base_mae"] for m in KEY_MARKETS
                      if summary["markets"][m]["base_mae"]]
            total += n * sum(ratios) / len(ratios)
            weight += n
    return total / weight if weight else float("inf")


def tune(data, rounds=2, start=DEFAULT_SETTINGS):
    """One knob at a time, on the seasons before TEST_SEASON; returns (settings, score)."""
    seasons = {s for by_season in backtest(start, data).values() for s in by_season if s != TEST_SEASON}
    best = start
    best_score = score(backtest(best, data), seasons)
    print(f"start: {best_score:.4f}")
    for _ in range(rounds):
        changed = False
        for knob, values in CANDIDATES.items():
            for value in values:
                if getattr(best, knob) == value:
                    continue
                trial = replace(best, **{knob: value})
                trial_score = score(backtest(trial, data), seasons)
                if trial_score < best_score - 1e-4:
                    best, best_score, changed = trial, trial_score, True
                    print(f"  {knob} = {value}: {trial_score:.4f}")
        if not changed:
            break
    return best, best_score


def fit_shrink(pairs, seasons):
    """{market: the pull toward 50-50 with the lowest log loss} over these seasons' (chance, over) pairs."""
    fitted = {}
    for market in MARKETS:
        items = [pair for (_, season), by_market in pairs.items() if season in seasons for pair in by_market[market]]
        if not items:
            continue

        def loss(k):
            return -sum(math.log(max(1e-9, (0.5 + k * (p - 0.5)) if over else (0.5 - k * (p - 0.5))))
                        for p, over in items)

        fitted[market] = min(SHRINKS, key=lambda k: (loss(k), -k))  # a tie keeps the curve's own chance
    return fitted


def report(result):
    for competition, by_season in result.items():
        for season, summary in by_season.items():
            print(f"\n{competition} {season}: {summary['player_games']} player-games")
            print(f"  {'market':24s} {'MAE':>6s} {'base':>6s} {'better':>7s} {'calib':>6s}   picks 55-60 / 60-65 / 65-70 / 70+ (hit% vs expected%)")
            for market, m in summary["markets"].items():
                better = 100 * (1 - m["mae"] / m["base_mae"]) if m["base_mae"] else 0
                picks = "  ".join(f"{p['picks']}: {p['hit_pct']:.0f}/{p['expected_pct']:.0f}" for p in m.get("picks", []))
                calib = f"{m['calibration_error']:5.1f}" if "calibration_error" in m else "     "
                print(f"  {market:24s} {m['mae']:6.2f} {m['base_mae']:6.2f} {better:6.1f}% {calib}   {picks}")
            rule = summary.get("page_picks")
            if rule:
                print(f"  the page's picks: {rule['picks']} ({rule['overs']} overs), hit {rule['hit_pct']}% "
                      f"vs said {rule['expected_pct']}%")
            part = summary.get("with_absences")
            if part:
                maes = "  ".join(f"{m} {v['mae']:.2f}/{v['base_mae']:.2f}" for m, v in part["markets"].items())
                print(f"  with a teammate missing: {part['player_games']} player-games; MAE model/base: {maes}")
                rule = part.get("page_picks")
                if rule:
                    print(f"    picks: {rule['picks']} ({rule['overs']} overs), hit {rule['hit_pct']}% "
                          f"vs said {rule['expected_pct']}%")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--tune", action="store_true", help="pick the settings on the older seasons first")
    parser.add_argument("--nba", action="store_true", help="the NBA instead of the European leagues")
    args = parser.parse_args()
    competition = NBA if args.nba else None
    output = NBA_OUTPUT if args.nba else OUTPUT
    data = load_data(competition)
    settings = settings_for(competition)
    shrink = {market: settings.shrink(market) for market in MARKETS}
    if args.tune:
        settings, _ = tune(data, start=settings)
        print(f"\npicked: {settings}")
        pairs = {}
        backtest(settings, data, shrink={}, pairs=pairs)
        shrink = fit_shrink(pairs, {season for _, season in pairs if season != TEST_SEASON})
        print(f"CHANCE_SHRINK = {shrink}")
    result = backtest(settings, data, shrink)
    report(result)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"settings": asdict(settings), "chance_shrink": shrink, "leagues": result}, indent=1),
                      encoding="utf-8")
    print(f"\nSaved {output}")


if __name__ == "__main__":
    main()
