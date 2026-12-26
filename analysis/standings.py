"""League tables from the regular season's results.

Euroleague and EuroCup teams are ranked by wins (then fewer losses); the Greek
league by league points: 2 for a win, 1 for a loss. Teams level on that are
separated close to the official tiebreakers: wins in the games between the
tied teams, then the point difference in those games, then the overall point
difference, then points scored. Whenever a step splits the tied teams, the
steps start again inside each smaller tie, using only the games among those
teams (a "mini-league"). The EuroCup plays in groups ('A', 'B', ...), so it
gets one table per group.

Two details match the official Euroleague table (checked against its standings
for 2026-27 round 15):
- Points for and against leave out overtime points (only regulation counts).
  The Greek games have no quarter scores here, so they keep their full scores.
- The head-to-head steps are used only once every pair of tied teams has
  played all its meetings (home and away); before that, the overall point
  difference decides.

The NBA has a table per conference and its own tiebreakers (analysis/nba.py); points include overtime,
as in its official tables.
"""
from dataclasses import dataclass, field

import database.db as db
from analysis.nba import TEAMS as NBA_TEAMS, Conferences
from analysis.schedule import check_league
from analysis.stat_query import LEAGUE_PAGES
from database.db import get_connection

LAST_GAMES = 5
MEETINGS = 2  # regular-season games between two teams (home and away) in all three leagues
POINTS_PER = {"greek_league": (2, 1)}  # (win, loss): ranked by league points instead of wins


@dataclass
class TeamRow:
    team_id: int
    team: str
    rank: int = 0
    played: int = 0
    wins: int = 0
    losses: int = 0
    points_for: int = 0
    points_against: int = 0
    home_wins: int = 0
    home_losses: int = 0
    away_wins: int = 0
    away_losses: int = 0
    league_points: int | None = None
    games_behind: float | None = None  # the NBA only, like the conference record
    conference_wins: int | None = None
    conference_losses: int | None = None
    results: list = field(default_factory=list)  # 'W' / 'L', oldest first

    @property
    def point_diff(self):
        return self.points_for - self.points_against

    @property
    def win_pct(self):
        return round(100 * self.wins / self.played, 1) if self.played else 0.0

    @property
    def last_games(self):
        return self.results[-LAST_GAMES:]

    @property
    def streak(self):
        """'W3' = three wins in a row; '' before the first game."""
        if not self.results:
            return ""
        last, count = self.results[-1], 0
        for result in reversed(self.results):
            if result != last:
                break
            count += 1
        return f"{last}{count}"


@dataclass
class Group:
    name: str | None  # None when the league plays as one table
    teams: list


@dataclass
class Standings:
    competition: str
    season: str
    games: int
    groups: list


def _games(conn, code, season):
    """(season name, [(group, home id, home, away id, away, home score, away score, home OT pts, away OT pts)])."""
    if season is None:
        row = conn.execute(
            """SELECT s.name FROM games g JOIN seasons s ON s.id = g.season_id
               JOIN competitions c ON c.id = s.competition_id
               WHERE c.source_competition_id = ? AND g.phase = 'regular_season'
               ORDER BY g.start_time DESC LIMIT 1""", (code,)).fetchone()
        if row is None:
            return None, []
        season = row[0]
    rows = conn.execute(
        """SELECT g.group_name, g.home_team_id, ht.name, g.away_team_id, at.name, g.home_score, g.away_score,
                  COALESCE((SELECT o.stat_value FROM game_stats o WHERE o.game_id = g.id AND o.team_id = g.home_team_id
                            AND o.entity_type = 'team' AND o.period = 'ot' AND o.stat_name = 'points'), 0),
                  COALESCE((SELECT o.stat_value FROM game_stats o WHERE o.game_id = g.id AND o.team_id = g.away_team_id
                            AND o.entity_type = 'team' AND o.period = 'ot' AND o.stat_name = 'points'), 0),
                  g.is_neutral_venue
           FROM games g JOIN seasons s ON s.id = g.season_id JOIN competitions c ON c.id = s.competition_id
           JOIN teams ht ON ht.id = g.home_team_id JOIN teams at ON at.id = g.away_team_id
           WHERE c.source_competition_id = ? AND s.name = ? AND g.phase = 'regular_season'
             AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL
           ORDER BY g.start_time, g.id""", (code, season)).fetchall()
    return season, rows


