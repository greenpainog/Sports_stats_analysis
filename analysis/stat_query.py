"""Answer stat questions from the competition-aware tables.

    query_stats(["fg3_pct"], player="Nunn", last_n=5)
    query_stats(["turnovers", "assists"], player="Jerian Grant", opponent_over_500=True)
    query_stats(["fg3_pct"], player="Jerian Grant", opponent="Real Madrid", venue="away")
    query_stats(["total_rebounds"], team="Panathinaikos", opponent="Zalgiris",
                venue="away", without_player="Cedi Osman")
    query_stats(["points", "fg3_pct"], player="Fournier", with_player="Dorsey")
    query_stats(["points"], player="Hifi", against_player="Theis",
                seasons=["2025-26", "2026-27"])
    query_stats(["win_pct", "turnovers", "fg_pct"], team="Olympiacos", max_rest_hours=48)
    query_stats(["minutes", "plus_minus"], player="Campazzo", on_floor_with=["Tavares"])
    query_stats(["points", "fg_pct"], player="Campazzo", clutch=True)
    query_stats(["points_q4"], player="Campazzo")

Names are resolved through the alias tables. The SQL is always built here from
these arguments, never written by a caller (later, never by the LLM). Filters
are applied first and `last_n` is applied last: "last 5 games against Real"
means the 5 most recent games against Real.
"""
import inspect
from dataclasses import dataclass, field, replace

import database.db as db
from analysis import pbp_query
from analysis.pbp_query import CLUTCH_DESCRIPTION, EVENT_PERCENTAGES
from database.aliases import resolve_player, resolve_staff, resolve_team
from database.db import get_connection
from ingestion.play_by_play import EVENT_STATS

# Stats stored per game in game_stats. Ingestion must store exactly these
# names (a test checks the Euroleague mapping against this list).
COUNTING_STATS = (
    "points", "minutes",
    "fg2_made", "fg2_attempted", "fg3_made", "fg3_attempted", "ft_made", "ft_attempted",
    "offensive_rebounds", "defensive_rebounds", "total_rebounds",
    "assists", "steals", "turnovers", "blocks", "blocks_against",
    "fouls_committed", "fouls_received", "pir", "plus_minus",
    # From the shot list: field goals inside the paint, and points by situation.
    "paint_points", "paint_fg_made", "paint_fg_attempted",
    "fastbreak_points", "second_chance_points", "points_off_turnovers",
)

# Percentages are computed from summed makes and attempts. Averaging each
# game's percentage would give a 1/1 game the same weight as a 6/14 game.
PERCENTAGE_STATS = {
    "fg2_pct": (("fg2_made",), ("fg2_attempted",)),
    "fg3_pct": (("fg3_made",), ("fg3_attempted",)),
    "ft_pct": (("ft_made",), ("ft_attempted",)),
    "fg_pct": (("fg2_made", "fg3_made"), ("fg2_attempted", "fg3_attempted")),
    "paint_fg_pct": (("paint_fg_made",), ("paint_fg_attempted",)),
}

# Computed from the game result rather than stored. Works for teams and for
# players (the record of the player's team in the games he played).
RESULT_STATS = ("win_pct",)

# A team's points per quarter and half (Euroleague and EuroCup), from the
# header's quarter scores. Stored as "points" rows with period q1-q4 (and ot);
# read back as points_q1 ... and added up into the halves. A player's quarters
# come from his scoring events in the play-by-play.
QUARTER_STATS = ("points_q1", "points_q2", "points_q3", "points_q4", "points_first_half", "points_second_half")
HALVES = {"points_first_half": ("points_q1", "points_q2"), "points_second_half": ("points_q3", "points_q4")}

# query_stats(opponent_stats=...): what a team's opponents did in the same games, under this prefix.
OPPONENT_PREFIX = "opp_"


# Play-by-play questions (Euroleague, EuroCup and the NBA; see analysis/pbp_query.py):
# - on_floor_with / on_floor_without: the time a lineup condition held.
#   minutes, plus_minus, points_for and points_against come from the stints;
#   box-score stats (points, rebounds, fg_pct, ...) from the events.
# - clutch: only events in clutch time; the same stats except minutes.
# points_for / points_against (the team's points while the subject was on the
# floor) exist only here.
STINT_ONLY_STATS = ("points_for", "points_against", "possessions", "off_rating", "def_rating", "net_rating")
# Stats only known from the stints, so not in clutch time (which is counted from events alone).
NOT_IN_CLUTCH = ("minutes", "possessions", "off_rating", "def_rating", "net_rating")
PBP_BOX_STATS = tuple(EVENT_STATS) + EVENT_PERCENTAGES
MAX_ON_FLOOR_PLAYERS = 4

# "His stats", "full stats": a box score's line, in its order. A question asks for it with the one name
# BOX_SCORE; api.models.QuerySpec puts the stats in its place.
BOX_SCORE = "box_score"
BOX_LINE = ("minutes", "points", "fg2_made", "fg2_attempted", "fg3_made", "fg3_attempted", "ft_made", "ft_attempted",
            "offensive_rebounds", "defensive_rebounds", "total_rebounds", "assists", "steals", "turnovers", "blocks",
            "fouls_committed", "plus_minus", "pir")
MAIN_STATS = ("minutes", "points", "total_rebounds", "assists")  # of a box score line, where only a few fit


def is_box_line(stats):
    """True when the stats hold a whole box score line (a team's has no minutes)."""
    return set(BOX_LINE) - {"minutes"} <= set(stats)


def period_stat_name(stat_name, period):
    """('points', 'match') -> 'points'; ('points', 'q1') -> 'points_q1'."""
    return stat_name if period == "match" else f"{stat_name}_{period}"


def add_halves(values):
    """Add points_first_half/second_half to one game's {stat: value} when both quarters are there."""
    for half, quarters in HALVES.items():
        if all(q in values for q in quarters):
            values[half] = sum(values[q] or 0 for q in quarters)
    return values


VENUES = ("home", "away", "neutral")

