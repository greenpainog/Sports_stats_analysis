"""One played game's box score: the result, the score by quarter, and every player's line.

Everything comes from what the loaders saved: `games`, `game_stats` (period
'match' for game totals, 'q1'-'q4' and 'ot' for the score by quarter),
`game_appearances` (who played, and who started) and `game_staff` (coaches and
referees). The Greek league's pages give no quarter scores, starters or staff,
and the NBA's files no staff, so those parts are empty for their games. An NBA
game's id says it is in the NBA's own file.

Each team also gets the game's advanced numbers (possessions, pace, ratings,
shooting and rebound shares), with the formulas the rankings use (analysis/advanced.py).
"""
from dataclasses import dataclass, field

from analysis.advanced import ADVANCED_TEAM_STATS, advanced_value
from analysis.rankings import NBA_GAME_MINUTES
from analysis.stat_query import LEAGUE_PAGES
from database.db import NBA, get_connection, league_file

PERIODS = ("q1", "q2", "q3", "q4", "ot")
# A game's advanced numbers, in the order the page shows them.
GAME_ADVANCED = ("possessions", "pace", "off_rating", "def_rating", "net_rating", "efg_pct", "ts_pct", "ft_rate",
                 "tov_pct", "oreb_pct", "dreb_pct", "ast_to")


@dataclass
class PlayerLine:
    player_id: int
    player: str
    started: bool | None  # None when the source doesn't say
    stats: dict  # stat name -> value, as saved for this game (minutes in decimal minutes)


@dataclass
class TeamBox:
    team_id: int
    team: str
    score: int | None
    coach: str | None
    players: list = field(default_factory=list)  # starters first, then by minutes played
    totals: dict = field(default_factory=dict)  # the team's own stat rows for the game
    advanced: dict = field(default_factory=dict)  # GAME_ADVANCED -> value, when the totals allow it


@dataclass
class BoxScore:
    game_id: int
    source_game_id: str
    competition: str
    season: str
    phase: str | None
    round_number: int | None
    start_time: str
    neutral_venue: bool
    home: TeamBox
    away: TeamBox
    periods: list  # [(period, home points, away points)], empty when the source has none
    referees: list


def _stats(conn, game_id, entity, period="match"):
    """{(team id, player id or None): {stat: value}} for one game."""
    column = "player_id" if entity == "player" else "NULL"
    found = {}
    for team_id, player_id, stat, value in conn.execute(
            f"""SELECT team_id, {column}, stat_name, stat_value FROM game_stats
                WHERE game_id = ? AND entity_type = ? AND period = ?""", (game_id, entity, period)):
        found.setdefault((team_id, player_id), {})[stat] = value
    return found


def game_advanced(own, opp, game_minutes=40):
    """{stat: value} of GAME_ADVANCED for one team's game totals against the opponent's."""
    found = {}
    for stat in GAME_ADVANCED:
        spec = ADVANCED_TEAM_STATS[stat]
        if any(own.get(n) is None or opp.get(n) is None for n in spec.needs):
            continue  # not recorded for this game
        value = advanced_value(stat, own, opp, 1, game_minutes)
        if value is not None:
            found[stat] = value
    return found


def box_score(game_id):
    """The box score of a played game, or None if there is no game with that id."""
    league = {code: name for name, code in LEAGUE_PAGES.items()}
    file = league_file(game_id)
    conn = get_connection(file)
    try:
        game = conn.execute(
            """SELECT g.id, g.source_game_id, c.source_competition_id, s.name, g.phase, g.round_number,
                      g.start_time, g.is_neutral_venue, g.home_team_id, ht.name, g.home_score,
                      g.away_team_id, at.name, g.away_score
               FROM games g JOIN seasons s ON s.id = g.season_id JOIN competitions c ON c.id = s.competition_id
               JOIN teams ht ON ht.id = g.home_team_id JOIN teams at ON at.id = g.away_team_id
               WHERE g.id = ?""", (game_id,)).fetchone()
        if game is None:
            return None
        (_, source_game_id, code, season, phase, round_number, start, neutral,
         home_id, home_name, home_score, away_id, away_name, away_score) = game

        coaches = dict(conn.execute(
            "SELECT team_id, name FROM game_staff WHERE game_id = ? AND role = 'coach'", (game_id,)).fetchall())
        referees = [name for (name,) in conn.execute(
            "SELECT name FROM game_staff WHERE game_id = ? AND role = 'referee' ORDER BY id", (game_id,))]
        home = TeamBox(home_id, home_name, home_score, coaches.get(home_id))
        away = TeamBox(away_id, away_name, away_score, coaches.get(away_id))
        sides = {home_id: home, away_id: away}

        player_stats = _stats(conn, game_id, "player")
        appeared = conn.execute(
            """SELECT a.team_id, a.player_id, p.name, a.started FROM game_appearances a
               JOIN players p ON p.id = a.player_id WHERE a.game_id = ? ORDER BY a.id""", (game_id,)).fetchall()
        listed = set()
        for team_id, player_id, name, started in appeared:
            listed.add((team_id, player_id))
            sides[team_id].players.append(PlayerLine(
                player_id, name, None if started is None else bool(started), player_stats.get((team_id, player_id), {})))
        # Players with stats but no appearance row (shouldn't happen, but never drop a line).
        for (team_id, player_id), stats in player_stats.items():
            if (team_id, player_id) not in listed and team_id in sides:
                name = conn.execute("SELECT name FROM players WHERE id = ?", (player_id,)).fetchone()[0]
                sides[team_id].players.append(PlayerLine(player_id, name, None, stats))
        for side in (home, away):
            side.players.sort(key=lambda p: (not p.started, -(p.stats.get("minutes") or 0), p.player))

        for (team_id, _), totals in _stats(conn, game_id, "team").items():
            if team_id in sides:
                sides[team_id].totals = totals
        game_minutes = NBA_GAME_MINUTES if file == NBA else 40
        home.advanced = game_advanced(home.totals, away.totals, game_minutes)
        away.advanced = game_advanced(away.totals, home.totals, game_minutes)

        periods = []
        for period in PERIODS:
            points = {team_id: stats.get("points")
                      for (team_id, _), stats in _stats(conn, game_id, "team", period).items()}
            if points:
                periods.append((period, points.get(home_id), points.get(away_id)))
    finally:
        conn.close()
    return BoxScore(game_id, source_game_id, league.get(code, code), season, phase, round_number, start,
                    bool(neutral), home, away, periods, referees)
