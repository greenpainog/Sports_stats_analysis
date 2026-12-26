"""One team's page in one league and season: record, standings, games, stats, players, history.

A club in two leagues (Panathinaikos: Euroleague and Greek league) has a page per
league; `leagues` lists them and the caller picks one (by default the Euroleague
when the club plays there, else the league where it played most).

- record and standings: from analysis/standings.py (regular season) plus every
  played game of the season (all phases);
- games: the season's played games, oldest first, with the running record and
  the team's line; upcoming: its next fixtures in this league;
- stats: per-game team stats, what opponents did against it, and ranks among the
  league's teams (from analysis/rankings.py). Rank 1 is always the best: most
  points, fewest turnovers, fewest points allowed...;
- players: everyone who played for it in this league and season, with averages
  and bio (bio from ingestion/bios.py, empty for Greek-league-only players);
- history: each loaded season in this league: record, place, how far it went.

An NBA team (its id says so) is read from the NBA's own file. As the NBA counts them, its record, stats,
ranks and players' averages are the regular season's; the playoffs show in the games and the history.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from analysis.advanced import ADVANCED_TEAM_STATS
from analysis.players import BIO_COLUMNS, GameLogRow, averages, _age
from analysis.rankings import team_rankings
from analysis.cache import Cache
from analysis.standings import standings as league_standings
from analysis.stat_query import LEAGUE_PAGES, QueryError
from database.db import NBA, get_connection, league_file

LEAGUE = {code: name for name, code in LEAGUE_PAGES.items()}
PHASES = ("regular_season", "second_round", "play_in", "playoffs", "final_four")  # how far a season went, in order

# The stats tab. Box-score stats get the opponents' numbers too; advanced ones are the team's own.
BOX_STATS = ("points", "fastbreak_points", "paint_points", "second_chance_points", "points_off_turnovers",
             "fg2_made", "fg2_attempted", "fg2_pct", "fg3_made", "fg3_attempted", "fg3_pct", "ft_made",
             "ft_attempted", "ft_pct", "fg_pct", "total_rebounds", "offensive_rebounds", "defensive_rebounds",
             "assists", "turnovers", "steals", "blocks", "blocks_against", "fouls_committed", "fouls_received",
             "pir", "efficiency")  # pir: Europe; efficiency: the NBA
ADVANCED_STATS = ("pace", "off_rating", "def_rating", "net_rating", "efg_pct", "ts_pct", "ft_rate", "tov_pct",
                  "oreb_pct", "dreb_pct", "ast_to")
# Every advanced stat (the game preview's Advanced tab), and those whose opponents' number is
# worth showing too (opponents' eFG% is the defence's eFG%; their pace or rating says nothing new).
ALL_ADVANCED_STATS = tuple(ADVANCED_TEAM_STATS)
OPPONENT_ADVANCED = {"efg_pct", "ts_pct", "ft_rate", "fg3a_rate", "ast_pct"}
# Where less is better for the team's own number; for what opponents did, less is better except these.
OWN_LOWER_IS_BETTER = {"turnovers", "fouls_committed", "blocks_against", "tov_pct", "def_rating"}
OPPONENT_HIGHER_IS_BETTER = {"turnovers", "fouls_committed", "blocks_against"}
# Each game's team line, for the schedule and splits.
GAME_STATS = ("points", "total_rebounds", "offensive_rebounds", "assists", "steals", "blocks", "turnovers",
              "fg2_made", "fg2_attempted", "fg3_made", "fg3_attempted", "ft_made", "ft_attempted", "pir", "efficiency")


@dataclass
class TeamGame:
    game_id: int
    start_time: str
    phase: str | None
    round_number: int | None
    venue: str  # 'home', 'away' or 'neutral'
    opponent_id: int
    team_score: int
    opponent_score: int
    wins: int  # the running record after this game (this league and season, all phases; the NBA: this phase's)
    losses: int
    stats: dict  # GAME_STATS -> the team's value


@dataclass
class Upcoming:
    start_time: str
    time_confirmed: bool
    round_number: int | None
    phase: str | None
    venue: str  # 'home' or 'away'
    opponent_id: int
    arena: str | None
    source_game_id: str  # the league's own id (for the game preview)


@dataclass
class StatLine:
    stat: str
    value: float | None
    rank: int | None
    opponent: float | None = None  # what opponents did against the team (box-score stats only)
    opponent_rank: int | None = None  # 1 = allowed the least (or forced the most turnovers/fouls)


@dataclass
class PlayerRow:
    player_id: int
    name: str
    bio: dict  # BIO_COLUMNS + age
    averages: object  # analysis.players.Averages over his games for this team


@dataclass
class HistoryRow:
    season: str
    wins: int
    losses: int
    regular_wins: int
    regular_losses: int
    rank: int | None  # regular-season place (in its group for the EuroCup)
    group: str | None
    teams_in_table: int | None
    furthest: str  # the latest phase it played in: 'regular_season', 'second_round', 'play_in', 'playoffs', 'final_four'
    points_per_game: float
    allowed_per_game: float
    margin_per_game: float  # from the exact averages, so it can differ from the rounded two above
    playoff_rounds: int | None = None  # the NBA: playoff rounds played (4 = the Finals), None without playoffs
    champion: bool = False  # the NBA: won the Finals


@dataclass
class TeamPage:
    team_id: int
    name: str
    competition: str
    season: str | None
    leagues: list  # [(competition, games)] in the asked season, else its latest (else any season)
    seasons: list  # seasons it has games in, in this league, newest first
    wins: int = 0
    losses: int = 0
    home: tuple = (0, 0)  # (wins, losses)
    away: tuple = (0, 0)
    standings: object = None  # analysis.standings.Group with this team, None before any regular-season game
    standing: object = None  # its TeamRow in that group
    games: list = field(default_factory=list)  # TeamGame, oldest first
    upcoming: list = field(default_factory=list)  # Upcoming, soonest first
    team_count: int = 0  # teams in the league's rankings
    stats: list = field(default_factory=list)  # StatLine for BOX_STATS then ADVANCED_STATS
    players: list = field(default_factory=list)  # PlayerRow, most points per game first
    history: list = field(default_factory=list)  # HistoryRow, newest first
    team_names: dict = field(default_factory=dict)  # every team id above -> name


def _league_games(conn, team_id, season=None):
    """{competition: games} for the team, in one season or all."""
    sql = """SELECT c.source_competition_id, COUNT(*) FROM games g JOIN seasons s ON s.id = g.season_id
             JOIN competitions c ON c.id = s.competition_id
             WHERE ? IN (g.home_team_id, g.away_team_id) AND g.home_score IS NOT NULL"""
    params = [team_id]
    if season:
        sql += " AND s.name = ?"
        params.append(season)
    rows = conn.execute(sql + " GROUP BY c.source_competition_id", params).fetchall()
    return {LEAGUE[code]: count for code, count in rows if code in LEAGUE}


def _pick_league(games):
    if not games or NBA in games:
        return NBA if games else "euroleague"
    return "euroleague" if games.get("euroleague") else max(games, key=games.get)


def _ranked(rows, stat, team_id, lower_is_better):
    """(value, rank) of team_id among `rows` (rankings TeamRows), rank 1 the best, ties shared."""
    values = [r.values.get(stat) for r in rows if r.values.get(stat) is not None]
    mine = next((r.values.get(stat) for r in rows if r.team_id == team_id), None)
    if mine is None:
        return None, None
    better = sum(1 for v in values if (v < mine if lower_is_better else v > mine))
    return mine, better + 1


# One league's rankings and tables serve every team in it: a team page needs the table of each of its seasons,
# and a game preview the rankings of six kinds (all, home and away games; own and allowed) for both teams.
_cache = Cache(100)


def _rankings(competition, season, venue):
    """(what each team did, what it allowed): every stat of the league's teams. Shared: only read it."""
    return _cache.get(("rankings", competition, season, venue), lambda: tuple(
        team_rankings(season=season, competition=competition, side=side, venue=venue,
                      phase="regular_season" if competition == NBA else None) for side in ("team", "opponent")))


