"""Edges: where one team's attack meets a defence that lets exactly that through.

For each stat, team A's own number is compared with what team B allows (its
opponents' number in that stat), both against the league this season, in standard
deviations (z). An edge is when A is good at it AND B is bad at stopping it: both
z above EDGE_Z. A weakness is the opposite (A is poor at it and B stops it well).
The strength is the sum of the two z's. These are the reasons behind a projection;
they never change its numbers.

    team_edges("greek_league", "2026-27", olympiacos_id, paok_id)
"""
import math
from dataclasses import dataclass

from analysis.rankings import team_rankings

# Stats where one team's attack meets the other's defence. Turnovers: fewer is
# better for the attack, and a defence that forces few lets the attack keep the ball.
EDGE_STATS = {
    "off_rating": "points per 100 possessions",
    "points": "points",
    "efg_pct": "effective FG%",
    "ts_pct": "true shooting %",
    "fg2_pct": "2-point %",
    "fg3_pct": "3-point %",
    "fg3_made": "threes made",
    "ft_attempted": "free throws attempted",
    "ft_rate": "free throw rate",
    "offensive_rebounds": "offensive rebounds",
    "oreb_pct": "offensive rebound %",
    "second_chance_points": "second-chance points",
    "paint_points": "points in the paint",
    "fastbreak_points": "fast-break points",
    "points_off_turnovers": "points off turnovers",
    "assists": "assists",
    "turnovers": "turnovers",
    "tov_pct": "turnover %",
    "total_rebounds": "rebounds",
    "fouls_received": "fouls drawn",
    "points_first_half": "1st-half points",
    "points_second_half": "2nd-half points",
    "points_q1": "1st-quarter points",
    "points_q2": "2nd-quarter points",
    "points_q3": "3rd-quarter points",
    "points_q4": "4th-quarter points",
}
LOWER_IS_BETTER = {"turnovers", "tov_pct"}
PERCENT = {"efg_pct", "ts_pct", "fg2_pct", "fg3_pct", "oreb_pct", "tov_pct"}
# Which edges matter for which bet: the points ones for totals and handicaps.
SCORING = {"off_rating", "points", "efg_pct", "ts_pct", "fg2_pct", "fg3_pct", "fg3_made", "ft_attempted",
           "ft_rate", "offensive_rebounds", "oreb_pct", "second_chance_points", "paint_points",
           "fastbreak_points", "points_off_turnovers", "turnovers", "tov_pct"}
PERIOD_STATS = {"first_half": "points_first_half", "second_half": "points_second_half",
                "q1": "points_q1", "q2": "points_q2", "q3": "points_q3", "q4": "points_q4"}
EDGE_Z = 0.5
MIN_GAMES = 4


@dataclass
class Edge:
    stat: str
    label: str
    attacker: str
    defender: str
    attacker_value: float
    attacker_rank: int  # 1 = best attack in the league at this
    defender_value: float  # what the defender allows
    defender_rank: int  # 1 = the defence that allows the most of it (worst at stopping it)
    team_count: int
    attacker_games: int
    defender_games: int
    strength: float  # z(attack) + z(defence allows); negative = a weakness

    @property
    def text(self):
        def shown(v):
            return f"{v:.1f}%" if self.stat in PERCENT else f"{v:.1f}"

        if self.strength >= 0:
            return (f"{self.attacker} {self.label} {shown(self.attacker_value)} ({_ordinal(self.attacker_rank)} "
                    f"best of {self.team_count}), {self.defender} allows {shown(self.defender_value)} "
                    f"({_ordinal(self.defender_rank)} worst) - {self.attacker_games} and {self.defender_games} games")
        worst = self.team_count + 1 - self.attacker_rank
        best_d = self.team_count + 1 - self.defender_rank
        return (f"{self.attacker} {self.label} only {shown(self.attacker_value)} ({_ordinal(worst)} worst of "
                f"{self.team_count}), {self.defender} allows {shown(self.defender_value)} ({_ordinal(best_d)} best)"
                f" - {self.attacker_games} and {self.defender_games} games")


def _ordinal(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _spread(values):
    mean = sum(values) / len(values)
    sd = math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1)) if len(values) > 1 else 0
    return mean, sd


def team_edges(competition, season, attacker_id, defender_id, own=None, allowed=None):
    """Every stat's Edge for attacker_id against defender_id, strongest first (weaknesses last).

    own/allowed: this season's team_rankings with side 'team' and 'opponent', when
    the caller already has them (a game needs both directions).
    """
    own = own or team_rankings(None, season=season, competition=competition, side="team")
    allowed = allowed or team_rankings(None, season=season, competition=competition, side="opponent")
    a, d = own.row(attacker_id), allowed.row(defender_id)
    if a is None or d is None or a.games < MIN_GAMES or d.games < MIN_GAMES:
        return []
    edges = []
    for stat, label in EDGE_STATS.items():
        if stat not in own.stats or stat not in allowed.stats:
            continue
        mine, theirs = a.values.get(stat), d.values.get(stat)
        own_values = [r.values[stat] for r in own.teams if r.values.get(stat) is not None]
        allowed_values = [r.values[stat] for r in allowed.teams if r.values.get(stat) is not None]
        if mine is None or theirs is None or len(own_values) < 4:
            continue
        sign = -1 if stat in LOWER_IS_BETTER else 1
        (mean_o, sd_o), (mean_a, sd_a) = _spread(own_values), _spread(allowed_values)
        if not sd_o or not sd_a:
            continue
        z_attack, z_defence = sign * (mine - mean_o) / sd_o, sign * (theirs - mean_a) / sd_a
        if not ((z_attack > EDGE_Z and z_defence > EDGE_Z) or (z_attack < -EDGE_Z and z_defence < -EDGE_Z)):
            continue
        attack_rank = 1 + sum(1 for v in own_values if sign * v > sign * mine)
        defence_rank = 1 + sum(1 for v in allowed_values if sign * v > sign * theirs)
        edges.append(Edge(stat, label, a.team, d.team, mine, attack_rank, theirs, defence_rank,
                          len(own.teams), a.games, d.games, round(z_attack + z_defence, 2)))
    edges.sort(key=lambda e: -abs(e.strength) if e.strength > 0 else 100 - abs(e.strength))
    return edges
