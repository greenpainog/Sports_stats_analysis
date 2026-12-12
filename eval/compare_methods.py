"""Our projection next to the "whiteboard" method, game by game, from the games before each game.

The whiteboard method (a common way to project a total): each team's offensive and defensive
efficiency (points scored and allowed per possession, this season so far) and possessions per game.

    A's points = average of  A's offence x A's possessions  and  B's defence x A's possessions

e.g. Boston 1.159 x 98.5 = 114.2 and Detroit's defence 1.054 x 98.5 = 103.8, so Boston about 109.0.

Ours uses the same pieces but: (1) adds attack and defence against the league average instead of
averaging them, (2) one possession count for the game from both teams' paces, (3) recent games
count more and a few games of league-average play are mixed in, (4) a home edge.

Rows:
  ours            the projection the app shows
  whiteboard      the method above, season-to-date averages, no home edge
  whiteboard+home the same plus the league's home edge
  average-of-ours our ratings and home edge, but A's offence and B's defence averaged (as the
                  whiteboard does) instead of added against the league average

Run: python -m eval.compare_methods [--competition euroleague] [--season 2026-27]
"""

import argparse
from dataclasses import dataclass, field

from analysis.projections import LEAGUE_SETTINGS, load_all_games, walk_all
from database.db import get_connection

MIN_SEASON_GAMES = 3
METHODS = ("ours", "whiteboard", "whiteboard+home", "average-of-ours")


def whiteboard_points(offence, pace, other_defence):
    """One team's points: the average of its offence and the other team's defence (points per possession),
    each times this team's possessions per game."""
    return (offence * pace + other_defence * pace) / 2


def season_so_far(history, season):
    """(offence, defence, pace) per possession from this season's earlier games, or None."""
    games = [g for g in history if g[0] == season]
    if len(games) < MIN_SEASON_GAMES:
        return None
    poss = sum(g[1] for g in games)
    return sum(g[2] for g in games) / poss, sum(g[3] for g in games) / poss, poss / len(games)


@dataclass
class Tally:
    games: int = 0
    team: float = 0.0
    total: float = 0.0
    total_bias: float = 0.0
    margin: float = 0.0
    winner: int = 0
    rounds: dict = field(default_factory=dict)  # round -> [games, team miss, total miss]
    misses: list = field(default_factory=list)  # per game: (team miss, total miss, margin miss)

    def add(self, home, away, game, label):
        h, a = game.home_points, game.away_points
        team, total, margin = (abs(h - home) + abs(a - away)) / 2, abs(h + a - home - away), abs(h - a - (home - away))
        self.games += 1
        self.team += team
        self.total += total
        self.total_bias += h + a - home - away
        self.margin += margin
        self.winner += (home > away) == (h > a)
        r = self.rounds.setdefault(label, [0, 0.0, 0.0])
        r[0] += 1
        r[1] += team
        r[2] += total
        self.misses.append((team, total, margin))

    def row(self):
        n = self.games
        return (f"team {self.team / n:5.2f} | total {self.total / n:5.2f} (actual minus projected {self.total_bias / n:+5.2f})"
                f" | margin {self.margin / n:5.2f} | winner {100 * self.winner / n:4.1f}%")


def _rounds(game_ids):
    """game id -> "R07" (regular season) or the phase and round, e.g. "PO 2"."""
    conn = get_connection()
    try:
        rows = conn.execute(f"SELECT id, round_number, phase FROM games WHERE id IN ({','.join('?' * len(game_ids))})",
                            list(game_ids)).fetchall()
    finally:
        conn.close()
    regular = (None, "RS", "regular_season")
    return {gid: (f"R{rnd:02d}" if phase in regular and rnd is not None else f"{phase} {rnd}")
            for gid, rnd, phase in rows}


def compare(competition, season, games_by_competition=None):
    """{method: Tally} over the league's season, every game projected from the games before it."""
    games_by_competition = games_by_competition or load_all_games()
    rounds = _rounds([g.game_id for g in games_by_competition[competition] if g.season == season] or [0])
    tallies = {m: Tally() for m in METHODS}
    for comp, model, game, projection in walk_all(games_by_competition, LEAGUE_SETTINGS):
        if comp != competition or game.season != season or projection is None:
            continue
        home = season_so_far(model.history.get(game.home_id, []), season)
        away = season_so_far(model.history.get(game.away_id, []), season)
        if home is None or away is None:
            continue
        label = rounds.get(game.game_id, game.start_time[:10])
        tallies["ours"].add(projection.means[("game", "home")], projection.means[("game", "away")], game, label)

        wb_home = whiteboard_points(home[0], home[2], away[1])
        wb_away = whiteboard_points(away[0], away[2], home[1])
        tallies["whiteboard"].add(wb_home, wb_away, game, label)

        league = projection.league
        edge = 0 if game.neutral else league.home_edge * (home[2] + away[2]) / 2 / 100 / 2
        tallies["whiteboard+home"].add(wb_home + edge, wb_away - edge, game, label)

        h, a, poss = projection.home, projection.away, projection.possessions
        e = 0 if game.neutral else league.home_edge / 2
        tallies["average-of-ours"].add(((h.offence + a.defence) / 2 + e) * poss / 100,
                                       ((a.offence + h.defence) / 2 - e) * poss / 100, game, label)
    return tallies


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--competition", default="euroleague")
    parser.add_argument("--season", default="2026-27")
    args = parser.parse_args()
    tallies = compare(args.competition, args.season)
    n = tallies["ours"].games
    print(f"{args.competition} {args.season}: {n} games (both teams with {MIN_SEASON_GAMES}+ games this season)")
    print("Average miss in points (lower is better):")
    for method, t in tallies.items():
        print(f"  {method:<16} {t.row()}")
    ours, wb = tallies["ours"].misses, tallies["whiteboard"].misses
    print("\nGame by game, which was closer (ours / whiteboard / tie):")
    for i, name in enumerate(("team points", "total", "margin")):
        closer = sum(o[i] < w[i] - 1e-9 for o, w in zip(ours, wb))
        further = sum(o[i] > w[i] + 1e-9 for o, w in zip(ours, wb))
        print(f"  {name:<12} {closer} / {further} / {n - closer - further}")
    print("\nBy round, average miss (team points | total):")
    o_rounds, w_rounds = tallies["ours"].rounds, tallies["whiteboard"].rounds
    for label in sorted(o_rounds):
        count, ot, oto = o_rounds[label]
        _, wt, wto = w_rounds[label]
        mark = "ours" if ot < wt else "whiteboard" if wt < ot else "tie"
        print(f"  {label:<6} {count:>2} games | ours {ot / count:5.1f} | {oto / count:5.1f}"
              f"   whiteboard {wt / count:5.1f} | {wto / count:5.1f}   closer on team points: {mark}")


if __name__ == "__main__":
    main()