def _standings(competition, season):
    """The league's table(s) that season, or None. Shared: only read it."""
    return _cache.get(("standings", competition, season), lambda: league_standings(competition, season))


def _team_stats(team_id, competition, season, venue=None, advanced=ADVANCED_STATS):
    """(teams ranked, [StatLine]) or (0, []) when the league has no played games that season.

    venue: 'home' or 'away' for the team's games there only, ranked among every team's
    games at that venue; None for all its games.
    advanced: the advanced stats to add after the box-score ones (ALL_ADVANCED_STATS for all).
    """
    try:
        own, allowed = _rankings(competition, season, venue)
    except QueryError:
        return 0, []
    if own.row(team_id) is None:
        return len(own.teams), []
    lines = []
    for stat in (*BOX_STATS, *advanced):
        if stat not in own.stats:
            continue  # not recorded in this league
        value, rank = _ranked(own.teams, stat, team_id, stat in OWN_LOWER_IS_BETTER)
        line = StatLine(stat, value, rank)
        if (stat in BOX_STATS or stat in OPPONENT_ADVANCED) and stat in allowed.stats:
            line.opponent, line.opponent_rank = _ranked(allowed.teams, stat, team_id,
                                                        stat not in OPPONENT_HIGHER_IS_BETTER)
        lines.append(line)
    return len(own.teams), lines