# Competition name in a spec -> competitions.source_competition_id.
COMPETITIONS = {"euroleague": "E", "eurocup": "U", "greek_league": "GBL"}
LEAGUE_NAMES = {"euroleague": "Euroleague", "eurocup": "EuroCup", "greek_league": "Greek league", "nba": "NBA"}
# The leagues with a page of their own, which questions may name: the ones above, which projections and
# competition="all" cover, and the NBA (in its own file, so never mixed with the others).
LEAGUE_PAGES = {**COMPETITIONS, db.NBA: "NBA"}
# competition="all": every loaded league together (a question that names no
# league, about a player or club that plays in more than one).
ALL_LEAGUES = "all"
COMPETITION_SQL = """tg.season_id IN (SELECT s.id FROM seasons s JOIN competitions c ON c.id = s.competition_id
                                      WHERE c.source_competition_id = ?)"""


def competition_where(competition):
    """(SQL condition on team_games tg, params) for one competition; ("1 = 1", []) for all leagues."""
    if competition == ALL_LEAGUES:
        return "1 = 1", []
    if competition not in LEAGUE_PAGES:
        raise QueryError(f"competition must be one of {', '.join(LEAGUE_PAGES)} or {ALL_LEAGUES}.")
    return COMPETITION_SQL, [LEAGUE_PAGES[competition]]


def league_connection(competition):
    """The database a question about this league reads. A QueryError where the NBA isn't loaded (the public
    site): opening its file would create an empty one."""
    if competition == db.NBA and not db.has_nba():
        raise QueryError("The NBA isn't loaded here.")
    return get_connection(competition)


def question_phase(competition, phase, last_n=None):
    """The phase a question means. As the NBA counts them, averages, ranks and records are the regular
    season's unless the question names a phase; the last N games are the last N, whatever the phase."""
    return "regular_season" if competition == db.NBA and phase is None and last_n is None else phase


def own_stats(stats, competition):
    """The NBA has its own efficiency where Europe has PIR: a question about one gets the league's own."""
    if competition != db.NBA:
        return stats
    return list(dict.fromkeys("efficiency" if stat == "pir" else stat for stat in stats))


# The league of the game in team_games tg, as its competition code.
GAME_LEAGUE_SQL = """(SELECT c.source_competition_id FROM seasons s JOIN competitions c ON c.id = s.competition_id
                      WHERE s.id = tg.season_id)"""
LEAGUE_OF_CODE = {code: name for name, code in LEAGUE_PAGES.items()}


_stored_cache = {}


def stored_stats(conn, competition, entity_type=None):
    """Stat names stored for this competition's games (the Greek league has no
    plus_minus or shot-list stats). Cached until the number of games changes.
    Read from the league's newest three seasons: a stat kept in an older one is
    still kept today, and reading every season would take seconds.
    For all leagues: the stats stored in at least one of them."""
    if competition == ALL_LEAGUES:
        return set().union(*(stored_stats(conn, name, entity_type) for name in COMPETITIONS))
    games = conn.execute("SELECT COUNT(*), MAX(id) FROM games").fetchone()
    key = (db.NBA_DATABASE_FILE if competition == db.NBA else db.DATABASE_FILE, competition, entity_type, *games)
    if key not in _stored_cache:
        # entity_type written out (one of two fixed words): only then do the per-game indexes serve,
        # and otherwise SQLite reads the whole table.
        kinds = [entity_type] if entity_type else ["player", "team"]
        if not set(kinds) <= {"player", "team"}:
            raise ValueError(f"Unknown entity type {entity_type!r}.")
        sql = " UNION ".join(f"""SELECT DISTINCT stat_name, period FROM game_stats WHERE entity_type = '{kind}' AND game_id IN (
                     SELECT id FROM games WHERE season_id IN (
                         SELECT s.id FROM seasons s JOIN competitions c ON c.id = s.competition_id
                         WHERE c.source_competition_id = ? AND EXISTS (SELECT 1 FROM games g WHERE g.season_id = s.id)
                         ORDER BY s.name DESC LIMIT 3))
                  """ for kind in kinds)
        params = [LEAGUE_PAGES[competition]] * len(kinds)
        names = {period_stat_name(stat, period) for stat, period in conn.execute(sql, params)}
        _stored_cache[key] = names | {half for half, quarters in HALVES.items() if set(quarters) <= names}
    return _stored_cache[key]


class QueryError(ValueError):
    """The question cannot be answered as asked (unknown name, bad filter, ...).

    `candidates` lists possible matches when a name was ambiguous.
    """

    def __init__(self, message, candidates=None):
        super().__init__(message)
        self.candidates = candidates or []


@dataclass
class GameLine:
    game_id: int
    start_time: str
    opponent: str
    venue: str
    team_score: int
    opponent_score: int
    rest_hours: float  # since this team's previous loaded game; None if first
    opponent_rest_hours: float
    values: dict  # stat name -> value; percentages as "made/attempted"; win_pct as "W"/"L"
    competition: str = None  # the game's league, e.g. "greek_league"


@dataclass
class StatSummary:
    stat: str
    games: int
    total: float = None
    per_game: float = None
    made: float = None
    attempted: float = None
    pct: float = None  # 0-100, None when there were no attempts
    wins: int = None  # win_pct only
    losses: int = None
    value: float = None  # advanced stats (ratings, pace, ...), already rounded; on-floor: per 40 minutes


