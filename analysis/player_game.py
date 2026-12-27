"""One player's game, for the box score's player popup: his line, each quarter's line, his shots.

The game line comes from the box score (`game_stats`). Each quarter's line is
counted from his play-by-play events (as in ingestion/play_by_play.EVENT_STATS)
and his minutes from the stints, so it exists only for games with play-by-play
(not the Greek league's). Shots (`shots`: ingestion/shots.py, and the NBA's from
ingestion/nba_play_by_play.py) have their spot on the floor; the Greek league has none.
"""
from dataclasses import dataclass, field

from analysis.stat_query import LEAGUE_PAGES
from database.db import NBA, get_connection, league_file
from ingestion.play_by_play import (CLOCK_PROBLEM, EVENT_STATS, NBA_QUARTER_SECONDS, QUARTER_SECONDS, period_length,
                                    period_start)

LEAGUE = {code: name for name, code in LEAGUE_PAGES.items()}


@dataclass
class Shot:
    x: int  # cm from the basket, sideways
    y: int  # cm from the basket, towards half court
    value: int  # 2 or 3
    made: bool
    period: int  # 1-4, 5+ for overtimes
    clock: str | None  # time left in the period, "09:42"
    zone: str | None


@dataclass
class PlayerGame:
    game_id: int
    competition: str
    season: str
    start_time: str
    player_id: int
    player: str
    team_id: int
    team: str
    opponent_id: int
    opponent: str
    venue: str  # 'home', 'away' or 'neutral'
    team_score: int | None
    opponent_score: int | None
    started: bool | None
    stats: dict  # the box score line
    periods: list = field(default_factory=list)  # [(period, {stat: value})], empty without play-by-play
    shots: list = field(default_factory=list)  # [Shot], empty without a shot list


def _period_lines(conn, game_id, player_id):
    """[(period, line)] from his events and stints, or [] when the game has no play-by-play."""
    check = conn.execute("SELECT problems FROM pbp_checks WHERE game_id = ?", (game_id,)).fetchone()
    if check is None:
        return []
    # Minutes come from the stints: not where the clock is wrong, nor from an NBA rotation that doesn't add up.
    clock_ok = not check[0] if league_file(game_id) == NBA else CLOCK_PROBLEM not in (check[0] or "")
    last = conn.execute("SELECT MAX(period) FROM pbp_events WHERE game_id = ?", (game_id,)).fetchone()[0] or 4
    lines = {p: dict.fromkeys(["minutes", *EVENT_STATS], 0) for p in range(1, max(last, 4) + 1)}
    for period, play_type, count in conn.execute(
            """SELECT period, play_type, COUNT(*) FROM pbp_events WHERE game_id = ? AND player_id = ?
               GROUP BY period, play_type""", (game_id, player_id)):
        for stat, weights in EVENT_STATS.items():
            if play_type in weights and period in lines:
                lines[period][stat] += weights[play_type] * count
    seconds = dict.fromkeys(lines, 0)
    quarter = NBA_QUARTER_SECONDS if league_file(game_id) == NBA else QUARTER_SECONDS
    for start, end in conn.execute(
            """SELECT s.start_elapsed, s.end_elapsed FROM stints s JOIN stint_players sp ON sp.stint_id = s.id
               WHERE s.game_id = ? AND sp.player_id = ?""", (game_id, player_id)):
        for period in lines:  # the part of the stint inside each period
            low = period_start(period, quarter)
            high = low + period_length(period, quarter)
            seconds[period] += max(0, min(end, high) - max(start, low))
    for period, line in lines.items():
        line["minutes"] = round(seconds[period] / 60, 2) if clock_ok else None  # not known
    return sorted(lines.items())


def player_game(game_id, player_id):
    """The PlayerGame, or None when the player didn't appear in that game."""
    conn = get_connection(league_file(game_id))
    try:
        row = conn.execute(
            """SELECT c.source_competition_id, s.name, g.start_time, p.name, a.team_id, a.started,
                      g.home_team_id, g.away_team_id, g.home_score, g.away_score, g.is_neutral_venue
               FROM game_appearances a JOIN games g ON g.id = a.game_id JOIN players p ON p.id = a.player_id
               JOIN seasons s ON s.id = g.season_id JOIN competitions c ON c.id = s.competition_id
               WHERE a.game_id = ? AND a.player_id = ?""", (game_id, player_id)).fetchone()
        if row is None:
            return None
        code, season, start, name, team_id, started, home_id, away_id, home_score, away_score, neutral = row
        home = team_id == home_id
        opponent_id = away_id if home else home_id
        names = dict(conn.execute("SELECT id, name FROM teams WHERE id IN (?, ?)", (team_id, opponent_id)))
        stats = dict(conn.execute(
            """SELECT stat_name, stat_value FROM game_stats WHERE game_id = ? AND entity_type = 'player'
               AND player_id = ? AND period = 'match'""", (game_id, player_id)).fetchall())
        periods = _period_lines(conn, game_id, player_id)
        # A database from before the shots table (Azure until its next upload) has no shots.
        has_shots = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'shots'").fetchone()
        shots = [Shot(x, y, value, bool(made), period, clock, zone) for x, y, value, made, period, clock, zone in
                 conn.execute("""SELECT x, y, value, made, period, clock, zone FROM shots
                                 WHERE game_id = ? AND player_id = ? ORDER BY period, id""", (game_id, player_id))
                 ] if has_shots else []
    finally:
        conn.close()
    venue = "neutral" if neutral else ("home" if home else "away")
    return PlayerGame(game_id, LEAGUE.get(code, code), season, start, player_id, name, team_id, names[team_id],
                      opponent_id, names[opponent_id], venue, home_score if home else away_score,
                      away_score if home else home_score, None if started is None else bool(started), stats,
                      periods, shots)
