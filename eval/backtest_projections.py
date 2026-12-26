"""Backtest the game projections: how far off were they, and did the lines hit?

    python -m eval.backtest_projections            # every league, the report + data/projections/backtest.json
    python -m eval.backtest_projections --tune     # also try other settings (picked on older seasons only)
    python -m eval.backtest_projections --tune-absences   # the missing-player weights, picked the same way
    python -m eval.backtest_projections --tune-factors    # the Four Factors blend, picked the same way
    python -m eval.backtest_projections --nba      # the NBA alone, into data/projections/backtest_nba.json

Every played game is projected from the games before it only, as if it were the
day of the game (analysis/projections.walk). Then the result is compared:
- the average miss (MAE) for each team's points, the total and the margin, next to
  a plain baseline (each team's season-to-date points scored and allowed, averaged);
- how often the projected winner won;
- the suggested lines (analysis/projections.suggest, 75% each): how often they hit.
  If the model is honest, about 75%. The line numbers come from the model itself,
  not from a bookmaker (no bookmaker odds history is available).

Games count once both teams have MIN_SEASON_GAMES earlier games that season
(earlier games still feed the ratings). The newest season is the honest test:
with --tune, settings are compared on the older seasons only.

Missing players: each team's regulars who didn't play count as missing, as if the
injury report had said so (the player model's walk finds them, with their presence
and projected points: analysis/player_projections.walk_players). The projections
are scored with them counted (analysis/projections.with_absences); --no-absences
scores the ratings alone.
"""
import argparse
import itertools
import json
from dataclasses import asdict
from pathlib import Path

from dataclasses import replace

from analysis.player_projections import load_player_lines, walk_players
from analysis.projections import (LEAGUE_SETTINGS, PERIOD_NAMES, Settings, load_all_games, load_games,
                                  suggest, walk_all, with_absences)
from database.db import NBA

MIN_SEASON_GAMES = 3
OUTPUT = Path(__file__).resolve().parent.parent / "data" / "projections" / "backtest.json"
NBA_OUTPUT = OUTPUT.with_name("backtest_nba.json")


def _won(line, game):
    """Did a suggested line win? None for a push (can't happen with .5 lines) or a missing period."""
    if line.period == "game":
        h, a = game.home_points, game.away_points
    elif line.period in game.periods:
        h, a = game.periods[line.period]
    else:
        return None
    if line.kind == "total":
        return (h + a > line.line) if line.side == "over" else (h + a < line.line)
    if line.kind == "team_total":
        team, direction = line.side.split("_")
        points = h if team == "home" else a
        return points > line.line if direction == "over" else points < line.line
    margin = h - a if line.side == "home" else a - h
    if line.kind == "handicap":
        return margin + line.line > 0
    return margin > 0  # winner


def backtest(competition, settings=None, games=None):
    """{season: metrics} for one league. Without `games`, every league is walked together
    (form and rest then include the other leagues' games)."""
    if games is not None:
        return backtest_all({competition: games}, {competition: settings or LEAGUE_SETTINGS[competition]})[competition]
    return backtest_all(load_all_games(competition), {**LEAGUE_SETTINGS, **({competition: settings} if settings else {})})[competition]


def load_absences(games_by_competition):
    """{(game_id, team_id): [Absence]}: each team's regulars who missed each played game, as the player model
    counts them (presence, projected minutes and points before the game)."""
    lines, positions = load_player_lines(games_by_competition)
    found = {}
    for _ in walk_players(games_by_competition, lines, positions, absences=found):
        pass
    return found