@dataclass
class QueryResult:
    subject: str
    subject_type: str  # "player" or "team"
    filters: dict
    games: list = field(default_factory=list)
    summary: dict = field(default_factory=dict)  # stat -> StatSummary
    on_floor: bool = False  # minutes/plus-minus/points are of the on-floor time, from stints
    scope: str = ""  # e.g. " with clutch time": which games the count covers
    notes: list = field(default_factory=list)  # e.g. games left out for broken play-by-play
    by_league: list = field(default_factory=list)  # all leagues, games in 2+: one LeagueSplit per league
    subject_id: int = None  # the player's or team's id (players.id / teams.id)

    def describe(self):
        """One readable line per stat, e.g. 'fg3_pct: 7/18 = 38.9% over 5 games'."""
        conditions = ", ".join(f"{k}={v}" for k, v in self.filters.items()) or "all games"
        notes = [f"  note: {note}" for note in self.notes]
        if not self.games:
            return "\n".join([f"{self.subject}: no games match ({conditions})."] + notes)
        count = len(self.games)
        lines = [f"{self.subject} ({conditions}), {count} game{'s' if count != 1 else ''}{self.scope}:"]
        for s in self.summary.values():
            if self.on_floor and s.stat == "minutes":
                lines.append(f"  minutes on the floor: {s.total:g} total ({s.per_game:.1f} per game)")
            else:
                name = s.stat.removeprefix(OPPONENT_PREFIX)
                lines.append(f"  {name if name == s.stat else f'opponents {name}'}: {self._shown(s)}")
        for split in self.by_league:
            parts = "; ".join(f"{s.stat} {self._shown(s)}" for s in split.summary.values())
            games = f"{split.games} game{'s' if split.games != 1 else ''}"
            lines.append(f"  {LEAGUE_NAMES.get(split.competition, split.competition)} only, {games}: {parts}")
        return "\n".join(lines + notes)

    def _shown(self, s):
        """One stat summary as text: '12.4 per game (62 total)', '7/18 = 38.9%', '3-2 = 60.0%'."""
        if s.games == 0:
            return "no games"
        if s.stat in pbp_query.RATING_STATS:
            shown = "n/a" if s.value is None else f"{s.value:{'+' if s.stat == 'net_rating' else ''}.1f}"
            return f"{shown} per 100 possessions"
        if self.on_floor and s.value is not None:
            sign = "+" if s.stat == "plus_minus" else ""  # +5 for a margin, 81 for points
            return (f"{s.total:{sign}g} total ({s.per_game:{sign}.1f} per game, "
                    f"{s.value:{sign}.1f} per 40 minutes)")
        if s.wins is not None:
            return f"{s.wins}-{s.losses} = {s.pct:.1f}%"
        if s.pct is not None or s.attempted is not None:
            pct = "n/a" if s.pct is None else f"{s.pct:.1f}%"
            return f"{s.made:g}/{s.attempted:g} = {pct}"
        return f"{s.per_game:.1f} per game ({s.total:g} total)"


@dataclass
class LeagueSplit:
    """One league's part of an all-leagues answer."""
    competition: str  # "euroleague", "greek_league", ...
    games: int
    summary: dict  # stat -> StatSummary, over this league's games only


def _resolve(resolver, text, label):
    result = resolver(text)
    if result.status == "match":
        return result.id, result.name
    if result.status == "ambiguous":
        names = ", ".join(name for _, name in result.candidates)
        plural = f"{label}es" if label.endswith("ch") else f"{label}s"  # coaches, players
        raise QueryError(f"'{text}' could mean several {plural}: {names}.", result.candidates)
    raise QueryError(f"No {label} named '{text}' in the database.")


# One row per team per game. Neutral-venue games are neither home nor away.
# rest_hours: hours since this team's previous game in the database (NULL for
# its first game), in any loaded competition: a Panathinaikos Greek league game
# on Sunday makes its Euroleague game on Tuesday short rest. Leagues that are
# not loaded are invisible, so for other clubs this is an upper bound.
# Every game twice, once from each team's side.
SIDES_CTE = """
WITH sides AS (
    SELECT g.id AS game_id, g.season_id, g.start_time, g.phase,
           g.home_team_id AS team_id, g.away_team_id AS opponent_id,
           CASE WHEN g.is_neutral_venue = 1 THEN 'neutral' ELSE 'home' END AS venue,
           g.home_score AS team_score, g.away_score AS opponent_score
    FROM games g
    UNION ALL
    SELECT g.id, g.season_id, g.start_time, g.phase,
           g.away_team_id, g.home_team_id,
           CASE WHEN g.is_neutral_venue = 1 THEN 'neutral' ELSE 'away' END,
           g.away_score, g.home_score
    FROM games g
)"""

# ... with the rest since each team's previous game. The rest needs every game of the team, so a filter only
# applies after all of them are read: use SIDES_CTE where the rest isn't needed.
TEAM_GAMES_CTE = SIDES_CTE + """,
team_games AS (
    SELECT sides.*,
           ROUND((julianday(start_time) - julianday(
               LAG(start_time) OVER (PARTITION BY team_id ORDER BY start_time)
           )) * 24, 1) AS rest_hours
    FROM sides
)
"""

# The opponent's wins/losses in the same season from games that started
# before this one: their record "as of the game date".
OPPONENT_RECORD_SQL = """
    (SELECT COUNT(*) FROM team_games p
     WHERE p.team_id = tg.opponent_id AND p.season_id = tg.season_id
       AND p.start_time < tg.start_time AND p.team_score {op} p.opponent_score)
"""


