"""Teams that are like a given team on a few stats ("teams like Virtus: pace and threes allowed").

    similar_teams("Virtus Bologna", [("pace", "team"), ("fg3_attempted", "opponent")],
                  season="2026-27", count=5)

Each stat comes from team_rankings (side "team": the team's own number, "opponent":
what it allowed). The stats have different spreads (pace moves by ~1 between teams,
threes allowed by ~3), so each gap is divided by that stat's standard deviation
across the league before the gaps are combined: otherwise the stat with the widest
spread would decide alone. The distance is the usual straight-line one:

    distance = sqrt(sum(((team value - reference value) / standard deviation) ** 2))

The `count` closest teams are returned, nearest first, after the reference team
itself (distance 0). The numbers are the season to date, not as of each game.
"""
from dataclasses import dataclass, field
from math import sqrt
from statistics import pstdev

from analysis.stat_query import QueryError

SIDES = ("team", "opponent")
MIN_COUNT, MAX_COUNT = 2, 10
MAX_STATS = 4


@dataclass
class SimilarTeam:
    team_id: int
    team: str
    values: dict = field(default_factory=dict)  # label ("pace", "fg3_attempted allowed") -> value
    distance: float = 0.0


@dataclass
class Similarity:
    reference: SimilarTeam
    teams: list  # SimilarTeam, nearest first; the reference is not in it
    labels: list  # in the order the stats were asked
    season: str = None
    reference_excluded: bool = False  # the reference is in `exclude` (e.g. the player's own team)

    def team_ids(self):
        """The reference and the similar teams: the opponents that count."""
        return [self.reference.team_id] + [t.team_id for t in self.teams]

    def describe(self):
        """'Virtus Bologna (pace 76.6, fg3_attempted allowed 27.4): Real Madrid (77.4, 27.8), ...'"""
        def shown(team):
            return ", ".join(f"{team.values[k]:g}" for k in self.labels)

        named = ", ".join(f"{k} {self.reference.values[k]:g}" for k in self.labels)
        others = ", ".join(f"{t.team} ({shown(t)})" for t in self.teams)
        return f"{self.reference.team} ({named}): {others}"


def label(stat, side):
    return stat if side == "team" else f"{stat} allowed"


def nearest(values, reference_id, count, exclude=()):
    """[(team_id, distance)] of the `count` teams closest to the reference, nearest first.

    values: {team_id: {label: value}}; a team missing any value is left out.
    exclude: team ids that may never be picked (the reference is never picked either).
    A stat on which every team is equal tells nothing apart, so it is skipped.
    """
    labels = list(values[reference_id])
    complete = {tid: v for tid, v in values.items() if all(v.get(k) is not None for k in labels)}
    if reference_id not in complete:
        raise QueryError("The reference team has no value for every stat asked.")
    spreads = {k: pstdev([v[k] for v in complete.values()]) for k in labels}
    used = [k for k in labels if spreads[k] > 0]
    reference = complete[reference_id]
    distances = []
    for team_id, v in complete.items():
        if team_id == reference_id or team_id in exclude:
            continue
        gap = sqrt(sum(((v[k] - reference[k]) / spreads[k]) ** 2 for k in used))
        distances.append((team_id, gap))
    distances.sort(key=lambda pair: (pair[1], pair[0]))
    return distances[:count]


def similar_teams(team, stats, season, competition="euroleague", phase=None, count=5, exclude=()):
    """The reference team and the `count` teams most like it (a Similarity).

    team: a name (resolved like everywhere else). stats: [(stat, side)], 1-4 of them,
    stat from the team rankings, side "team" or "opponent". exclude: team ids never
    picked (e.g. a player's own team); the reference stays in Similarity.reference.
    """
    from analysis.rankings import RANKABLE_TEAM_STATS, team_rankings
    from analysis.stat_query import _resolve, league_connection, own_stats
    from database.aliases import resolve_team

    stats = [(own_stats([stat], competition)[0], side) for stat, side in stats]
    if not 1 <= len(stats) <= MAX_STATS:
        raise QueryError(f"Name 1 to {MAX_STATS} stats to compare teams on.")
    if len(set(stats)) != len(stats):
        raise QueryError("Each stat and side may be listed only once.")
    for stat, side in stats:
        if stat not in RANKABLE_TEAM_STATS and stat != "efficiency":
            raise QueryError(f"Can't compare teams on {stat}.")
        if side not in SIDES:
            raise QueryError("side must be 'team' or 'opponent'.")
    if not MIN_COUNT <= count <= MAX_COUNT:
        raise QueryError(f"count must be {MIN_COUNT} to {MAX_COUNT}.")

    conn = league_connection(competition)
    try:
        reference_id, reference_name = _resolve(lambda t: resolve_team(t, conn), team, "team")
    finally:
        conn.close()

    values, names = {}, {}
    for side in SIDES:
        asked = [stat for stat, s in stats if s == side]
        if not asked:
            continue
        ranked = team_rankings(asked, season=season, phase=phase, side=side, competition=competition)
        for row in ranked.teams:
            names[row.team_id] = row.team
            for stat in asked:
                values.setdefault(row.team_id, {})[label(stat, side)] = row.values[stat]
    labels = [label(stat, side) for stat, side in stats]
    values = {tid: {k: v.get(k) for k in labels} for tid, v in values.items()}
    if reference_id not in values:
        raise QueryError(f"{reference_name} has no games in {season} to compare with.")
    picked = nearest(values, reference_id, count, exclude)
    return Similarity(
        reference=SimilarTeam(reference_id, reference_name, values[reference_id]),
        teams=[SimilarTeam(tid, names[tid], values[tid], round(gap, 2)) for tid, gap in picked],
        labels=labels,
        season=season,
        reference_excluded=reference_id in exclude,
    )
