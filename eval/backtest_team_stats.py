"""Backtest the team stat projections (rebounds, threes, assists...): how far off, and did the picks hit?

    python -m eval.backtest_team_stats           # the report + data/projections/team_stats_backtest.json
    python -m eval.backtest_team_stats --nba     # the NBA alone (..._nba.json)
    python -m eval.backtest_team_stats --tune    # try other settings, picked on the seasons before the newest only

Every played game is projected from the games before it only (analysis/team_stat_model.walk). Games count once both
teams have MIN_SEASON_GAMES earlier games that season. The miss is compared with always saying the league's average
and with the plain average of what a team gets and its opponent allows this season.
"""
import argparse
import itertools
import json
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

from analysis.projections import cached_games, cached_replay
from analysis.team_stat_model import (DEFAULT, STATS, StatSettings, load_team_stats, picks, settings_for, walk, won)
from database.db import NBA

MIN_SEASON_GAMES = 3
OUTPUT = Path(__file__).resolve().parent.parent / "data" / "projections" / "team_stats_backtest.json"
NBA_OUTPUT = OUTPUT.with_name("team_stats_backtest_nba.json")
GRID = [StatSettings(*x) for x in itertools.product((12, 25, 50), (3, 6, 12, 24), (6, 12, 24, 48))]
WORKERS = 3


def _data(competition):
    return cached_games(competition), load_team_stats(competition), cached_replay("9999", competition)[1]


def _games(competition, settings=None, spreads=True):
    """walk(), for the games that count; yields each team's season so far too: {team: [games, {stat: [got, allowed]}]}."""
    so_far = {}
    for name, _model, game, found, real in walk(*_data(competition), settings, spreads=spreads):
        teams = [so_far.setdefault((name, game.season, t), [0, defaultdict(lambda: [0, 0])])
                 for t in (game.home_id, game.away_id)]
        if min(t[0] for t in teams) >= MIN_SEASON_GAMES:
            yield name, game, found, real, teams
        for team, own, other in ((teams[0], real[0], real[1]), (teams[1], real[1], real[0])):
            team[0] += 1
            for stat in STATS:
                team[1][stat][0] += own.get(stat, 0)
                team[1][stat][1] += other.get(stat, 0)


def misses(competition, settings=None):
    """{(stat, season): (games, team miss, total miss)}."""
    sums = defaultdict(lambda: [0, 0.0, 0.0])
    for _name, game, found, (home, away), _ in _games(competition, settings, spreads=False):
        for stat, p in found.items():
            if stat in home and stat in away:
                s = sums[(stat, game.season)]
                s[0] += 1
                s[1] += (abs(home[stat] - p.home) + abs(away[stat] - p.away)) / 2
                s[2] += abs(home[stat] + away[stat] - p.home - p.away)
    return {key: tuple(s) for key, s in sums.items()}


def _score(result, stat, newest, new):
    rows = [v for (s, season), v in result.items() if s == stat and (season == newest) == new]
    games = sum(r[0] for r in rows)
    return sum(r[1] for r in rows) / games, sum(r[2] for r in rows) / games


def tune(competition):
    tries = [{stat: s for stat in STATS} for s in GRID]
    with ProcessPoolExecutor(WORKERS) as pool:
        results = dict(zip(GRID, pool.map(partial(misses, competition), tries)))
    newest = max(season for _, season in results[GRID[0]])
    for stat in STATS:
        def total(s, new=False):
            team, both = _score(results[s], stat, newest, new)
            return team + both / 2
        best = min(GRID, key=total)
        print(f'    "{stat}": StatSettings({best.half_life}, {best.own}, {best.allowed}),  # older seasons '
              f"{total(DEFAULT):.3f} -> {total(best):.3f}, {newest} {total(DEFAULT, True):.3f} -> {total(best, True):.3f}")


def report(competition):
    """{league: {season: {"games", "stats": {stat: misses}, "picks": {kind: [picks, won, chance]}, ...}}}"""
    out = {}
    for name, game, found, (home, away), teams in _games(competition):
        s = out.setdefault(name, {}).setdefault(game.season, {"games": 0, "stats": {}, "picks": {}, "bold": {}})
        s["games"] += 1
        for stat, p in found.items():
            if stat not in home or stat not in away:
                continue
            row = s["stats"].setdefault(stat, [0, 0.0, 0.0, 0.0, 0.0])
            h, a = home[stat], away[stat]
            (hn, hs), (an, as_) = teams
            plain = ((hs[stat][0] / hn + as_[stat][1] / an) / 2, (as_[stat][0] / an + hs[stat][1] / hn) / 2)
            row[0] += 1
            row[1] += (abs(h - p.home) + abs(a - p.away)) / 2
            row[2] += (abs(h - plain[0]) + abs(a - plain[1])) / 2
            row[3] += (abs(h - p.usual) + abs(a - p.usual)) / 2
            row[4] += h + a - p.home - p.away
            for pick in picks(p):
                hit = won(pick, home, away)
                keys = [("picks", pick.kind if pick.kind == "most" else "over_under"), ("picks", f"{stat} {pick.kind}")]
                if pick.kind == "most":
                    keys.append(("bold", f"most {int(pick.probability * 10) * 10}%"))
                else:
                    keys.append(("bold", f"over_under {min(int(pick.stands_out * 4) / 4, 1.0):.2f}"))
                for group, key in keys:
                    t = s[group].setdefault(key, [0, 0, 0.0])
                    t[0], t[1], t[2] = t[0] + 1, t[1] + hit, t[2] + pick.probability
    return out


def show(results):
    for league, seasons in results.items():
        for season, s in sorted(seasons.items()):
            print(f"\n{league} {season}: {s['games']} games")
            for stat, (n, model, plain, usual, bias) in s["stats"].items():
                print(f"  {stat:20} miss per team {model / n:5.2f} | season averages {plain / n:5.2f} | league average "
                      f"{usual / n:5.2f} | total bias {bias / n:+.2f}")
            for group in ("picks", "bold"):
                for key, (n, hit, chance) in sorted(s[group].items()):
                    print(f"  {key:32} {hit}/{n} = {hit / n:.1%} (said {chance / n:.1%})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--nba", action="store_true")
    parser.add_argument("--tune", action="store_true")
    args = parser.parse_args()
    group = NBA if args.nba else None
    if args.tune:
        tune(group)
    else:
        found = report(group)
        show(found)
        path = NBA_OUTPUT if args.nba else OUTPUT
        path.write_text(json.dumps(found, indent=1), encoding="utf-8")
        print(f"\nSaved to {path}")