def query_stats(
    stats,
    player=None,
    team=None,
    opponent=None,
    venue=None,
    last_n=None,
    opponent_over_500=False,
    without_player=None,
    with_player=None,
    against_player=None,
    season=None,
    seasons=None,
    phase=None,
    competition="euroleague",
    max_rest_hours=None,
    min_rest_hours=None,
    player_threshold=None,
    coach=None,
    referee=None,
    on_floor_with=None,
    on_floor_without=None,
    clutch=False,
    similar_to=None,
    opponent_stats=None,
    opponent_is=None,
):
    """Return a QueryResult for one player or one team.

    stats: stored stat names ("assists", "total_rebounds", ...) and/or
        percentages from PERCENTAGE_STATS ("fg3_pct", ...).
    venue: "home", "away" or "neutral" (from the subject's point of view).
    opponent_over_500: only games where the opponent had more wins than
        losses in that season before the game.
    without_player: only games this player missed, in seasons when he played
        for the subject's team or the opponent (so games from before he
        joined do not count). Season-level: after a mid-season move, his old
        team's later games still count as "without" him.
    with_player: only games in which this player appeared (for either team).
    against_player: only games in which this player appeared for the
        subject's opponent (for a player subject: the other team, so games
        where they were teammates never count).
    season: season name such as "2024-25". seasons: several season names,
        e.g. ["2025-26", "2026-27"]; not with `season`.
    phase: e.g. "regular_season".
    coach: only games where the subject's own team (a player's team that game)
        was coached by this person. referee: only games this person refereed.
    competition: "euroleague" (default), "eurocup", "greek_league" or "nba". A player
        in several leagues is one player; this decides which games count.
    max_rest_hours / min_rest_hours: hours since the subject's team played
        its previous loaded game (e.g. max_rest_hours=48 for two games within
        48 hours). A team's first loaded game has no rest value and is left
        out by these filters. Games in every loaded league count (see above).
    player_threshold: {"player", "stat", "min", "max"}: only games in which
        this player played and his `stat` in that game was at least `min`
        and/or at most `max` (both inclusive), e.g. Lessort, minutes, min 30.
        Games he missed never count, not even for "max".
    on_floor_with / on_floor_without: lists of teammates who must be on the
        floor / off the floor at the same time as the subject (a player
        subject is on the floor himself). Stats then cover only that time,
        minutes, plus_minus, points_for, points_against from the stints. Games are first chosen
        by the other filters (last_n too), and then only games where the
        condition held for some time count. Games with broken substitution
        data (pbp_checks.problems) are left out and listed in `notes`.
        Box-score stats (points, assists, fg_pct, ...) then count the
        subject's events in that time.
    clutch: only clutch time (the last 5 minutes of the 4th quarter or
        overtime, score within 5): stats counted from the events, plus
        plus_minus / points_for / points_against; no minutes. Only games
        with clutch time (for a player: clutch time on the floor) count.
    opponent_stats: for a team, box-score stats its opponents had in the same games,
        reported as opp_<stat> (e.g. ["fg3_made"]: the threes it allowed).
    opponent_is: [{"stat", "side", "op", "value"}]: only games against teams whose own number meets every
        condition, e.g. pace < 74 (analysis/opponent_is.py), in that game's league and season.
    similar_to: {"team", "stats": [{"stat", "side"}], "count"}: only games against
        that team and the `count` teams most like it on those stats (analysis/similar.py),
        e.g. teams like Virtus on pace and threes allowed. Measured over the query's
        season (the latest of `seasons`; with neither, the latest loaded season). A
        player's own teams that season are never picked; notes name the teams.
    A player's points_q1 ... points_second_half come from his scoring events.
    """
    for name, hours in (("max_rest_hours", max_rest_hours), ("min_rest_hours", min_rest_hours)):
        if hours is not None and hours <= 0:
            raise QueryError(f"{name} must be more than 0.")
    if max_rest_hours is not None and min_rest_hours is not None and min_rest_hours > max_rest_hours:
        raise QueryError("min_rest_hours cannot be more than max_rest_hours.")
    if (player is None) == (team is None):
        raise QueryError("Ask about exactly one player or one team.")
    opponent_stats = list(opponent_stats or [])
    if opponent_stats and team is None:
        raise QueryError("opponent_stats need a team: what its opponents did in the same games.")
    if set(opponent_stats) & {*RESULT_STATS, "plus_minus"}:
        raise QueryError("opponent_stats are box-score stats; for the result ask the team's win_pct or plus_minus.")
    if venue is not None and venue not in VENUES:
        raise QueryError(f"venue must be one of {', '.join(VENUES)}.")
    if last_n is not None and last_n < 1:
        raise QueryError("last_n must be at least 1.")
    if not stats:
        raise QueryError("Ask for at least one stat.")
    if season is not None and seasons:
        raise QueryError("Give either season or seasons, not both.")
    if player_threshold is not None:
        threshold_stat = player_threshold.get("stat")
        low, high = player_threshold.get("min"), player_threshold.get("max")
        if threshold_stat not in COUNTING_STATS:
            raise QueryError(f"player_threshold stat must be one of: {', '.join(COUNTING_STATS)}.")
        if low is None and high is None:
            raise QueryError("player_threshold needs a min, a max or both.")
        if low is not None and high is not None and low > high:
            raise QueryError("player_threshold min cannot be more than max.")

    on_floor_with, on_floor_without = list(on_floor_with or []), list(on_floor_without or [])
    lineup = bool(on_floor_with or on_floor_without)
    # pbp_mode: answered from stints/events instead of the box score.
    pbp_mode = lineup or clutch or bool(set(stats) & set(STINT_ONLY_STATS))
    on_floor = pbp_mode and not clutch  # time on the floor is known (from the stints)
    player_quarters = player is not None and bool(set(stats) & set(QUARTER_STATS))
    if competition == ALL_LEAGUES and (pbp_mode or player_quarters or similar_to is not None):
        raise QueryError("Clutch time, on-floor, quarter and 'teams like' questions need one league: "
                         "name the Euroleague or the EuroCup.")
    if (pbp_mode or player_quarters) and competition == "greek_league":
        raise QueryError("This needs play-by-play (clutch time, who was on the floor, a player's quarters), "
                         f"which the {LEAGUE_NAMES[competition]} data doesn't have.")
    if (coach or referee) and competition == db.NBA:
        raise QueryError("The NBA data doesn't have coaches or referees.")
    phase = question_phase(competition, phase, last_n)
    stats, opponent_stats = own_stats(stats, competition), own_stats(opponent_stats, competition)
    if player_threshold is not None:
        threshold_stat = own_stats([threshold_stat], competition)[0]
    if pbp_mode and opponent_stats:
        raise QueryError("opponent_stats can't be asked with clutch or on-floor filters.")
    if pbp_mode:
        allowed = set(PBP_BOX_STATS) | {"plus_minus", "win_pct", "minutes", *STINT_ONLY_STATS}
        if clutch:
            allowed -= set(NOT_IN_CLUTCH)
        other = [s for s in stats if s not in allowed]
        if clutch and set(other) & set(NOT_IN_CLUTCH):
            raise QueryError("Minutes, possessions and ratings in clutch time aren't available; clutch stats "
                             "count events (points, shots, rebounds, assists, ...) and the plus-minus.")
        if other:
            raise QueryError(f"{', '.join(other)} can't be asked with clutch or on-floor filters; available: "
                             f"{', '.join(sorted(allowed))}.")
        if len(on_floor_with) + len(on_floor_without) > MAX_ON_FLOOR_PLAYERS:
            raise QueryError(f"Name at most {MAX_ON_FLOOR_PLAYERS} on-floor players.")

    conn = league_connection(competition)
    try:
        competition_sql, competition_params = competition_where(competition)
        # A team's plus-minus is its point margin, taken from the final score
        # (the source only gives plus-minus for players), so it is never stored.
        # Clutch and on-floor stats come from the stints and events, not game_stats.
        if not pbp_mode:
            # A player's quarters come from his events, not stored quarter rows.
            _check_stats(conn, [s for s in stats if not (team is not None and s == "plus_minus")
                                and not (player_quarters and s in QUARTER_STATS)]
                         + opponent_stats, competition)
        filters, where, params = {}, [competition_sql], list(competition_params)
        if competition != "euroleague":
            filters["competition"] = competition

        if player is not None:
            subject_id, subject = _resolve(lambda t: resolve_player(t, conn), player, "player")
            subject_type = "player"
            source = "team_games tg JOIN game_appearances ga ON ga.game_id = tg.game_id AND ga.team_id = tg.team_id"
            where.append("ga.player_id = ?")
        else:
            subject_id, subject = _resolve(lambda t: resolve_team(t, conn), team, "team")
            subject_type = "team"
            source = "team_games tg"
            where.append("tg.team_id = ?")
        params.append(subject_id)

        if opponent is not None:
            opponent_id, filters["opponent"] = _resolve(lambda t: resolve_team(t, conn), opponent, "team")
            where.append("tg.opponent_id = ?")
            params.append(opponent_id)
        if venue is not None:
            filters["venue"] = venue
            where.append("tg.venue = ?")
            params.append(venue)
        if opponent_over_500:
            filters["opponent_over_500"] = True
            where.append(f"{OPPONENT_RECORD_SQL.format(op='>')} > {OPPONENT_RECORD_SQL.format(op='<')}")
        if without_player is not None:
            absent_id, absent_name = _resolve(lambda t: resolve_player(t, conn), without_player, "player")
            filters["without_player"] = absent_name
            # Missed this game, AND played for one of these two teams in the
            # same season. Without the second part, every game from before
            # the player joined would count as a game "without" him.
            where.append("""
                NOT EXISTS (SELECT 1 FROM game_appearances x
                            WHERE x.game_id = tg.game_id AND x.player_id = ?)
                AND EXISTS (SELECT 1 FROM game_appearances r JOIN games rg ON rg.id = r.game_id
                            WHERE r.player_id = ? AND rg.season_id = tg.season_id
                              AND r.team_id IN (tg.team_id, tg.opponent_id))""")
            params += [absent_id, absent_id]
        if with_player is not None:
            present_id, filters["with_player"] = _resolve(
                lambda t: resolve_player(t, conn), with_player, "player"
            )
            if without_player is not None and present_id == absent_id:
                raise QueryError("A player cannot be both 'with' and 'without' in the same question.")
            where.append(
                "EXISTS (SELECT 1 FROM game_appearances w WHERE w.game_id = tg.game_id AND w.player_id = ?)"
            )
            params.append(present_id)
        if against_player is not None:
            rival_id, filters["against_player"] = _resolve(
                lambda t: resolve_player(t, conn), against_player, "player"
            )
            if rival_id == subject_id and subject_type == "player":
                raise QueryError("A player cannot play against himself.")
            # He appeared for the opponent's side of this game.
            where.append("""EXISTS (SELECT 1 FROM game_appearances v WHERE v.game_id = tg.game_id
                                    AND v.team_id = tg.opponent_id AND v.player_id = ?)""")
            params.append(rival_id)
        if season is not None:
            filters["season"] = season
            where.append("tg.season_id IN (SELECT id FROM seasons WHERE name = ?)")
            params.append(season)
        if seasons:
            names = sorted(set(seasons))
            filters["seasons"] = ", ".join(names)
            where.append(f"tg.season_id IN (SELECT id FROM seasons WHERE name IN ({', '.join('?' for _ in names)}))")
            params += names
        if phase is not None:
            filters["phase"] = phase
            where.append("tg.phase = ?")
            params.append(phase)
        similarity = None
        if similar_to is not None:
            similarity = _similar_opponents(conn, similar_to, subject_type, subject_id,
                                            season or (max(seasons) if seasons else None), phase, competition)
            filters["similar_to"] = (f"{similarity.reference.team} and the {len(similarity.teams)} teams most "
                                     f"like it ({', '.join(similarity.labels)})")
            ids = similarity.team_ids()
            where.append(f"tg.opponent_id IN ({', '.join('?' for _ in ids)})")
            params += ids
        # Coach: the subject's own team (a player's team in that game) was coached
        # by them. Referee: they refereed the game. Both from the game headers.
        for role, name, team_condition in (("coach", coach, "AND st.team_id = tg.team_id"),
                                           ("referee", referee, "")):
            if name is None:
                continue
            staff_id, filters[role] = _resolve(lambda t: resolve_staff(role, t, conn), name, role)
            where.append(f"""EXISTS (SELECT 1 FROM game_staff st WHERE st.game_id = tg.game_id AND st.role = ?
                             {team_condition} AND st.normalized = (SELECT normalized FROM game_staff WHERE id = ?))""")
            params += [role, staff_id]
        if max_rest_hours is not None:
            filters["max_rest_hours"] = max_rest_hours
            where.append("tg.rest_hours <= ?")
            params.append(max_rest_hours)
        if min_rest_hours is not None:
            filters["min_rest_hours"] = min_rest_hours
            where.append("tg.rest_hours >= ?")
            params.append(min_rest_hours)

        if player_threshold is not None:
            threshold_id, threshold_name = _resolve(
                lambda t: resolve_player(t, conn), player_threshold["player"], "player"
            )
            # Uses the uq_game_player_stat index (game_id, player_id, stat_name).
            condition = ["ps.game_id = tg.game_id", "ps.entity_type = 'player'",
                         "ps.player_id = ?", "ps.stat_name = ?"]
            threshold_params = [threshold_id, threshold_stat]
            bounds = []
            if low is not None:
                condition.append("ps.stat_value >= ?")
                threshold_params.append(low)
                bounds.append(f">= {low:g}")
            if high is not None:
                condition.append("ps.stat_value <= ?")
                threshold_params.append(high)
                bounds.append(f"<= {high:g}")
            filters["player_threshold"] = f"{threshold_name} {threshold_stat} {' and '.join(bounds)}"
            where.append(f"EXISTS (SELECT 1 FROM game_stats ps WHERE {' AND '.join(condition)})")
            params += threshold_params

        opponent_values_of = {}  # (season id, team id) -> its numbers, for the opponents that count
        if opponent_is is not None:
            from analysis import opponent_is as opponents

            filters["opponent_is"] = opponents.words(opponent_is)
            picked = conn.execute(f"""{TEAM_GAMES_CTE}
                SELECT DISTINCT tg.season_id, (SELECT name FROM seasons WHERE id = tg.season_id), {GAME_LEAGUE_SQL}
                FROM {source} WHERE {' AND '.join(where)}""", params).fetchall()
            problems = []  # seasons of a league that doesn't record one of the stats
            for season_id, season_name, code in picked:
                try:
                    teams = opponents.matching_teams(opponent_is, LEAGUE_OF_CODE[code], season_name)
                except QueryError as exc:
                    problems.append(str(exc))
                    continue
                for team_id, numbers in teams.items():
                    opponent_values_of[season_id, team_id] = numbers
            if picked and len(problems) == len(picked):
                raise QueryError(problems[0])
            by_season = {}
            for season_id, team_id in opponent_values_of:
                by_season.setdefault(season_id, []).append(team_id)
            # The ids are integers from the database itself, so they can go in as they are.
            where.append("(" + (" OR ".join(f"(tg.season_id = {sid} AND tg.opponent_id IN ({', '.join(map(str, ids))}))"
                                            for sid, ids in by_season.items()) or "0") + ")")

        sql = f"""{TEAM_GAMES_CTE}
            SELECT tg.game_id, tg.start_time, opp.name, tg.venue, tg.team_score, tg.opponent_score,
                   tg.rest_hours, ot.rest_hours, {GAME_LEAGUE_SQL}, tg.season_id, tg.opponent_id,
                   (SELECT name FROM seasons WHERE id = tg.season_id)
            FROM {source}
            JOIN teams opp ON opp.id = tg.opponent_id
            JOIN team_games ot ON ot.game_id = tg.game_id AND ot.team_id = tg.opponent_id
            WHERE {' AND '.join(where)}
            ORDER BY tg.start_time DESC"""
        if last_n is not None:
            filters["last_n"] = last_n
            sql += " LIMIT ?"
            params.append(last_n)

        game_rows = conn.execute(sql, params).fetchall()
        game_ids = [row[0] for row in game_rows]
        notes = []
        if competition == db.NBA and not (season or seasons or last_n):
            first = conn.execute("SELECT MIN(s.name) FROM seasons s JOIN games g ON g.season_id = s.id").fetchone()[0]
            notes.append(f"The NBA data starts in {first}: earlier seasons aren't counted.")
        # All leagues: what each league stores (the Greek league has no player plus_minus, ...).
        # A team's plus_minus is its margin, from the score, so every league has it.
        computed = {"plus_minus"} if subject_type == "team" else set()
        league_stats = ({LEAGUE_OF_CODE[row[8]]: stored_stats(conn, LEAGUE_OF_CODE[row[8]]) | computed
                         for row in game_rows} if competition == ALL_LEAGUES else {})
        if pbp_mode:
            values = _pbp_values(conn, subject_type, subject_id, game_ids, stats, clutch,
                                 on_floor_with, on_floor_without, filters, notes)
            game_rows = [row for row in game_rows if row[0] in values]
        else:
            values = _load_values(conn, subject_type, subject_id, game_ids)
            opponent_values = _load_values(conn, "team", subject_id, game_ids, opponents=True) if opponent_stats else {}
            if player_quarters:
                for game_id, quarters in pbp_query.player_quarter_values(conn, subject_id, game_ids).items():
                    values[game_id] = add_halves({**values.get(game_id, {}), **quarters})
    finally:
        conn.close()

    if opponent_is is not None:
        faced = {}
        for row in game_rows:
            faced.setdefault((row[11], LEAGUE_OF_CODE[row[8]], row[2]), opponent_values_of[row[9], row[10]])
        notes += [opponents.note(opponent_is, faced), *(f"Left out: {p}" for p in problems[:3])]
        if 0 < len(game_rows) < SIMILAR_FEW_GAMES and similarity is None:
            notes.append(f"SMALL SAMPLE: only {len(game_rows)} game{'s' if len(game_rows) != 1 else ''} "
                         "against these teams.")
    if similarity is not None:
        notes += _similar_notes(similarity, subject, game_rows)
    if similarity is not None or opponent_is is not None:
        # The same question against everyone: the number to compare with, in the same result.
        args = {k: v for k, v in locals().items() if k in QUERY_ARGS}
        few = [s for s in MAIN_STATS if s in stats] if is_box_line(stats) else stats
        baseline = query_stats(**{**args, "stats": few, "similar_to": None, "opponent_is": None})
        lines = baseline.describe().splitlines()
        shown = [line.strip() for line in lines[1:] if not line.strip().startswith("note:")]
        if is_box_line(stats):  # without the split by league
            shown = shown[:len(few)]
        count = len(baseline.games)
        notes.append(f"For comparison, all {count} game{'s' if count != 1 else ''} without this filter: "
                     + "; ".join(shown))
    scope = " with clutch time" if clutch else " with on-floor time" if on_floor else ""
    result = QueryResult(subject=subject, subject_type=subject_type, filters=filters,
                         on_floor=on_floor, scope=scope, notes=notes, subject_id=subject_id)
    for game_id, start_time, opp_name, game_venue, team_score, opp_score, rest, opp_rest, code, *_ in reversed(game_rows):
        # Basketball has no draws, so a game is either a win or a loss.
        values.setdefault(game_id, {})["win"] = 1 if team_score > opp_score else 0
        if subject_type == "team" and not pbp_mode:
            values[game_id]["plus_minus"] = team_score - opp_score
        result.games.append(GameLine(
            game_id, start_time, opp_name, game_venue, team_score, opp_score, rest, opp_rest,
            {k: round(v, 2) if on_floor and k == "minutes" else v
             for k, v in _game_values(stats, values[game_id]).items()}
            | {OPPONENT_PREFIX + k: v
               for k, v in (_game_values(opponent_stats, opponent_values.get(game_id, {})) if opponent_stats
                            else {}).items()},
            LEAGUE_OF_CODE.get(code),
        ))
    if league_stats:
        result.summary, result.by_league = _league_summaries(stats, values, result.games, league_stats, notes)
    else:
        result.summary = {stat: _summarise(stat, values, [g.game_id for g in result.games]) for stat in stats}
    if opponent_stats:
        _add_opponents(result, opponent_stats, opponent_values, league_stats)
    if set(stats) & set(pbp_query.RATING_STATS):
        sums = {k: sum(values[g.game_id][k] for g in result.games)
                for k in ("points_for", "points_against", "possessions")}
        rated = pbp_query.ratings(sums["points_for"], sums["points_against"], sums["possessions"])
        for stat in pbp_query.RATING_STATS:
            if stat in result.summary:
                value = rated[stat]
                result.summary[stat] = StatSummary(stat, len(result.games),
                                                   value=None if value is None else round(value, 1))
    if on_floor:
        minutes = sum(values[g.game_id]["minutes"] for g in result.games)
        for stat, summary in result.summary.items():
            if summary.total is not None and stat != "minutes" and minutes:
                summary.value = round(summary.total / minutes * 40, 1)  # per 40 minutes on the floor
            if summary.total is not None:
                summary.total = round(summary.total, 2)
    return result


