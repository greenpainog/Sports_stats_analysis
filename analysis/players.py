"""One player's page: bio, averages per league and season, game log, next game.

Everything comes from the loaded data: `players` (bio from ingestion/bios.py),
`game_appearances` and `game_stats` (his games and lines), `fixtures` (his
team's next game). "Career" means the loaded seasons only (2007-08 on).
A player in two leagues (Euroleague and Greek league) is one player: his
seasons are listed per league, and the game log mixes both, newest first.
An NBA player (his id says so) is read from the NBA's own file. His averages are the
regular season's, as the NBA counts them, with a row of their own for the playoffs;
play-in games and the Cup final are only in the game log.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from analysis.stat_query import LEAGUE_PAGES, PERCENTAGE_STATS
from database.db import NBA, get_connection, league_file

AVERAGE_STATS = ("minutes", "points", "total_rebounds", "offensive_rebounds", "defensive_rebounds", "assists",
                 "steals", "blocks", "turnovers", "fouls_committed", "pir", "efficiency", "plus_minus")  # pir: Europe; efficiency: the NBA
PERCENTAGES = ("fg_pct", "fg2_pct", "fg3_pct", "ft_pct")
SHOT_STATS = ("fg2_made", "fg2_attempted", "fg3_made", "fg3_attempted", "ft_made", "ft_attempted")
LOG_STATS = (*AVERAGE_STATS, *SHOT_STATS)  # each game's line in the log
LEAGUE = {code: name for name, code in LEAGUE_PAGES.items()}
BIO_COLUMNS = ("position", "jersey", "height_cm", "weight_kg", "birth_date", "birth_country", "country")


@dataclass
class Bio:
    position: str | None
    jersey: str | None
    height_cm: int | None
    weight_kg: int | None
    birth_date: str | None
    age: int | None
    birth_country: str | None
    country: str | None


@dataclass
class Averages:
    """A set of games added up: per-game averages and shooting percentages."""
    games: int
    wins: int
    losses: int
    per_game: dict  # AVERAGE_STATS -> average, None when no game has the stat (Greek plus_minus)
    shooting: dict  # PERCENTAGES -> {"made", "attempted", "pct"}


@dataclass
class SeasonRow:
    competition: str
    season: str
    teams: list  # [(team id, name)] in the order he played for them
    averages: Averages
    phase: str | None = None  # the NBA: 'regular_season' or 'playoffs'; None: every phase together


@dataclass
class GameLogRow:
    game_id: int
    start_time: str
    competition: str
    season: str
    team_id: int
    opponent_id: int
    venue: str  # 'home', 'away' or 'neutral'
    team_score: int | None
    opponent_score: int | None
    started: bool | None
    stats: dict  # LOG_STATS -> value (None when not recorded)
    phase: str | None = None


@dataclass
class NextGame:
    competition: str
    start_time: str
    time_confirmed: bool
    venue: str  # 'home' or 'away', for his team
    opponent_id: int
    versus: Averages | None  # his loaded games against that opponent, None if never
    source_game_id: str = ""  # the league's own id (for the game preview)


@dataclass
class PlayerPage:
    player_id: int
    name: str
    team_id: int | None  # his team now: current_team (his registered club, or his latest game's team)
    bio: Bio
    season: str | None  # the season of `games`
    seasons: list  # SeasonRow per league and season, newest first
    career: list  # SeasonRow per league over all loaded seasons (season "career")
    games: list  # GameLogRow of `season`, every league, newest first
    next_game: NextGame | None
    team_names: dict = field(default_factory=dict)  # team id -> name, for every team above


def _age(birth_date, today):
    if not birth_date:
        return None
    born = date.fromisoformat(birth_date)
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def _venue(team_id, home_id, neutral):
    if neutral:
        return "neutral"
    return "home" if team_id == home_id else "away"


def averages(games):
    """Averages over GameLogRows. A stat counts only the games that recorded it."""
    wins = sum(1 for g in games if g.team_score is not None and g.team_score > g.opponent_score)
    played = sum(1 for g in games if g.team_score is not None)
    per_game = {}
    for stat in AVERAGE_STATS:
        values = [g.stats[stat] for g in games if g.stats.get(stat) is not None]
        per_game[stat] = round(sum(values) / len(values), 2) if values else None
    shooting = {}
    for stat in PERCENTAGES:
        made_cols, attempt_cols = PERCENTAGE_STATS[stat]
        made = sum(g.stats.get(c) or 0 for g in games for c in made_cols)
        attempted = sum(g.stats.get(c) or 0 for g in games for c in attempt_cols)
        shooting[stat] = {"made": made, "attempted": attempted,
                          "pct": round(100 * made / attempted, 1) if attempted else None}
    return Averages(len(games), wins, played - wins, per_game, shooting)


def _game_log(conn, player_id):
    """Every loaded game of the player, newest first."""
    rows = conn.execute(
        """SELECT g.id, g.start_time, c.source_competition_id, s.name, a.team_id, a.started,
                  g.home_team_id, g.away_team_id, g.home_score, g.away_score, g.is_neutral_venue, g.phase
           FROM game_appearances a JOIN games g ON g.id = a.game_id
           JOIN seasons s ON s.id = g.season_id JOIN competitions c ON c.id = s.competition_id
           WHERE a.player_id = ? ORDER BY g.start_time DESC, g.id DESC""", (player_id,)).fetchall()
    stats = {}
    for game_id, stat, value in conn.execute(
            """SELECT game_id, stat_name, stat_value FROM game_stats
               WHERE entity_type = 'player' AND player_id = ? AND period = 'match'""", (player_id,)):
        stats.setdefault(game_id, {})[stat] = value
    log = []
    for (game_id, start, code, season, team_id, started, home_id, away_id, home_score, away_score,
         neutral, phase) in rows:
        home = team_id == home_id
        line = stats.get(game_id, {})
        log.append(GameLogRow(
            game_id, start, LEAGUE.get(code, code), season, team_id, away_id if home else home_id,
            _venue(team_id, home_id, neutral), home_score if home else away_score,
            away_score if home else home_score, None if started is None else bool(started),
            {stat: line.get(stat) for stat in LOG_STATS}, phase))
    return log


def _season_rows(competition, season, games):
    """The averages rows of some games of one league: one, or in the NBA one per phase that counts."""
    if competition != NBA:
        return [SeasonRow(competition, season, _teams_in_order(games), averages(games))]
    rows = []
    for phase in ("regular_season", "playoffs"):
        mine = [g for g in games if g.phase == phase]
        if mine:
            rows.append(SeasonRow(competition, season, _teams_in_order(mine), averages(mine), phase))
    return rows


def _teams_in_order(games):
    """[(team id)] he played for in these games, oldest first, each once."""
    seen = []
    for g in reversed(games):
        if g.team_id not in seen:
            seen.append(g.team_id)
    return seen


def _next_game(conn, team_id, now):
    """His team's next fixture (any league) after `now`, or None."""
    row = conn.execute(
        """SELECT c.source_competition_id, f.start_time, f.time_confirmed, f.home_team_id, f.away_team_id,
                  f.source_game_id
           FROM fixtures f JOIN seasons s ON s.id = f.season_id JOIN competitions c ON c.id = s.competition_id
           WHERE ? IN (f.home_team_id, f.away_team_id) AND f.start_time > ?
             AND NOT EXISTS (SELECT 1 FROM games g WHERE g.source = f.source AND g.source_game_id = f.source_game_id)
           ORDER BY f.start_time LIMIT 1""", (team_id, now)).fetchone()
    if row is None:
        return None
    code, start, confirmed, home_id, away_id, source_id = row
    return code, start, bool(confirmed), home_id, away_id, source_id


