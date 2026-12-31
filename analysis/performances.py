"""Notable performances: the best single-game player lines of a league's latest round (round_leaders)
or of a whole season (season_leaders).

The latest round is the round of the newest loaded game in the competition, so
during a round it is the one being played (e.g. "Round 15, 7 of 10 games
played"), and in the summer it is the last round of the season just ended.
Games without a round number (the Greek playoffs) are grouped by phase and the
last ROUNDLESS_WINDOW instead.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import database.db as db
from analysis.schedule import check_league
from analysis.stat_query import LEAGUE_PAGES, QueryError
from database.db import get_connection

LEADER_STATS = ("points", "pir", "total_rebounds", "assists")  # one top list each
NBA_LEADER_STATS = ("points", "efficiency", "total_rebounds", "assists")  # the NBA has no PIR
ROUNDLESS_WINDOW = timedelta(days=7)
MAX_LIMIT = 10


@dataclass
class Line:
    """One player's game."""
    game_id: int
    start_time: str
    player_id: int
    player: str
    team_id: int
    team: str
    opponent_id: int
    opponent: str
    home: bool
    team_score: int | None
    opponent_score: int | None
    stats: dict  # the league's leader stats and minutes -> value (None when the source has no value)


@dataclass
class RoundLeaders:
    competition: str
    season: str
    phase: str | None  # None: a whole season
    round_number: int | None
    games_played: int
    games_in_round: int | None  # None when the round's size is unknown (no round number)
    first_game: str  # start time of the round's first played game
    last_game: str
    leaders: dict = field(default_factory=dict)  # leader stat -> [Line], best first


def leader_stats(competition):
    return NBA_LEADER_STATS if competition == db.NBA else LEADER_STATS


def _round_games(conn, code):
    """(season name, season id, phase, round number, [game ids]) of the latest round, or None."""
    latest = conn.execute(
        """SELECT s.name, g.season_id, g.phase, g.round_number, g.start_time
           FROM games g JOIN seasons s ON s.id = g.season_id JOIN competitions c ON c.id = s.competition_id
           WHERE c.source_competition_id = ? ORDER BY g.start_time DESC, g.id DESC LIMIT 1""", (code,)).fetchone()
    if latest is None:
        return None
    season, season_id, phase, round_number, start = latest
    if round_number is not None:
        rows = conn.execute("""SELECT id FROM games WHERE season_id = ? AND phase IS ? AND round_number = ?""",
                            (season_id, phase, round_number)).fetchall()
    else:
        since = (datetime.strptime(start, "%Y-%m-%dT%H:%M:%SZ") - ROUNDLESS_WINDOW).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows = conn.execute("""SELECT id FROM games WHERE season_id = ? AND phase IS ? AND round_number IS NULL
                               AND start_time > ?""", (season_id, phase, since)).fetchall()
    return season, season_id, phase, round_number, [r[0] for r in rows]


def _games_still_to_play(conn, season_id, phase, round_number):
    """Fixtures of the round that aren't loaded as games yet."""
    return conn.execute(
        """SELECT COUNT(*) FROM fixtures f WHERE f.season_id = ? AND f.phase IS ? AND f.round_number = ?
           AND NOT EXISTS (SELECT 1 FROM games g WHERE g.source = f.source AND g.source_game_id = f.source_game_id)""",
        (season_id, phase, round_number)).fetchone()[0]


def _lines(conn, game_ids, leaders):
    line_stats = (*leaders, "minutes")
    marks = ", ".join("?" * len(game_ids))
    pivot = ", ".join(f"MAX(CASE WHEN gs.stat_name = '{s}' THEN gs.stat_value END)" for s in line_stats)
    rows = conn.execute(
        f"""SELECT gs.game_id, g.start_time, gs.player_id, p.name, gs.team_id, t.name,
                   g.home_team_id, ht.name, g.away_team_id, at.name, g.home_score, g.away_score, {pivot}
            FROM game_stats gs JOIN games g ON g.id = gs.game_id
            JOIN players p ON p.id = gs.player_id JOIN teams t ON t.id = gs.team_id
            JOIN teams ht ON ht.id = g.home_team_id JOIN teams at ON at.id = g.away_team_id
            WHERE gs.entity_type = 'player' AND gs.period = 'match' AND gs.game_id IN ({marks})
              AND gs.stat_name IN ({", ".join("?" * len(line_stats))})
            GROUP BY gs.game_id, gs.player_id, gs.team_id""", [*game_ids, *line_stats]).fetchall()
    lines = []
    for (game_id, start, player_id, player, team_id, team, home_id, home_name, away_id, away_name,
         home_score, away_score, *values) in rows:
        home = team_id == home_id
        lines.append(Line(game_id, start, player_id, player, team_id, team,
                          away_id if home else home_id, away_name if home else home_name, home,
                          home_score if home else away_score, away_score if home else home_score,
                          dict(zip(line_stats, values))))
    return lines