QUERY_ARGS = tuple(inspect.signature(query_stats).parameters)  # to repeat a query without one filter
SIMILAR_FEW_GAMES = 5  # under this many games against the similar teams, say it's a small sample


def _similar_opponents(conn, similar_to, subject_type, subject_id, season, phase, competition):
    """The Similarity for a similar_to filter (see query_stats)."""
    from analysis.similar import similar_teams

    if season is None:
        rows = conn.execute(
            """SELECT MAX(s.name) FROM seasons s JOIN games g ON g.season_id = s.id
               JOIN competitions c ON c.id = s.competition_id WHERE c.source_competition_id = ?""",
            (LEAGUE_PAGES[competition],)).fetchone()
        season = rows[0]
    if subject_type == "team":
        exclude = {subject_id}
    else:  # the teams he played for that season: he can't play against them
        exclude = {team_id for (team_id,) in conn.execute(
            """SELECT DISTINCT ga.team_id FROM game_appearances ga JOIN games g ON g.id = ga.game_id
               JOIN seasons s ON s.id = g.season_id JOIN competitions c ON c.id = s.competition_id
               WHERE ga.player_id = ? AND s.name = ? AND c.source_competition_id = ?""",
            (subject_id, season, LEAGUE_PAGES[competition]))}
    stats = [(s["stat"], s.get("side") or "team") for s in similar_to.get("stats") or []]
    return similar_teams(similar_to.get("team"), stats, season, competition=competition, phase=phase,
                         count=similar_to.get("count") or 5, exclude=exclude)