def _games(conn, team_id, code, season):
    rows = conn.execute(
        """SELECT g.id, g.start_time, g.phase, g.round_number, g.home_team_id, g.away_team_id,
                  g.home_score, g.away_score, g.is_neutral_venue
           FROM games g JOIN seasons s ON s.id = g.season_id JOIN competitions c ON c.id = s.competition_id
           WHERE c.source_competition_id = ? AND s.name = ? AND ? IN (g.home_team_id, g.away_team_id)
             AND g.home_score IS NOT NULL
           ORDER BY g.start_time, g.id""", (code, season, team_id)).fetchall()
    ids = [r[0] for r in rows]
    lines = {}
    if ids:
        for game_id, stat, value in conn.execute(
                f"""SELECT game_id, stat_name, stat_value FROM game_stats WHERE entity_type = 'team'
                    AND team_id = ? AND period = 'match' AND game_id IN ({', '.join('?' for _ in ids)})""",
                [team_id, *ids]):
            lines.setdefault(game_id, {})[stat] = value
    games, wins, losses, records = [], 0, 0, {}
    for game_id, start, phase, round_number, home_id, away_id, home_score, away_score, neutral in rows:
        home = team_id == home_id
        mine, theirs = (home_score, away_score) if home else (away_score, home_score)
        if code == LEAGUE_PAGES[NBA]:  # each phase has its own record, and the Cup final counts for none
            wins, losses = records.get("regular_season" if phase == "cup_final" else phase, (0, 0))
        if phase != "cup_final":
            wins, losses = wins + (mine > theirs), losses + (mine < theirs)
            records[phase] = wins, losses
        venue = "neutral" if neutral else ("home" if home else "away")
        line = lines.get(game_id, {})
        games.append(TeamGame(game_id, start, phase, round_number, venue, away_id if home else home_id,
                              mine, theirs, wins, losses, {s: line.get(s) for s in GAME_STATS}))
    return games


def _upcoming(conn, team_id, code, season, now):
    rows = conn.execute(
        """SELECT f.start_time, f.time_confirmed, f.round_number, f.phase, f.home_team_id, f.away_team_id, f.venue,
                  f.source_game_id
           FROM fixtures f JOIN seasons s ON s.id = f.season_id JOIN competitions c ON c.id = s.competition_id
           WHERE c.source_competition_id = ? AND s.name = ? AND ? IN (f.home_team_id, f.away_team_id)
             AND f.start_time > ?
             AND NOT EXISTS (SELECT 1 FROM games g WHERE g.source = f.source AND g.source_game_id = f.source_game_id)
           ORDER BY f.start_time""", (code, season, team_id, now)).fetchall()
    return [Upcoming(start, bool(confirmed), round_number, phase, "home" if home_id == team_id else "away",
                     away_id if home_id == team_id else home_id, arena, source_id)
            for start, confirmed, round_number, phase, home_id, away_id, arena, source_id in rows]


