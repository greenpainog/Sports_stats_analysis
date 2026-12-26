"""Games in a time range (the scores calendar) or a whole season (a league's page): played games and
fixtures together.

Played games come from `games` (with their final score); upcoming ones from
`fixtures` (ingestion/fixtures.py). A fixture whose game is already in `games`
is left out, so no game is listed twice.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import database.db as db
from analysis.stat_query import LEAGUE_PAGES, QueryError
from database.db import get_connection

MAX_RANGE = timedelta(days=62)  # about two months: a calendar month plus the days around it
FINISHED_AFTER = timedelta(hours=3)  # a game this long after tip-off should be over


@dataclass
class ScheduledGame:
    competition: str  # one of LEAGUE_PAGES
    source_game_id: str
    game_id: int | None  # the `games` row once played (for a box score later), else None
    start_time: str  # ISO UTC
    time_confirmed: bool
    round_number: int | None
    phase: str | None
    venue: str | None
    home_team_id: int
    home_team: str
    away_team_id: int
    away_team: str
    home_score: int | None
    away_score: int | None
    status: str  # 'final', 'scheduled', 'in_progress' (started < 3 h ago) or 'awaiting_result'


def _parse(moment, label):
    try:
        parsed = datetime.fromisoformat(moment.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        raise QueryError(f"{label} must be an ISO date-time, e.g. 2026-12-03T00:00:00Z.") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _status(start, played, now):
    if played:
        return "final"
    started = now - datetime.strptime(start, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    if started < timedelta(0):
        return "scheduled"
    return "in_progress" if started < FINISHED_AFTER else "awaiting_result"


def check_league(competition):
    """Raise a QueryError unless the league has a page and its games are here."""
    if competition not in LEAGUE_PAGES:
        raise QueryError(f"competition must be one of {', '.join(LEAGUE_PAGES)}.")
    if competition == db.NBA and not db.has_nba():
        raise QueryError("The NBA isn't loaded here.")


def games_between(start, end, competition=None, now=None):
    """Every game (played or scheduled) starting in [start, end), sorted by start time.

    start / end: ISO date-times (UTC when no offset is given). competition: one
    of LEAGUE_PAGES, or None for every league (the NBA too, when it is loaded).
    """
    start, end = _parse(start, "start"), _parse(end, "end")
    if end <= start:
        raise QueryError("end must be after start.")
    if end - start > MAX_RANGE:
        raise QueryError(f"Ask for at most {MAX_RANGE.days} days at a time.")
    if competition is not None:
        check_league(competition)
    where, params = "{t}.start_time >= ? AND {t}.start_time < ?", [_iso(start), _iso(end)]
    if competition is not None:
        where += " AND c.source_competition_id = ?"
        params.append(LEAGUE_PAGES[competition])
    files = [competition] if competition or not db.has_nba() else [None, db.NBA]
    found = []
    for file in files:
        conn = get_connection(file)
        try:
            found += _games(conn, where, params, now)
        finally:
            conn.close()
    return found if len(files) == 1 else sorted(found, key=lambda g: (g.start_time, g.source_game_id))


def _games(conn, where, params, now=None):
    """The played games and the fixtures that `where` picks ({t}: the table it is asked of), by start time."""
    league = {code: name for name, code in LEAGUE_PAGES.items()}
    now = now or datetime.now(timezone.utc)
    # Both halves select the same columns; `played` tells them apart.
    rows = conn.execute(
        f"""SELECT c.source_competition_id, g.source_game_id, g.id, g.start_time, 1, g.round_number, g.phase,
                   NULL, g.home_team_id, ht.name, g.away_team_id, at.name, g.home_score, g.away_score, 1
            FROM games g JOIN seasons s ON s.id = g.season_id JOIN competitions c ON c.id = s.competition_id
            JOIN teams ht ON ht.id = g.home_team_id JOIN teams at ON at.id = g.away_team_id
            WHERE {where.format(t="g")}
            UNION ALL
            SELECT c.source_competition_id, f.source_game_id, NULL, f.start_time, f.time_confirmed,
                   f.round_number, f.phase, f.venue, f.home_team_id, ht.name, f.away_team_id, at.name,
                   NULL, NULL, 0
            FROM fixtures f JOIN seasons s ON s.id = f.season_id JOIN competitions c ON c.id = s.competition_id
            JOIN teams ht ON ht.id = f.home_team_id JOIN teams at ON at.id = f.away_team_id
            WHERE {where.format(t="f")}
              AND NOT EXISTS (SELECT 1 FROM games g2
                              WHERE g2.source = f.source AND g2.source_game_id = f.source_game_id)
            ORDER BY 4, 2""",
        [*params, *params]).fetchall()
    return [ScheduledGame(league[comp], source_id, game_id, when, bool(confirmed), round_number, phase, venue,
                          home_id, home, away_id, away, home_score, away_score, _status(when, played, now))
            for (comp, source_id, game_id, when, confirmed, round_number, phase, venue, home_id, home, away_id,
                 away, home_score, away_score, played) in rows]


def season_names(competition):
    """(the league's seasons with games or fixtures, newest first, the newest with a played game or None).

    The two differ before a season starts: its schedule is out, but the latest results are last season's."""
    check_league(competition)
    conn = get_connection(competition)
    try:
        rows = conn.execute(
            """SELECT s.name, EXISTS (SELECT 1 FROM games g WHERE g.season_id = s.id)
               FROM seasons s JOIN competitions c ON c.id = s.competition_id
               WHERE c.source_competition_id = ?
                 AND (EXISTS (SELECT 1 FROM games g WHERE g.season_id = s.id)
                      OR EXISTS (SELECT 1 FROM fixtures f WHERE f.season_id = s.id))
               ORDER BY s.name DESC""", (LEAGUE_PAGES[competition],)).fetchall()
    finally:
        conn.close()
    return [name for name, _ in rows], next((name for name, played in rows if played), None)


def season_games(competition, season=None, now=None):
    """(season, every played or scheduled game of it in this league, by start time).

    season: e.g. '2011-12'; the newest one with a played game by default. (None, []) without any."""
    _names, latest = season_names(competition)
    season = season or latest
    if season is None:
        return None, []
    conn = get_connection(competition)
    try:
        return season, _games(conn, "c.source_competition_id = ? AND s.name = ?",
                              [LEAGUE_PAGES[competition], season], now)
    finally:
        conn.close()