def _similar_notes(similarity, subject, game_rows):
    notes = [f"Teams like {similarity.describe()}. Closest first, from {similarity.season} to date."]
    opponents = {row[2] for row in game_rows}
    if similarity.reference_excluded:
        notes.append(f"{similarity.reference.team} is {subject}'s own team, so only the similar teams count.")
    elif similarity.reference.team not in opponents:
        notes.append(f"{subject} has no games against {similarity.reference.team} in these games.")
    if len(game_rows) < SIMILAR_FEW_GAMES:
        notes.append(f"SMALL SAMPLE: only {len(game_rows)} game{'s' if len(game_rows) != 1 else ''} "
                     "against these teams.")
    return notes


def _pbp_values(conn, subject_type, subject_id, game_ids, stats, clutch, with_names, without_names,
                filters, notes):
    """{game_id: {stat: value}} for clutch and on-floor questions (see pbp_query).

    Resolves the on-floor names into `filters`, explains left-out games in
    `notes`, and returns only games where the condition held at some point.
    """
    with_ids, without_ids, named = [], [], []
    for names, ids, key in ((with_names, with_ids, "on_floor_with"),
                            (without_names, without_ids, "on_floor_without")):
        shown = []
        for name in names:
            player_id, player_name = _resolve(lambda t: resolve_player(t, conn), name, "player")
            ids.append(player_id)
            named.append((player_id, name))
            shown.append(player_name)
        if shown:
            filters[key] = ", ".join(shown)
    if clutch:
        filters["clutch"] = CLUTCH_DESCRIPTION
    all_ids = with_ids + without_ids
    if len(set(all_ids)) != len(all_ids):
        raise QueryError("Each on-floor player may be named only once (not both on and off the floor).")
    if subject_type == "player" and subject_id in all_ids:
        raise QueryError("The player asked about is always on the floor in his own on-floor stats; "
                         "name only his teammates.")

    # A team's clutch stats need no lineups; anything about who was on the floor does.
    need_lineups = bool(all_ids) or subject_type == "player" or not clutch
    usable = pbp_query.usable_games(conn, game_ids, need_lineups, notes, need_clock=clutch)
    if not usable:
        return {}
    failed = pbp_query.check_teammates(conn, subject_type, subject_id, usable, named)
    if failed:
        raise QueryError(f"'{failed}' wasn't on the same team as the subject in any of these games.")

    if clutch:
        return pbp_query.event_values(conn, subject_type, subject_id, usable, True, with_ids, without_ids)
    values = pbp_query.stint_values(conn, subject_type, subject_id, usable, with_ids, without_ids)
    if set(stats) & set(PBP_BOX_STATS):
        events = pbp_query.event_values(conn, subject_type, subject_id, list(values), False,
                                        with_ids, without_ids)
        for game_id, game in values.items():
            counted = events.get(game_id, {})
            game.update({stat: counted.get(stat, 0) for stat in EVENT_STATS})
    return values