def _players(conn, team_id, code, season, today):
    """PlayerRow for everyone who played for the team in this league and season (the NBA: its regular season)."""
    rows = conn.execute(
        """SELECT a.player_id, g.id, g.start_time, g.home_team_id, g.away_team_id, g.home_score, g.away_score
           FROM game_appearances a JOIN games g ON g.id = a.game_id
           JOIN seasons s ON s.id = g.season_id JOIN competitions c ON c.id = s.competition_id
           WHERE a.team_id = ? AND c.source_competition_id = ? AND s.name = ? AND g.home_score IS NOT NULL
             AND (? = 0 OR g.phase = 'regular_season')""",
        (team_id, code, season, code == LEAGUE_PAGES[NBA])).fetchall()
    if not rows:
        return []
    player_ids = sorted({r[0] for r in rows})
    marks = ", ".join("?" for _ in player_ids)
    game_ids = sorted({r[1] for r in rows})
    stats = {}
    for start in range(0, len(game_ids), 500):  # SQLite caps the number of ? per statement
        chunk = game_ids[start:start + 500]
        for game_id, player_id, stat, value in conn.execute(
                f"""SELECT game_id, player_id, stat_name, stat_value FROM game_stats
                    WHERE entity_type = 'player' AND team_id = ? AND period = 'match'
                      AND game_id IN ({', '.join('?' for _ in chunk)})""", [team_id, *chunk]):
            stats.setdefault((game_id, player_id), {})[stat] = value
    present = {row[1] for row in conn.execute("PRAGMA table_info(players)")}
    columns = ", ".join(c if c in present else "NULL" for c in BIO_COLUMNS)  # fixed names only
    people = {row[0]: row[1:] for row in conn.execute(
        f"SELECT id, name, {columns} FROM players WHERE id IN ({marks})", player_ids)}

    logs = {}
    for player_id, game_id, start, home_id, away_id, home_score, away_score in rows:
        home = team_id == home_id
        logs.setdefault(player_id, []).append(GameLogRow(
            game_id, start, "", season, team_id, away_id if home else home_id, "home" if home else "away",
            home_score if home else away_score, away_score if home else home_score, None,
            stats.get((game_id, player_id), {})))
    result = []
    for player_id, games in logs.items():
        name, *bio_values = people[player_id]
        bio = dict(zip(BIO_COLUMNS, bio_values))
        bio["age"] = _age(bio["birth_date"], today)
        result.append(PlayerRow(player_id, name, bio, averages(games)))
    result.sort(key=lambda p: (-(p.averages.per_game["points"] or 0), p.name))
    return result


def _playoffs(games):
    """(playoff rounds played, champion) of an NBA team's season: every round is another opponent, the 4th the
    Finals. (None, False) without playoff games."""
    playoffs = [g for g in games if g.phase == "playoffs"]
    if not playoffs:
        return None, False
    rounds = len({g.opponent_id for g in playoffs})
    final = [g for g in playoffs if g.opponent_id == playoffs[-1].opponent_id]
    return rounds, rounds == 4 and sum(g.team_score > g.opponent_score for g in final) == 4


def _history(conn, team_id, competition, seasons):
    code = LEAGUE_PAGES[competition]
    history = []
    for season in seasons:
        games = _games(conn, team_id, code, season)
        if not games:
            continue
        regular = [g for g in games if g.phase == "regular_season"]
        table = _standings(competition, season)
        group, row = None, None
        for g in (table.groups if table else []):
            row = next((r for r in g.teams if r.team_id == team_id), None)
            if row:
                group = g
                break
        reached = max((PHASES.index(g.phase) for g in games if g.phase in PHASES), default=0)
        counted = [g for g in games if g.phase != "cup_final"]
        averaged = (regular if competition == NBA else games) or games
        count = len(averaged)
        history.append(HistoryRow(
            season, sum(g.team_score > g.opponent_score for g in counted),
            sum(g.team_score < g.opponent_score for g in counted),
            sum(g.team_score > g.opponent_score for g in regular), sum(g.team_score < g.opponent_score for g in regular),
            row.rank if row else None, group.name if group else None, len(group.teams) if group else None,
            PHASES[reached], round(sum(g.team_score for g in averaged) / count, 1),
            round(sum(g.opponent_score for g in averaged) / count, 1),
            round(sum(g.team_score - g.opponent_score for g in averaged) / count, 1),
            *(_playoffs(games) if competition == NBA else ())))
    return history