def _record(row, won, scored, allowed, side):
    """Add one game; scored/allowed are regulation points (overtime left out; not in the NBA).
    side: 'home', 'away' or None (neither record)."""
    row.played += 1
    row.points_for += scored
    row.points_against += allowed
    row.results.append("W" if won else "L")
    if won:
        row.wins += 1
    else:
        row.losses += 1
    if side is None:
        return
    setattr(row, f"{side}_{'wins' if won else 'losses'}", getattr(row, f"{side}_{'wins' if won else 'losses'}") + 1)


def _tiebreak(team_ids, games, rows):
    """team_ids in table order, all level on the main ranking.

    games: (home, away, home won, home regulation pts, away regulation pts).
    """
    if len(team_ids) <= 1:
        return list(team_ids)
    tied = set(team_ids)
    h2h_wins = dict.fromkeys(tied, 0)
    h2h_diff = dict.fromkeys(tied, 0)
    meetings = {}
    for home, away, home_won, home_points, away_points in games:
        if home in tied and away in tied:
            h2h_wins[home if home_won else away] += 1
            h2h_diff[home] += home_points - away_points
            h2h_diff[away] += away_points - home_points
            pair = frozenset((home, away))
            meetings[pair] = meetings.get(pair, 0) + 1
    all_met = all(meetings.get(frozenset((a, b)), 0) >= MEETINGS
                  for i, a in enumerate(team_ids) for b in team_ids[i + 1:])
    keys = [h2h_wins.get, h2h_diff.get] if all_met else []
    for key in (*keys, lambda t: rows[t].point_diff, lambda t: rows[t].points_for):
        values = sorted({key(t) for t in tied}, reverse=True)
        if len(values) > 1:  # this step splits them: settle each smaller tie on its own
            return [t for value in values for t in _tiebreak([t for t in team_ids if key(t) == value], games, rows)]
    return sorted(team_ids, key=lambda t: rows[t].team)


def _table(rows, games, points_per):
    def main_key(row):
        return row.league_points if points_per else row.wins

    ordered = []
    for value in sorted({main_key(r) for r in rows.values()}, reverse=True):
        level = [r for r in rows.values() if main_key(r) == value]
        if not points_per:  # same wins: fewer losses (games in hand don't count as losses)
            for losses in sorted({r.losses for r in level}):
                ordered += _tiebreak([r.team_id for r in level if r.losses == losses], games, rows)
        else:
            ordered += _tiebreak([r.team_id for r in level], games, rows)
    table = [rows[t] for t in ordered]
    for rank, row in enumerate(table, start=1):
        row.rank = rank
    return table


def standings(competition, season=None):
    """The regular-season table(s) of a league: this season by default, or e.g. season='2025-26'.

    None when the league has no regular-season results for that season.
    """
    check_league(competition)
    conn = get_connection(competition)
    try:
        season, games = _games(conn, LEAGUE_PAGES[competition], season)
        places = ({team_id: NBA_TEAMS[source_id] for team_id, source_id in conn.execute(
            "SELECT id, source_team_id FROM teams")} if competition == db.NBA else None)
    finally:
        conn.close()
    if not games:
        return None
    points_per = POINTS_PER.get(competition)
    by_group = {}  # group -> ({team id: TeamRow}, [(home, away, home pts, away pts)])
    for group, home_id, home, away_id, away, home_score, away_score, home_ot, away_ot, neutral in games:
        rows, results = by_group.setdefault(group, ({}, []))
        home_row = rows.setdefault(home_id, TeamRow(home_id, home))
        away_row = rows.setdefault(away_id, TeamRow(away_id, away))
        home_won = home_score > away_score
        home_points, away_points = int(home_score - home_ot), int(away_score - away_ot)
        sides = "home", "away"
        if competition == db.NBA:  # overtime points count, and a neutral floor is neither home nor away
            home_points, away_points = int(home_score), int(away_score)
            sides = (None, None) if neutral else sides
        _record(home_row, home_won, home_points, away_points, sides[0])
        _record(away_row, not home_won, away_points, home_points, sides[1])
        results.append((home_id, away_id, home_won, home_points, away_points))
    for rows, _ in by_group.values():
        for row in rows.values():
            if points_per:
                row.league_points = points_per[0] * row.wins + points_per[1] * row.losses
    if places:
        (rows, results), = by_group.values()
        conferences = Conferences(rows, results, places)
        return Standings(competition, season, len(games),
                         [Group(name, conferences.table(name)) for name in ("East", "West")])
    groups = [Group(name if len(by_group) > 1 else None, _table(rows, results, points_per))
              for name, (rows, results) in sorted(by_group.items(), key=lambda item: item[0] or "")]
    return Standings(competition, season, len(games), groups)