def stat_available(stat, stored):
    """True when `stat` can be answered from the stored stat names `stored` (see stored_stats)."""
    return stat in RESULT_STATS or stat in stored or (
        stat in PERCENTAGE_STATS and set(sum(PERCENTAGE_STATS[stat], ())) <= stored)


def _check_stats(conn, stats, competition="euroleague"):
    stored = stored_stats(conn, competition)
    unknown = [s for s in stats if not stat_available(s, stored)]
    if unknown:
        where = "" if competition == "euroleague" else f" for the {LEAGUE_NAMES.get(competition, competition)}"
        raise QueryError(f"Unknown stat(s){where}: {', '.join(unknown)}.")


def _add_opponents(result, stats, values, league_stats):
    """The opponents' stats in the result's games, next to the team's own, as opp_<stat>."""
    if league_stats:
        summary, by_league = _league_summaries(stats, values, result.games, league_stats, result.notes)
        for own, theirs in zip(result.by_league, by_league):  # the same games, so the same leagues in order
            own.summary.update(_as_opponents(theirs.summary))
    else:
        summary = {stat: _summarise(stat, values, [g.game_id for g in result.games]) for stat in stats}
    result.summary.update(_as_opponents(summary))


def _as_opponents(summary):
    return {OPPONENT_PREFIX + stat: replace(s, stat=OPPONENT_PREFIX + stat) for stat, s in summary.items()}