def team_page(team_id, competition=None, season=None, now=None):
    """The TeamPage, or None when there is no team with that id.

    competition: 'euroleague', 'eurocup' or 'greek_league'; by default its main league. 'nba' for its teams.
    season: e.g. '2025-26'; by default its latest season in that league.
    now: ISO UTC time for "upcoming" (tests); the current time by default.
    """
    if competition is not None and competition not in LEAGUE_PAGES:
        raise QueryError(f"competition must be one of {', '.join(LEAGUE_PAGES)}.")
    file = league_file(team_id)
    if competition is not None and (competition == NBA) != (file == NBA):
        raise QueryError(f"This team doesn't play in the {'NBA' if competition == NBA else 'European leagues'}.")
    now = now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = get_connection(file)
    try:
        found = conn.execute("SELECT name FROM teams WHERE id = ?", (team_id,)).fetchone()
        if found is None:
            return None
        latest = conn.execute(
            """SELECT MAX(s.name) FROM games g JOIN seasons s ON s.id = g.season_id
               WHERE ? IN (g.home_team_id, g.away_team_id)""", (team_id,)).fetchone()[0]
        leagues = _league_games(conn, team_id, season or latest) or _league_games(conn, team_id)
        competition = competition or _pick_league(leagues)
        code = LEAGUE_PAGES[competition]
        seasons = [name for (name,) in conn.execute(
            """SELECT DISTINCT s.name FROM games g JOIN seasons s ON s.id = g.season_id
               JOIN competitions c ON c.id = s.competition_id
               WHERE c.source_competition_id = ? AND ? IN (g.home_team_id, g.away_team_id)
               ORDER BY s.name DESC""", (code, team_id))]
        season = season or (seasons[0] if seasons else None)
        page = TeamPage(team_id, found[0], competition, season,
                        sorted(leagues.items(), key=lambda kv: list(LEAGUE_PAGES).index(kv[0])), seasons)
        if season is None:
            return page
        page.games = _games(conn, team_id, code, season)
        page.upcoming = _upcoming(conn, team_id, code, season, now)
        page.players = _players(conn, team_id, code, season, date.fromisoformat(now[:10]))
        page.history = _history(conn, team_id, competition, seasons)
        ids = {team_id} | {g.opponent_id for g in page.games} | {u.opponent_id for u in page.upcoming}
        page.team_names = dict(conn.execute(
            f"SELECT id, name FROM teams WHERE id IN ({', '.join('?' for _ in ids)})", sorted(ids)).fetchall())
    finally:
        conn.close()

    if page.games:
        last = page.games[-1]
        page.wins, page.losses = last.wins, last.losses
        for venue in ("home", "away"):
            mine = [g for g in page.games if g.venue == venue]
            record = (sum(g.team_score > g.opponent_score for g in mine), sum(g.team_score < g.opponent_score for g in mine))
            setattr(page, venue, record)
    table = _standings(competition, season)
    for group in (table.groups if table else []):
        row = next((r for r in group.teams if r.team_id == team_id), None)
        if row:
            page.standings, page.standing = group, row
            if competition == NBA:  # its record is the regular season's
                page.wins, page.losses = row.wins, row.losses
                page.home, page.away = (row.home_wins, row.home_losses), (row.away_wins, row.away_losses)
            page.team_names.update({r.team_id: r.team for r in group.teams})
            break
    page.team_count, page.stats = _team_stats(team_id, competition, season)
    return page