def backtest_all(games_by_competition, settings_by_competition=None, lines=True, absences=None):
    """{competition: {season: metrics}}, all leagues walked together in date order. absences: load_absences()'s
    {(game_id, team_id): [Absence]}, counted in every projection; None: the ratings alone."""
    results = {c: {} for c in games_by_competition}
    for competition, model, game, projection in walk_all(games_by_competition, settings_by_competition):
        if projection is None:
            continue
        if absences is not None:
            projection = with_absences(projection, absences.get((game.game_id, game.home_id), ()),
                                       absences.get((game.game_id, game.away_id), ()))
        seasons = results[competition]
        home, away = projection.home, projection.away
        # Baseline: season-to-date averages (before this game), when both teams have games.
        base = None
        h_hist = [g for g in model.history.get(game.home_id, []) if g[0] == game.season]
        a_hist = [g for g in model.history.get(game.away_id, []) if g[0] == game.season]
        if min(home.games, away.games) < MIN_SEASON_GAMES or projection.sds.get(("game", "total")) is None:
            continue
        avg = lambda hist, i: sum(g[i] for g in hist) / len(hist)  # noqa: E731
        base_home = (avg(h_hist, 2) + avg(a_hist, 3)) / 2
        base_away = (avg(a_hist, 2) + avg(h_hist, 3)) / 2
        base = (base_home, base_away)

        s = seasons.setdefault(game.season, {"games": 0, "team_points": 0.0, "total": 0.0, "margin": 0.0,
                                             "base_team_points": 0.0, "base_total": 0.0, "base_margin": 0.0,
                                             "winner_right": 0, "lines": {}, "winner_bins": {},
                                             "absences": [0, 0.0, 0.0, 0.0, 0.0]})
        s["games"] += 1
        ph, pa = projection.means[("game", "home")], projection.means[("game", "away")]
        h, a = game.home_points, game.away_points
        s["team_points"] += (abs(h - ph) + abs(a - pa)) / 2
        s["total"] += abs(h + a - ph - pa)
        s["margin"] += abs(h - a - (ph - pa))
        s["base_team_points"] += (abs(h - base[0]) + abs(a - base[1])) / 2
        s["base_total"] += abs(h + a - sum(base))
        s["base_margin"] += abs(h - a - (base[0] - base[1]))
        s["winner_right"] += (ph > pa) == (h > a)
        moved = [t for t in projection.absences.values() if t.value > 0]
        if moved:  # games where a missing scorer moved the numbers: their misses, and without the absences
            shift_h = sum(t.own if side == "home" else t.opponent for side, t in projection.absences.items())
            shift_a = sum(t.own if side == "away" else t.opponent for side, t in projection.absences.items())
            tally = s["absences"]
            tally[0] += 1
            tally[1] += abs(h - a - (ph - pa))
            tally[2] += abs(h - a - (ph - shift_h - pa + shift_a))
            tally[3] += abs(h + a - ph - pa)
            tally[4] += abs(h + a - (ph - shift_h + pa - shift_a))
        p_home = projection.probability("game", "winner", "home")
        if p_home is not None:
            p_fav = max(p_home, 1 - p_home)
            band = f"{int(p_fav * 10) * 10}-{int(p_fav * 10) * 10 + 10}%"
            b = s["winner_bins"].setdefault(band, [0, 0])
            b[0] += 1
            b[1] += (p_home >= 0.5) == (h > a)
        for line in suggest(projection) if lines else []:
            won = _won(line, game)
            if won is None:
                continue
            key = f"{line.period}:{line.kind}"
            tally = s["lines"].setdefault(key, [0, 0, 0.0])  # bets, wins, sum of probabilities
            tally[0] += 1
            tally[1] += won
            tally[2] += line.probability
    return {c: _finish(seasons) for c, seasons in results.items()}


def _finish(seasons):
    for s in seasons.values():
        n = s["games"]
        for k in ("team_points", "total", "margin", "base_team_points", "base_total", "base_margin"):
            s[k] = round(s[k] / n, 2)
        s["winner_pct"] = round(100 * s.pop("winner_right") / n, 1)
        games, margin, margin_before, total, total_before = s.pop("absences")
        s["absence_games"] = {"games": games} if not games else {
            "games": games, "margin": round(margin / games, 2), "margin_without": round(margin_before / games, 2),
            "total": round(total / games, 2), "total_without": round(total_before / games, 2)}
        s["lines"] = {k: {"bets": b, "hit_pct": round(100 * w / b, 1), "expected_pct": round(100 * p / b, 1)}
                      for k, (b, w, p) in sorted(s["lines"].items())}
        s["winner_bins"] = {k: {"games": g, "right_pct": round(100 * r / g, 1)}
                            for k, (g, r) in sorted(s["winner_bins"].items())}
        all_bets = sum(v["bets"] for v in s["lines"].values())
        s["all_lines"] = {"bets": all_bets, "hit_pct": round(
            sum(v["bets"] * v["hit_pct"] for v in s["lines"].values()) / all_bets, 1) if all_bets else None}
    return dict(sorted(seasons.items()))