def _load_values(conn, subject_type, subject_id, game_ids, opponents=False):
    """{game_id: {stat_name: value}} for the subject (or, with opponents, the other team) in the given games."""
    if not game_ids:
        return {}
    column = "player_id" if subject_type == "player" else "team_id"
    placeholders = ", ".join("?" for _ in game_ids)
    rows = conn.execute(
        f"""SELECT game_id, stat_name, period, stat_value FROM game_stats
            WHERE entity_type = ? AND {column} {'<>' if opponents else '='} ? AND game_id IN ({placeholders})""",
        [subject_type, subject_id, *game_ids],
    ).fetchall()
    values = {}
    for game_id, stat_name, period, value in rows:
        values.setdefault(game_id, {})[period_stat_name(stat_name, period)] = value
    return {game_id: add_halves(game) for game_id, game in values.items()}


def _game_values(stats, game_values):
    shown = {}
    for stat in stats:
        if stat == "win_pct":
            shown[stat] = "W" if game_values["win"] else "L"
        elif stat in PERCENTAGE_STATS:
            made_cols, attempt_cols = PERCENTAGE_STATS[stat]
            made = sum(game_values.get(c) or 0 for c in made_cols)
            attempted = sum(game_values.get(c) or 0 for c in attempt_cols)
            shown[stat] = f"{made:g}/{attempted:g}"
        else:
            shown[stat] = game_values.get(stat)
    return shown


def _league_summaries(stats, values, games, league_stats, notes):
    """All leagues: (summary over every game, [LeagueSplit, ...] when 2+ leagues).

    A stat counts only the games of leagues that record it (the Greek league has no
    player plus_minus), so those games don't pull the average down as zeros.
    """
    leagues = [name for name in COMPETITIONS if name in league_stats]  # Euroleague first
    summary = {}
    for stat in stats:
        counted = [g.game_id for g in games if stat_available(stat, league_stats[g.competition])]
        summary[stat] = _summarise(stat, values, counted)
        missing = [LEAGUE_NAMES[name] for name in leagues if not stat_available(stat, league_stats[name])]
        if missing and counted and not is_box_line(stats):  # one column of a whole line: its cells are empty
            notes.append(f"{stat}: not recorded in the {' or '.join(missing)}, so only the other games count.")
    if len(leagues) < 2:
        return summary, []
    splits = []
    for name in leagues:
        ids = [g.game_id for g in games if g.competition == name]
        splits.append(LeagueSplit(name, len(ids), {
            stat: _summarise(stat, values, ids if stat_available(stat, league_stats[name]) else [])
            for stat in stats}))
    return summary, splits


def _summarise(stat, values, game_ids):
    if stat in QUARTER_STATS:  # only games whose quarter scores were recorded, not zeros for the rest
        game_ids = [g for g in game_ids if stat in values.get(g, {})]
    games = len(game_ids)
    if stat == "win_pct":
        wins = sum(values[g]["win"] for g in game_ids)
        pct = round(100 * wins / games, 1) if games else None
        return StatSummary(stat, games, pct=pct, wins=wins, losses=games - wins)
    if stat in PERCENTAGE_STATS:
        made_cols, attempt_cols = PERCENTAGE_STATS[stat]
        made = sum(values.get(g, {}).get(c) or 0 for g in game_ids for c in made_cols)
        attempted = sum(values.get(g, {}).get(c) or 0 for g in game_ids for c in attempt_cols)
        pct = round(100 * made / attempted, 1) if attempted else None
        return StatSummary(stat, games, made=made, attempted=attempted, pct=pct)
    total = sum(values.get(g, {}).get(stat) or 0 for g in game_ids)
    per_game = round(total / games, 2) if games else None
    return StatSummary(stat, games, total=total, per_game=per_game)