def current_team(conn, player_id, latest_team_id, latest_time):
    """His team now: the club he is registered with (players.club_team_id) when that started after his
    latest game, else his latest game's team. A player who moved but hasn't played for his new club
    yet has only old games; the Euroleague people lists already have him at the new one."""
    present = {row[1] for row in conn.execute("PRAGMA table_info(players)")}
    if not {"club_team_id", "club_since"} <= present:  # a database from before these columns
        return latest_team_id
    club, since = conn.execute("SELECT club_team_id, club_since FROM players WHERE id = ?",
                               (player_id,)).fetchone() or (None, None)
    if club is not None and since and (latest_time is None or since > latest_time[:10]):
        return club
    return latest_team_id


def player_page(player_id, season=None, now=None):
    """The PlayerPage of one player, or None if there is no such player.

    season: the game log's season (e.g. "2025-26"); his latest season by default.
    now: an ISO UTC time for "next game" (tests); the current time by default.
    """
    now = now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = get_connection(league_file(player_id))
    try:
        # A database from before the bio columns (Azure until its next upload) reads them as empty.
        present = {row[1] for row in conn.execute("PRAGMA table_info(players)")}
        columns = ", ".join(c if c in present else "NULL" for c in BIO_COLUMNS)  # fixed names only
        found = conn.execute(f"SELECT name, {columns} FROM players WHERE id = ?", (player_id,)).fetchone()
        if found is None:
            return None
        name, position, jersey, height, weight, born, birth_country, country = found
        log = _game_log(conn, player_id)
        team_id = current_team(conn, player_id, log[0].team_id if log else None,
                               log[0].start_time if log else None)
        # Retired, or gone to a league not loaded: his last club's next game isn't his. (Last season counts as
        # still playing: he may be injured, or the new season has just begun.)
        season_now = int(now[:4]) - (now[5:7] < "07")
        moved = log and team_id != log[0].team_id  # registered with a new club since his last game
        playing = moved or (log and season_now - int(log[0].season[:4]) <= 1)
        upcoming = _next_game(conn, team_id, now) if team_id is not None and (playing or not log) else None
        team_ids = {g.team_id for g in log} | {g.opponent_id for g in log}
        if team_id is not None:
            team_ids.add(team_id)  # a registered club he hasn't played for or against yet
        if upcoming:
            team_ids |= {upcoming[3], upcoming[4]}
        marks = ", ".join("?" for _ in team_ids)
        team_names = dict(conn.execute(f"SELECT id, name FROM teams WHERE id IN ({marks})", list(team_ids))
                          .fetchall()) if team_ids else {}
    finally:
        conn.close()

    today = date.fromisoformat(now[:10])
    bio = Bio(position, jersey, height, weight, born, _age(born, today), birth_country, country)

    groups = {}  # (competition, season) -> games, newest season first (the log is newest first)
    for g in log:
        groups.setdefault((g.competition, g.season), []).append(g)
    order = list(LEAGUE_PAGES)
    seasons = [row for (comp, name), games in sorted(groups.items(), key=lambda kv: (kv[0][1], -order.index(kv[0][0])), reverse=True)
               for row in _season_rows(comp, name, games)]
    career = []
    for comp in order:
        games = [g for g in log if g.competition == comp]
        if games:
            career += _season_rows(comp, "career", games)

    shown_season = season or (log[0].season if log else None)
    next_game = None
    if upcoming:
        code, start, confirmed, home_id, away_id, source_id = upcoming
        opponent = away_id if home_id == team_id else home_id
        versus = [g for g in log if g.opponent_id == opponent]
        next_game = NextGame(LEAGUE.get(code, code), start, confirmed, "home" if home_id == team_id else "away",
                             opponent, averages(versus) if versus else None, source_id)
    return PlayerPage(player_id, name, team_id, bio, shown_season, seasons, career,
                      [g for g in log if g.season == shown_season], next_game, team_names)