def _check(competition, limit):
    check_league(competition)
    if not 1 <= limit <= MAX_LIMIT:
        raise QueryError(f"limit must be between 1 and {MAX_LIMIT}.")


def _leaders(lines, limit, stats):
    """{stat: its `limit` best lines}. Ties keep the higher PIR (NBA: efficiency) first, then the player's name (then the earlier
    game), so the order never changes between calls."""
    def best(stat):
        played = [line for line in lines if line.stats[stat] is not None]
        played.sort(key=lambda line: (-line.stats[stat], -(line.stats[stats[1]] or 0), line.player, line.start_time))
        return played[:limit]

    return {stat: best(stat) for stat in stats}


def _best_games(conn, season_id, limit, stats):
    """The ids of the season's games that can hold one of its `limit` best lines of a stat: every game with a
    value as high as the limit-th best. Reading a season's 9,000 lines in full would take much longer."""
    values = {stat: [] for stat in stats}
    # CROSS JOIN and + keep SQLite on the season's games: by stat name it would read that stat of every season.
    for stat, value, game_id in conn.execute(
            f"""SELECT gs.stat_name, gs.stat_value, gs.game_id FROM games g CROSS JOIN game_stats gs
                WHERE g.season_id = ? AND gs.game_id = g.id AND gs.entity_type = 'player' AND gs.period = 'match'
                  AND +gs.stat_name IN ({", ".join("?" * len(stats))}) AND gs.stat_value IS NOT NULL""",
            (season_id, *stats)):
        values[stat].append((value, game_id))
    found = set()
    for pairs in values.values():
        pairs.sort(reverse=True)
        if pairs:
            lowest = pairs[:limit][-1][0]
            found |= {game_id for value, game_id in pairs if value >= lowest}
    return sorted(found)


def season_leaders(competition, season=None, limit=5):
    """The season's top `limit` player games for each of LEADER_STATS, every phase, or None without games.

    season: e.g. '2011-12'; the league's newest by default."""
    _check(competition, limit)
    stats = leader_stats(competition)
    conn = get_connection(competition)
    try:
        row = conn.execute(
            """SELECT s.name, s.id, COUNT(*), MIN(g.start_time), MAX(g.start_time)
               FROM games g JOIN seasons s ON s.id = g.season_id JOIN competitions c ON c.id = s.competition_id
               WHERE c.source_competition_id = ? AND (? IS NULL OR s.name = ?)
               GROUP BY s.id ORDER BY s.name DESC LIMIT 1""", (LEAGUE_PAGES[competition], season, season)).fetchone()
        if row is None:
            return None
        name, season_id, games, first, last = row
        ids = _best_games(conn, season_id, limit, stats)
        lines = _lines(conn, ids, stats) if ids else []
    finally:
        conn.close()
    return RoundLeaders(competition, name, None, None, games, None, first, last,
                        _leaders(lines, limit, stats))


def best_games(competition, stat, season=None, limit=5):
    """(season, the season's `limit` best player lines in one stat, every phase); (season, []) without games."""
    _check(competition, limit)
    value = leader_stats(competition)[1]
    stats = (stat, value) if stat != value else (stat, "points")
    conn = get_connection(competition)
    try:
        row = conn.execute(
            """SELECT s.name, s.id FROM games g JOIN seasons s ON s.id = g.season_id
               JOIN competitions c ON c.id = s.competition_id
               WHERE c.source_competition_id = ? AND (? IS NULL OR s.name = ?)
               GROUP BY s.id ORDER BY s.name DESC LIMIT 1""", (LEAGUE_PAGES[competition], season, season)).fetchone()
        if row is None:
            return season, []
        ids = _best_games(conn, row[1], limit, (stat,))
        lines = _lines(conn, ids, stats) if ids else []
    finally:
        conn.close()
    return row[0], _leaders(lines, limit, stats)[stat]


def round_leaders(competition, limit=5):
    """The latest round's top `limit` player games for each of LEADER_STATS, or None if no games are loaded.

    Ties keep the higher PIR first, then the player's name, so the order never changes between calls.
    """
    _check(competition, limit)
    stats = leader_stats(competition)
    conn = get_connection(competition)
    try:
        found = _round_games(conn, LEAGUE_PAGES[competition])
        if found is None:
            return None
        season, season_id, phase, round_number, game_ids = found
        to_play = None if round_number is None else _games_still_to_play(conn, season_id, phase, round_number)
        lines = _lines(conn, game_ids, stats)
        starts = [s for (s,) in conn.execute(
            f"SELECT start_time FROM games WHERE id IN ({', '.join('?' * len(game_ids))}) ORDER BY start_time",
            game_ids)]
    finally:
        conn.close()

    return RoundLeaders(competition, season, phase, round_number, len(game_ids),
                        None if to_play is None else len(game_ids) + to_play, starts[0], starts[-1],
                        _leaders(lines, limit, stats))