def tune_form(games_by_competition):
    """Form, venue-form and rest weights (shared by every league) with the smallest margin miss
    on every league's seasons but the newest. Returns (miss, {competition: Settings}, table)."""
    table, best = [], None
    for form_weight, venue_weight, rest in itertools.product((0, 0.25, 0.5, 0.75), (0, 0.25, 0.5), (0, 1.5, 3)):
        settings = {c: replace(LEAGUE_SETTINGS[c], form_weight=form_weight, venue_weight=venue_weight,
                               rest_penalty=rest) for c in games_by_competition}
        results = backtest_all(games_by_competition, settings, lines=False)
        older = [s for seasons in results.values() for name, s in seasons.items() if name != max(seasons)]
        newest = [seasons[max(seasons)] for seasons in results.values() if seasons]
        miss = sum(s["margin"] * s["games"] for s in older) / sum(s["games"] for s in older)
        new_miss = sum(s["margin"] * s["games"] for s in newest) / sum(s["games"] for s in newest)
        table.append((form_weight, venue_weight, rest, round(miss, 3), round(new_miss, 3)))
        if best is None or miss < best[0]:
            best = (miss, settings)
    return best[0], best[1], table


def _older_miss(results, keys=("margin", "total")):
    """The misses in `keys` added up, averaged over every league's games but the newest season's; and the same
    for the newest season."""
    older = [s for seasons in results.values() for name, s in seasons.items() if name != max(seasons)]
    newest = [seasons[max(seasons)] for seasons in results.values() if seasons]

    def average(rows):
        return sum(sum(s[k] for k in keys) * s["games"] for s in rows) / sum(s["games"] for s in rows)

    return average(older), average(newest)


def tune_absences(games_by_competition, absences):
    """The missing-player weights (shared by every league) with the smallest margin + total miss on every
    league's seasons but the newest. Returns (miss, {competition: Settings}, table)."""
    table, best = [], None
    for start, own, opponent in itertools.product((8, 10, 12, 14), (0, 0.25, 0.5, 0.65, 0.8, 1.0), (0, 0.25, 0.5)):
        settings = {c: replace(LEAGUE_SETTINGS[c], absence_from=start, absence_own=own, absence_opponent=opponent)
                    for c in games_by_competition}
        results = backtest_all(games_by_competition, settings, lines=False, absences=absences)
        miss, new_miss = _older_miss(results)
        margin, new_margin = _older_miss(results, ("margin",))
        total, new_total = _older_miss(results, ("total",))
        table.append((start, own, opponent, round(miss, 3), round(new_miss, 3), round(margin, 3), round(new_margin, 3),
                      round(total, 3), round(new_total, 3)))
        if best is None or miss < best[0] - 1e-9:
            best = (miss, settings)
    return best[0], best[1], table


# (factor_total_weight, factor_margin_weight, shoot_prior, defence_shoot_prior)
FACTOR_GRID = [(0.0, 0.0, 1, 1)] + [(wt, wm, shoot, defence) for wt, wm, shoot, defence in itertools.product(
    (0.5, 0.75, 1.0), (0.0, 0.25, 0.5), (2, 4, 8), (1, 2, 4))]


def tune_factors(games_by_competition, absences, grid=FACTOR_GRID):
    """The Four Factors blend (shared by every league) with the smallest margin + total miss on every league's
    seasons but the newest. Returns (miss, {competition: Settings}, table); each table row also has every
    league's newest-season margin and total."""
    table, best = [], None
    for total_weight, margin_weight, shoot, defence in grid:
        settings = {c: replace(LEAGUE_SETTINGS[c], factor_total_weight=total_weight,
                               factor_margin_weight=margin_weight, shoot_prior=shoot, defence_shoot_prior=defence)
                    for c in games_by_competition}
        results = backtest_all(games_by_competition, settings, lines=False, absences=absences)
        miss, new_miss = _older_miss(results)
        margin, new_margin = _older_miss(results, ("margin",))
        total, new_total = _older_miss(results, ("total",))
        leagues = {c: (seasons[max(seasons)]["margin"], seasons[max(seasons)]["total"])
                   for c, seasons in results.items() if seasons}
        table.append((total_weight, margin_weight, shoot, defence, round(miss, 3), round(new_miss, 3), round(margin, 3),
                      round(new_margin, 3), round(total, 3), round(new_total, 3), leagues))
        if best is None or miss < best[0] - 1e-9:
            best = (miss, settings)
    return best[0], best[1], table


def tune(competition, games):
    """The settings with the smallest team-points miss on every season but the newest."""
    best = None
    for half_life, prior, previous in itertools.product((6, 12, 25), (3, 6, 10), (0.25, 0.5, 0.8)):
        settings = Settings(half_life, previous, prior)
        seasons = backtest(competition, settings, games)
        older = [s for name, s in seasons.items() if name != max(seasons)]
        if not older:
            continue
        miss = sum(s["team_points"] * s["games"] for s in older) / sum(s["games"] for s in older)
        if best is None or miss < best[0]:
            best = (miss, settings)
    return best


def report(results):
    lines = []
    for competition, r in results.items():
        lines.append(f"\n== {competition} (settings {r['settings']})")
        for season, s in r["seasons"].items():
            lines.append(f"  {season}: {s['games']} games | miss per team {s['team_points']} "
                         f"(baseline {s['base_team_points']}), total {s['total']} ({s['base_total']}), "
                         f"margin {s['margin']} ({s['base_margin']}) | winner {s['winner_pct']}% "
                         f"| 75% lines hit {s['all_lines']['hit_pct']}% of {s['all_lines']['bets']}")
            a = s.get("absence_games", {})
            if a.get("games"):
                lines.append(f"      a missing scorer moved {a['games']} games: margin miss {a['margin']} "
                             f"(without the absences {a['margin_without']}), total {a['total']} ({a['total_without']})")
            for key, v in s["lines"].items():
                period, kind = key.split(":")
                name = f"{PERIOD_NAMES[period] or 'game'} {kind.replace('_', ' ')}"
                lines.append(f"      {name:<28} {v['bets']:>5} bets  hit {v['hit_pct']:>5}%  (model said {v['expected_pct']}%)")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tune", action="store_true", help="try other rating settings, picked on older seasons")
    parser.add_argument("--tune-form", action="store_true",
                        help="try form, venue-form and rest weights, picked on older seasons")
    parser.add_argument("--tune-absences", action="store_true",
                        help="try the missing-player weights, picked on older seasons")
    parser.add_argument("--tune-factors", action="store_true",
                        help="try the Four Factors blend, picked on older seasons")
    parser.add_argument("--no-absences", action="store_true", help="score the ratings alone, nobody missing")
    parser.add_argument("--nba", action="store_true", help="the NBA instead of the European leagues")
    args = parser.parse_args()
    games = load_all_games(NBA if args.nba else None)
    output = NBA_OUTPUT if args.nba else OUTPUT
    absences = None if args.no_absences else load_absences(games)
    settings = {competition: LEAGUE_SETTINGS[competition] for competition in games}
    if args.tune:
        for competition in games:
            miss, settings[competition] = tune(competition, games[competition])
            print(f"{competition}: best settings on older seasons {settings[competition]} (team miss {miss:.2f})")
    if args.tune_form:
        miss, settings, table = tune_form(games)
        print("form  venue  rest | margin miss, older seasons | newest season")
        for row in sorted(table, key=lambda r: r[3]):
            print(f"{row[0]:>4} {row[1]:>6} {row[2]:>5} | {row[3]:>8} | {row[4]:>8}")
        print(f"best on older seasons: {next(iter(settings.values()))} (margin miss {miss:.3f})")
    if args.tune_absences:
        if absences is None:
            parser.error("--tune-absences needs the absences (leave out --no-absences)")
        miss, settings, table = tune_absences(games, absences)
        print("from   own  opp | margin + total, older | newest | margin older | newest | total older | newest")
        for row in sorted(table, key=lambda r: r[3]):
            print(f"{row[0]:>4} {row[1]:>5} {row[2]:>4} | {row[3]:>8} | {row[4]:>8} | {row[5]:>8} | {row[6]:>8} "
                  f"| {row[7]:>8} | {row[8]:>8}")
        best = next(iter(settings.values()))
        print(f"best on older seasons: from {best.absence_from}, own {best.absence_own}, "
              f"opponent {best.absence_opponent} (margin + total miss {miss:.3f})")
    if args.tune_factors:
        miss, settings, table = tune_factors(games, absences)
        print("total margin shoot def | margin + total, older | newest | margin older | newest | total older "
              "| newest | newest season per league (margin, total)")
        for row in sorted(table, key=lambda r: r[4]):
            print(f"{row[0]:>5} {row[1]:>6} {row[2]:>5} {row[3]:>3} | {row[4]:>8} | {row[5]:>8} | {row[6]:>8} "
                  f"| {row[7]:>8} | {row[8]:>8} | {row[9]:>8} | {row[10]}")
        best = next(iter(settings.values()))
        print(f"best on older seasons: total weight {best.factor_total_weight}, margin weight "
              f"{best.factor_margin_weight}, shooting prior x{best.shoot_prior}, "
              f"allowed shooting x{best.defence_shoot_prior} (margin + total miss {miss:.3f})")
    seasons = backtest_all(games, settings, absences=absences)
    results = {c: {"settings": asdict(settings[c]), "seasons": seasons[c]} for c in games}
    print(report(results))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(results, indent=1), encoding="utf-8")
    print(f"\nSaved {output}")


if __name__ == "__main__":
    main()
