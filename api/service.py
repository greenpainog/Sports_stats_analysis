"""Run a validated QuerySpec, including comparisons. Used by /query, /ask and the eval."""
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Callable, Optional

from analysis.advanced import ADVANCED_PLAYER_STATS, ADVANCED_TEAM_STATS
from analysis.lineups import lineup_rankings
from analysis.player_rankings import player_profile, player_rankings
from analysis.rankings import matchup, team_rankings
from analysis.stat_query import (ALL_LEAGUES, BOX_LINE, COMPETITIONS, LEAGUE_PAGES, PERCENTAGE_STATS, QUARTER_STATS, STINT_ONLY_STATS, QueryError,
                                  _resolve, is_box_line, league_connection, query_stats, stat_available, stored_stats)
from analysis.teams import BOX_STATS
from database.aliases import nba_star, resolve_player, resolve_team
from database.db import NBA, get_connection, has_nba
from api.models import (
    ComparisonSide,
    LineupRow,
    LineupSpec,
    LineupsResponse,
    MatchupResponse,
    MatchupSpec,
    PlayerProfileResponse,
    PlayerProfileSpec,
    PlayerRankingRow,
    PlayerRankingSpec,
    PlayerRankingsResponse,
    QueryResponse,
    QuerySpec,
    RankingRow,
    RankingSpec,
    RankingsResponse,
)


def _run(spec: QuerySpec) -> QueryResponse:
    """The spec's result. A player's always starts with his minutes, asked for or not (the user's rule):
    a number means little without them. Left out only where there are none: clutch time, or data without them."""
    filters = spec.model_dump(exclude={"compare", "show_games"})
    if is_box_line(spec.stats) and spec.competition != ALL_LEAGUES:
        filters["stats"] = _recorded(spec)
    if spec.player is not None and not spec.clutch:
        try:
            return _response(query_stats(**{**filters, "stats": ["minutes", *(s for s in filters["stats"] if s != "minutes")]}))
        except QueryError:  # no minutes stored; any other problem is raised again below
            pass
    return _response(query_stats(**filters))


def _recorded(spec: QuerySpec) -> list:
    """A box score line without what the league doesn't record (a Greek League player's plus-minus)."""
    conn = league_connection(spec.competition)
    try:
        stored = stored_stats(conn, spec.competition) | ({"plus_minus"} if spec.team else set())
    finally:
        conn.close()
    if spec.competition == NBA:  # its own efficiency stands for PIR there (own_stats)
        stored = stored | {"pir"}
    return [s for s in spec.stats if s not in BOX_LINE or stat_available(s, stored)] or spec.stats


def _response(result) -> QueryResponse:
    return QueryResponse(
        subject=result.subject,
        subject_type=result.subject_type,
        subject_id=result.subject_id,
        filters=result.filters,
        games=[asdict(game) for game in result.games],
        summary={stat: asdict(summary) for stat, summary in result.summary.items()},
        notes=result.notes,
        answer=result.describe(),
        by_league=[{"competition": s.competition, "games": s.games,
                    "summary": {stat: asdict(x) for stat, x in s.summary.items()}} for s in result.by_league],
    )


# Box-score stats a list of games can show (ratings come only from play-by-play there, so they are left out).
LISTED_STATS = {*BOX_STATS, *QUARTER_STATS, *PERCENTAGE_STATS, "win_pct"}


def _value(s):
    """One stat summary as short text: '45.0% (9/20)', '3-2 (60.0%)', '12.4 per game'."""
    if s.games == 0:
        return "no games"
    if s.stat in ("off_rating", "def_rating", "net_rating"):
        sign = "+" if s.stat == "net_rating" else ""
        return "n/a" if s.value is None else f"{s.value:{sign}.1f} per 100 possessions"
    if s.wins is not None:
        return f"{s.wins}-{s.losses} ({s.pct:.1f}%)"
    if s.attempted is not None:
        return "no attempts" if s.pct is None else f"{s.pct:.1f}% ({s.made:g}/{s.attempted:g})"
    if s.value is not None and s.total is not None:  # on-floor: the total and per 40 minutes say more
        sign = "+" if s.stat == "plus_minus" else ""
        return f"{s.total:{sign}g} total ({s.value:{sign}.1f} per 40 min)"
    if s.stat == "minutes":
        return f"{s.per_game:.1f} per game ({s.total:g} total)"
    return f"{s.per_game:.1f} per game"


# --- "The most points in a game": one game, not an average -------------------

_BEST_GAME = re.compile(
    r"\b(?:most|highest|high|best|max(?:imum)?|biggest|top|fewest|lowest|worst|least)\b[^?.]*?"
    r"\b(?:in|of|for) (?:a|one|any|his)(?: single| best)? (?:game|night|match)\b"
    r"|\bsingle[- ]game\b|\b(?:career|season|scoring)[- ]?(?:best|highs?|low)\b"
    r"|\b(?:highest|lowest|best|worst|biggest|top)(?:[- ](?:scoring|rebounding|assists?|points?))? (?:game|night|performance|match)\b"
    r"|\b(?:in|on) which (?:game|night)\b", re.IGNORECASE)
_LOWEST = re.compile(r"\b(?:fewest|lowest|worst|least|low)\b", re.IGNORECASE)
_AVERAGE = re.compile(r"\b(?:average[sd]?|averaging|avg|mean|per[ -]game|ppg|rpg|apg)\b|\brank", re.IGNORECASE)


def asks_best_game(question: str) -> bool:
    """True for "most points in a game", "highest scoring game", "career high": a single game is asked for."""
    return bool(_BEST_GAME.search(question or "")) and not _AVERAGE.search(question)


def _extreme(result: QueryResponse, stat, lowest=False):
    """(value, [its games, oldest first]) of the best (or lowest) single game, or None for a stat without one."""
    games = [g for g in result.games if isinstance(g.values.get(stat), (int, float))]
    if not games or stat in PERCENTAGE_STATS or stat == "win_pct":
        return None
    value = (min if lowest else max)(g.values[stat] for g in games)
    return value, sorted((g for g in games if g.values[stat] == value), key=lambda g: g.start_time)


def _game_words(g):
    day = datetime.strptime(g.start_time[:10], "%Y-%m-%d")
    where = {"home": "vs", "away": "at"}.get(g.venue, "vs")
    outcome = "" if g.team_score is None else f", {'W' if g.team_score > g.opponent_score else 'L'} {g.team_score}-{g.opponent_score}"
    return f"{day.day} {day:%b %Y} {where} {g.opponent}{outcome}"


def highs_text(result: QueryResponse) -> str:
    """The highest single game of each stat, over every game of the result (an agent sees only the newest ones)."""
    parts = []
    for stat in [s for s in result.summary if s != "minutes"] or result.summary:
        found = _extreme(result, stat)
        if found:
            value, games = found
            parts.append(f"{stat} {value:g} ({_game_words(games[-1])}{f'; {len(games)} such games' if len(games) > 1 else ''})")
    return "Highest in one game: " + "; ".join(parts) + "." if parts else ""


def best_game_text(question: str, spec: QuerySpec, result: QueryResponse) -> Optional[str]:
    """The sentence that answers "his most points in a game", or None when the question isn't that."""
    if not asks_best_game(question) or result.comparison or not result.games:
        return None
    stats = ["points"] if is_box_line(spec.stats) else [s for s in spec.stats if s != "minutes"] or ["minutes"]
    lowest = bool(_LOWEST.search(question))
    found = _extreme(result, stats[0], lowest)
    if found is None:
        return None
    value, games = found
    names = {"total_rebounds": "rebounds", "fg3_made": "threes", "ft_made": "free throws made", "pir": "PIR"}
    name = names.get(stats[0], stats[0].replace("_", " "))
    when = " and ".join(_game_words(g) for g in games[:3]) + (f" and {len(games) - 3} more" if len(games) > 3 else "")
    span = f"{len(result.games)} game{'s' if len(result.games) != 1 else ''}"
    span += f" in {spec.season}" if spec.season else ""
    span += " (regular season)" if result.filters.get("phase") == "regular_season" else ""
    return f"{result.subject}'s {'lowest' if lowest else 'highest'} in one game is {value:g} {name}: {when} (out of {span})."


def comparison_text(base: QueryResponse, sides: list[ComparisonSide]) -> str:
    conditions = ", ".join(f"{k}={v}" for k, v in base.filters.items()) or "all games"
    lines = [f"{base.subject} ({conditions}), compared:"]
    for side in sides:
        count = len(side.result.games)
        lines.append(f"  {side.label}: {count} game{'s' if count != 1 else ''}")
        lines += [f"    note: {note}" for note in side.result.notes]
    for stat in base.summary:
        parts = [f"{side.label} {_value(side.result.summary[stat])}" for side in sides]
        lines.append(f"  {stat}: " + " | ".join(parts))
    return "\n".join(lines)


def answer_spec(spec: QuerySpec) -> QueryResponse:
    """The result for the shared filters, plus one result per side when comparing.

    Raises QueryError for unknown or ambiguous names, like query_stats.
    """
    response = _run(spec)
    if spec.compare:
        response.comparison = [
            ComparisonSide(label=label, result=_run(side)) for label, side in spec.side_specs()
        ]
        response.answer = comparison_text(response, response.comparison)
    return response


# --- Rankings ----------------------------------------------------------------

def _row(row) -> RankingRow:
    return RankingRow(team=row.team, team_id=row.team_id, games=row.games, values=row.values, ranks=row.ranks,
                      summary={stat: asdict(s) for stat, s in row.summary.items()})


def rankings_spec(spec: RankingSpec) -> RankingsResponse:
    r = team_rankings(**spec.model_dump())
    return RankingsResponse(stats=r.stats, filters=r.filters, per=r.per, side=r.side,
                            team_count=len(r.teams), teams=[_row(row) for row in r.teams])


def _cell(value, rank, count, decimals=1):
    shown = "-" if value is None else f"{value:.{decimals}f}"
    return f"{shown} (#{rank}/{count})" if rank is not None else shown


def matchup_text(m) -> str:
    count, count_b = len(m.rankings.teams), len(m.rankings_b.teams)
    a, b = m.team_a, m.team_b
    width = max(len(stat) for stat in m.rankings.stats)
    if m.rankings_b is m.rankings:
        lines = [f"{a.team} ({a.games} games) vs {b.team} ({b.games} games), ranks out of {count} teams:"]
    else:  # each team at its own venue, ranked among every team's games there
        venue_a = m.rankings.filters.get("venue", "all games")
        venue_b = m.rankings_b.filters["venue"]
        out_of = f"{count} teams" if count == count_b else f"{count} and {count_b} teams"
        lines = [f"{a.team} {venue_a} ({a.games} games) vs {b.team} {venue_b} ({b.games} games), "
                 f"ranks out of {out_of}, each among the games at its venue:"]
    for stat in m.rankings.stats:
        # ft_rate (0.352) and ast_to (1.37) need more than one decimal.
        decimals = ADVANCED_TEAM_STATS[stat].decimals if stat in ADVANCED_TEAM_STATS else 1
        lines.append(f"  {stat:<{width}}  {_cell(a.values[stat], a.ranks[stat], count, decimals):>16}"
                     f"  {_cell(b.values.get(stat), b.ranks.get(stat), count_b, decimals):>16}")
    return "\n".join(lines)


# Which way is better, for best_ranks (the same rule as the team page, analysis/teams.py).
NEUTRAL_TEAM_STATS = {"pace", "possessions", "fg3a_rate"}


def _lower_is_better(stat, side):
    from analysis.teams import OPPONENT_HIGHER_IS_BETTER, OWN_LOWER_IS_BETTER

    if side == "opponent":
        return stat not in OPPONENT_HIGHER_IS_BETTER | {"forced_turnovers", "forced_tov_pct"}
    return stat in OWN_LOWER_IS_BETTER


def best_ranks(rankings, row):
    """stat -> rank of `row` among every team, 1 = best (ties share the better rank)."""
    ranks = {}
    for stat in rankings.stats:
        mine = row.values.get(stat)
        if stat in NEUTRAL_TEAM_STATS or mine is None:
            continue
        lower = _lower_is_better(stat, rankings.side)
        values = [r.values.get(stat) for r in rankings.teams if r.values.get(stat) is not None]
        ranks[stat] = 1 + sum(1 for v in values if (v < mine if lower else v > mine))
    return ranks


MAX_LISTED_STATS = 8  # columns in a team's list of games


def _last_games(spec: MatchupSpec, team, venue, stats) -> Optional[QueryResponse]:
    """The last_n games behind one side of a matchup, one by one; None where query_stats can't pick the same games."""
    if spec.last_n is None or spec.result or spec.max_margin:
        return None
    listed = [s for s in (stats if spec.stats else []) if s in LISTED_STATS][:MAX_LISTED_STATS]
    allowed = listed if spec.side == "opponent" else []
    if spec.stats and "forced_turnovers" in spec.stats:
        allowed = [*allowed, "turnovers"]
    try:
        return _response(query_stats(
            listed or ["points"], team=team, opponent_stats=allowed or None, venue=venue,
            last_n=spec.last_n, season=spec.season, phase=spec.phase, competition=spec.competition))
    except QueryError:
        return None


def matchup_spec(spec: MatchupSpec) -> MatchupResponse:
    filters = spec.model_dump(exclude={"team_a", "team_b"})
    m = matchup(spec.team_a, spec.team_b, **filters)
    r = m.rankings
    a, b = _row(m.team_a), _row(m.team_b)
    a.best_ranks, b.best_ranks = best_ranks(r, m.team_a), best_ranks(m.rankings_b, m.team_b)
    own_venue = m.rankings_b is not r  # team_b ranked among every team's games at its own venue
    return MatchupResponse(
        stats=r.stats, filters={**r.filters, "venue_b": spec.venue_b} if own_venue else r.filters,
        per=r.per, side=r.side, team_count=len(r.teams), team_b_count=len(m.rankings_b.teams) if own_venue else None,
        team_a=a, team_b=b, answer=matchup_text(m),
        team_a_games=_last_games(spec, m.team_a.team, spec.venue, r.stats),
        team_b_games=_last_games(spec, m.team_b.team, spec.venue_b or spec.venue, r.stats))


# --- Player rankings ---------------------------------------------------------

def _player_row(row) -> PlayerRankingRow:
    return PlayerRankingRow(player=row.player, team=row.team, games=row.games,
                            minutes_per_game=row.minutes_per_game, qualified=row.qualified,
                            values=row.values, ranks=row.ranks,
                            summary={stat: asdict(s) for stat, s in row.summary.items()})


def _player_decimals(stat):
    return ADVANCED_PLAYER_STATS[stat].decimals if stat in ADVANCED_PLAYER_STATS else 1


def player_rankings_spec(spec: PlayerRankingSpec) -> PlayerRankingsResponse:
    r = player_rankings(**spec.model_dump())
    return PlayerRankingsResponse(stats=r.stats, filters=r.filters, per=r.per, min_games=r.min_games,
                                  ranked_count=r.ranked_count, unranked=r.unranked,
                                  players=[_player_row(row) for row in r.players])


def profile_text(p) -> str:
    row, r = p.player, p.rankings
    head = f"{row.player} ({row.team}), {row.games} games, {row.minutes_per_game:.1f} min per game"
    if not row.qualified:
        head += f": not ranked, needs {r.min_games}+ games"
    lines = [head + f"; ranks out of {r.ranked_count} players:"]
    width = max(len(stat) for stat in r.stats)
    for stat in r.stats:
        lines.append(f"  {stat:<{width}}  {_cell(row.values[stat], row.ranks[stat], r.ranked_count, _player_decimals(stat))}")
    return "\n".join(lines)


def player_profile_spec(spec: PlayerProfileSpec) -> PlayerProfileResponse:
    p = player_profile(**spec.model_dump(exclude={"limit"}))
    r = p.rankings
    return PlayerProfileResponse(stats=r.stats, filters=r.filters, per=r.per, min_games=r.min_games,
                                 ranked_count=r.ranked_count, player=_player_row(p.player), answer=profile_text(p))


# --- Ranking questions from /ask ---------------------------------------------

def _filters_text(filters):
    return ", ".join(f"{k}={v}" for k, v in filters.items()) or "all games"


def _team_in(filters):
    """resolve_team in the file of the league a result is about."""
    return lambda text: resolve_team(text, competition=filters.get("competition"))


def team_rankings_text(r: RankingsResponse, focus_team=None) -> str:
    """Where one team ranks in each stat, or the full table for the first stat."""
    count = r.team_count
    head = f"Team rankings ({_filters_text(r.filters)}; per {r.per}"
    head += ", what teams allowed" if r.side == "opponent" else ""
    if not r.teams:
        return head + "): no games match."
    if focus_team is not None:
        team_id, name = _resolve(_team_in(r.filters), focus_team, "team")
        row = next((t for t in r.teams if t.team == name), None)
        if row is None:
            return f"{head}): {name} has no games matching these filters."
        lines = [f"{head}), {name} ({row.games} games), ranks out of {count} teams:"]
        for stat in r.stats:
            leader = min((t for t in r.teams if t.ranks[stat] is not None), key=lambda t: t.ranks[stat], default=None)
            best = f"   (#1 {leader.team} {_shown(leader.values[stat], stat)})" if leader and leader.team != name else ""
            lines.append(f"  {stat}: {_cell(row.values[stat], row.ranks[stat], count, _decimals(stat))}{best}")
        return "\n".join(lines)
    stat = r.stats[0]
    lines = [f"{head}), by {stat}:"]
    lines += [f"  {t.ranks[stat] or '-':>2}. {t.team}  {_shown(t.values[stat], stat)}" for t in r.teams]
    if len(r.stats) > 1:
        lines.append(f"  (Ranks for {', '.join(r.stats[1:])} are in the result.)")
    return "\n".join(lines)


def player_rankings_text(r: PlayerRankingsResponse) -> str:
    stat = r.stats[0]
    lines = [f"Player rankings by {stat} ({_filters_text(r.filters)}; per {r.per}; "
             f"{r.min_games}+ games, out of {r.ranked_count} players):"]
    for p in r.players:
        lines.append(f"  {p.ranks[stat] or '-':>3}. {p.player} ({p.team})  {_shown(p.values[stat], stat)}"
                     f"  [{p.games} games]")
    return "\n".join(lines)


def _decimals(stat):
    for table in (ADVANCED_TEAM_STATS, ADVANCED_PLAYER_STATS):
        if stat in table:
            return table[stat].decimals
    return 1


def _shown(value, stat):
    return "-" if value is None else f"{value:.{_decimals(stat)}f}"


# --- Lineups ------------------------------------------------------------------

def lineups_spec(spec: LineupSpec) -> LineupsResponse:
    r = lineup_rankings(**spec.model_dump())
    rows = [LineupRow(players=l.players, games=l.games, minutes=round(l.minutes, 2), points_for=l.points_for,
                      points_against=l.points_against, plus_minus=l.plus_minus,
                      net_per_40=round(l.per_40(l.plus_minus), 1), small_sample=l.small_sample,
                      possessions=round(l.possessions, 1),
                      **{k: None if v is None else round(v, 1) for k, v in l.ratings.items()})
            for l in r.lineups]
    return LineupsResponse(team=r.team, size=r.size, sort=r.sort, order=r.order, filters=r.filters, games=r.games,
                           lineup_count=r.lineup_count, lineups=rows, notes=r.notes, answer=r.describe())


def with_best_first(kind, spec, question=None):
    """Teams ranked by defensive rating with no order given: the best defence (the lowest) first, unless the
    question asks for the worst."""
    if (kind == "team_rankings" and "order" not in spec.model_fields_set and (spec.stats or [None])[0] == "def_rating"
            and spec.side != "opponent" and not re.search(r"worst|highest|bottom|weakest", question or "", re.IGNORECASE)):
        return spec.model_copy(update={"order": "lowest"})
    return spec


def answer_ranking(request):
    """Run a RankingRequest from /ask. Returns (message, response model)."""
    if request.kind == "lineups":
        result = lineups_spec(request.spec)
        return result.answer, result
    if request.kind == "team_rankings":
        result = rankings_spec(request.spec)
        return team_rankings_text(result, request.focus_team), result
    if request.kind == "matchup":
        result = matchup_spec(request.spec)
        return result.answer, result
    if request.kind == "player_rankings":
        result = player_rankings_spec(request.spec)
        return player_rankings_text(result), result
    result = player_profile_spec(request.spec)
    return result.answer, result


# --- This season with few or no games: fall back on last season ---------------
# A question with no season or time span means this season (the parser and the
# agent fill in the current season). Early in a season, or for a matchup that
# hasn't been played yet, that can mean no games or only a handful. Then:
#   0 games          -> answer with last season instead, and say so;
#   1 to FEW_GAMES-1 -> answer this season, flagged as a small sample, and add
#                       last season next to it.
# Not when the user named the season ("this season", "2026-27"): then they get
# exactly what they asked for.

FEW_GAMES = 5

# Words that show the user chose the season or time span themselves. Typos of
# "season" ("his season") still contain it.
_SEASON_WORDS = re.compile(
    r"\bseasons?\b|\bszn\b|\byears?\b|\b(?:19|20)\d\d\b|\b\d\d\s*[/-]\s*\d\d\b|\bso far\b|\bcurrent(?:ly)?\b",
    re.IGNORECASE)


LEAGUE_WORDS = re.compile(r"league|euro\s*cup|\bnba\b|\bgbl\b|\bel\b|\bec\b|greek|greece|domestic|ελλ|ευρω|λ[ιί]γκ", re.IGNORECASE)


def names_league(question: str) -> bool:
    """True when the question says which league's games it means (or "all leagues")."""
    return bool(LEAGUE_WORDS.search(question))


def names_season(question: str) -> bool:
    """True when the question itself names a season or year ("this season", "2025-26", "so far")."""
    return bool(_SEASON_WORDS.search(question or ""))


def previous_season(season, competition="euroleague"):
    """Last season's name when `season` is the competition's current (latest loaded) one, else None."""
    from llm.question_parser import loaded_seasons

    seasons = loaded_seasons(LEAGUE_PAGES.get(competition, "E"))
    if len(seasons) < 2 or season != seasons[-1]:
        return None
    return seasons[-2]


@dataclass
class SeasonAnswer:
    text: str
    result: Any  # the response model `text` describes (last season's, when it replaced this one)
    previous_result: Any = None  # last season's, when it was added next to this season's
    fallback: Optional[str] = None  # None, "previous_season" (instead) or "with_previous_season" (as well)
    season: Optional[str] = None
    previous: Optional[str] = None


def _plural(n, word="game"):
    return f"{n} {word}{'s' if n != 1 else ''}"


def _instead(season, previous, earlier_text, earlier):
    return SeasonAnswer(f"No matching games in {season} yet, so this is last season ({previous}):\n{earlier_text}",
                        earlier, fallback="previous_season", season=season, previous=previous)


def with_season_fallback(run: Callable, count: Callable, season, competition, season_named) -> SeasonAnswer:
    """run(None for the season as asked, or a season name) -> (text, result); count(result) -> games."""
    previous = None if season_named else previous_season(season, competition)
    if previous is None:
        text, result = run(None)
        return SeasonAnswer(text, result)
    try:
        text, result = run(None)
    except QueryError as exc:  # e.g. a matchup or profile with no games this season yet
        try:
            earlier_text, earlier = run(previous)
        except QueryError:
            raise exc
        if not count(earlier):
            raise exc
        return _instead(season, previous, earlier_text, earlier)
    games = count(result)
    if games >= FEW_GAMES:
        return SeasonAnswer(text, result)
    try:
        earlier_text, earlier = run(previous)
    except QueryError:
        return SeasonAnswer(text, result)
    if not count(earlier):
        return SeasonAnswer(text, result)
    if games == 0:
        return _instead(season, previous, earlier_text, earlier)
    text = (f"SMALL SAMPLE: only {_plural(games)} in {season} so far, so last season is shown too.\n"
            f"This season ({season}):\n{text}\n\nLast season ({previous}), for context:\n{earlier_text}")
    return SeasonAnswer(text, result, earlier, "with_previous_season", season, previous)


def _sides_set_season(spec: QuerySpec):
    return any(side.season or side.seasons or side.last_n for side in spec.compare or [])


def _league_games(kind, entity_id, seasons=None):
    """{competition code: games} for a player's or team's games, in `seasons` if given."""
    where = ("g.id IN (SELECT game_id FROM game_appearances WHERE player_id = ?)" if kind == "player"
             else "? IN (g.home_team_id, g.away_team_id)")
    params = [entity_id]
    if seasons:
        where += f" AND s.name IN ({','.join('?' * len(seasons))})"
        params += list(seasons)
    conn = get_connection()
    try:
        # `where` is one of the two fixed strings above plus placeholders; values are parameters.
        return dict(conn.execute(
            f"""SELECT c.source_competition_id, COUNT(*) FROM games g
                JOIN seasons s ON s.id = g.season_id JOIN competitions c ON c.id = s.competition_id
                WHERE {where} GROUP BY c.source_competition_id""", params).fetchall())
    finally:
        conn.close()


def _seasons_played(kind, resolution, competition=None):
    """The seasons with games of anyone a name resolved to (several players when it is ambiguous)."""
    if not resolution.candidates:
        return set()
    marks = ",".join("?" * len(resolution.candidates))
    ids = [entity_id for entity_id, _ in resolution.candidates]
    sql = (f"SELECT DISTINCT game_id FROM game_appearances WHERE player_id IN ({marks})" if kind == "player" else
           f"SELECT id FROM games WHERE home_team_id IN ({marks}) OR away_team_id IN ({marks})")
    conn = get_connection(competition)
    try:
        return {name for (name,) in conn.execute(
            f"SELECT DISTINCT s.name FROM games g JOIN seasons s ON s.id = g.season_id WHERE g.id IN ({sql})",
            ids if kind == "player" else ids * 2)}
    finally:
        conn.close()


def _is_star(resolution) -> bool:
    conn = get_connection(NBA)
    try:
        return bool(nba_star(conn.cursor(), resolution.candidates))
    finally:
        conn.close()


def is_nba_name(kind, name, seasons=None) -> bool:
    """Whether a question that names no league is about an NBA player or team.

    The European leagues first: a name with games there in the asked seasons is theirs. A name only the
    NBA knows is the NBA's, and so is one in both files whose European games are of other seasons (Doncic
    left the Euroleague in 2018). With no season asked, the file with the newer games wins.
    """
    if not name or not has_nba():
        return False
    resolve = resolve_player if kind == "player" else resolve_team
    there = resolve(name, competition=NBA)
    if there.status == "not_found":
        return False
    here = resolve(name)
    if there.method == "first_name" and there.status == "match" and _is_star(there):
        # "Giannis", "Luka": the NBA's, unless it is the surname of someone who plays in Europe in those seasons
        return here.method != "exact" or not _seasons_played(kind, here) & set(
            seasons or [max(_seasons_played(kind, there, NBA))])
    if here.method != "exact" or there.method != "exact":  # a real name beats a close spelling or a first name
        return there.method == "exact" or here.status == "not_found"
    ours, theirs = _seasons_played(kind, here), _seasons_played(kind, there, NBA)
    if seasons:
        return not ours & set(seasons) and bool(theirs & set(seasons))
    return max(theirs, default="") > max(ours, default="")


def _asked_seasons(spec):
    return getattr(spec, "seasons", None) or ([spec.season] if spec.season else None)


def ranking_in_own_league(kind, spec, focus_team=None):
    """A ranking question that names no league but an NBA player or team is about the NBA."""
    if "competition" in spec.model_fields_set:
        return spec
    seasons = _asked_seasons(spec)
    if kind == "matchup":
        nba = all(is_nba_name("team", name, seasons) for name in (spec.team_a, spec.team_b))
    elif kind == "player_profile":
        nba = is_nba_name("player", spec.player, seasons)
    else:
        nba = is_nba_name("team", focus_team or getattr(spec, "team", None), seasons)
    if not nba:
        return matchup_in_own_league(spec) if kind == "matchup" else spec
    return spec.model_copy(update={"competition": NBA})


def matchup_in_own_league(spec: MatchupSpec) -> MatchupSpec:
    """A matchup that names no league is about the league both teams play in.

    The Euroleague if both play there, else the one league they share (two Greek
    clubs -> greek_league). Counted in the asked season, else in all seasons.
    Unknown names or no shared league: unchanged (matchup explains).
    """
    if "competition" in spec.model_fields_set:
        return spec
    found = [resolve_team(name) for name in (spec.team_a, spec.team_b)]
    if any(f.status != "match" for f in found):
        return spec
    seasons = [spec.season] if spec.season else None
    shared = None
    for in_seasons in (seasons, None):
        games = [_league_games("team", f.id, in_seasons) for f in found]
        shared = [league for league, code in COMPETITIONS.items() if all(g.get(code) for g in games)]
        if shared:
            break
    if not shared or "euroleague" in shared:
        return spec
    return spec.model_copy(update={"competition": shared[0]})


def _needs_one_league(spec: QuerySpec) -> bool:
    """Questions that only work inside one league: play-by-play ones and 'teams like X'."""
    for part in [spec, *(spec.compare or [])]:
        if part.on_floor_with or part.on_floor_without or part.clutch or part.similar_to:
            return True
    stats = set(spec.stats)
    return bool(stats & set(STINT_ONLY_STATS)) or bool(spec.player and stats & set(QUARTER_STATS))


def with_own_league(spec: QuerySpec) -> QuerySpec:
    """A question that names no league is about the league(s) the player (or team) plays in.

    One league: that one. Several (Nunn: Euroleague and Greek league): all of them
    together, competition "all", and the answer splits the numbers by league. Counted
    in the asked season(s) if any, else in all seasons. A league that records none of
    the asked stats (player plus_minus in the Greek league) doesn't count. Questions
    that need one league (clutch, on-floor, quarters, 'teams like X') keep the
    Euroleague when they have games there, else the league with the most games.
    """
    if "competition" in spec.model_fields_set or not (spec.player or spec.team):
        return spec
    kind, name = ("player", spec.player) if spec.player else ("team", spec.team)
    if is_nba_name(kind, name, _asked_seasons(spec)) or (
            spec.opponent and is_nba_name("team", spec.opponent, _asked_seasons(spec))):  # "Edwards against the Lakers"
        return spec.model_copy(update={"competition": NBA})
    found = (resolve_player if kind == "player" else resolve_team)(name)
    if found.status != "match":
        return spec  # query_stats explains unknown or ambiguous names
    seasons = _asked_seasons(spec)
    games = _league_games(kind, found.id, seasons) or _league_games(kind, found.id)
    conn = get_connection()
    try:
        computed = {"plus_minus"} if kind == "team" else set()  # a team's margin, from the score
        leagues = [league for league, code in COMPETITIONS.items() if games.get(code)
                   and any(stat_available(s, stored_stats(conn, league) | computed) for s in spec.stats)]
    finally:
        conn.close()
    if not leagues:
        return spec
    if len(leagues) == 1:
        league = leagues[0]
    elif _needs_one_league(spec):
        league = "euroleague" if "euroleague" in leagues else max(leagues, key=lambda l: games[COMPETITIONS[l]])
    else:
        league = ALL_LEAGUES
    return spec if league == "euroleague" else spec.model_copy(update={"competition": league})


def answer_spec_for_question(spec: QuerySpec, season_named: bool) -> SeasonAnswer:
    """answer_spec with the this-season fallback (see FEW_GAMES), in the player's or team's own league."""
    spec = with_own_league(spec)
    def run(season):
        response = answer_spec(spec if season is None else spec.model_copy(update={"season": season}))
        return response.answer, response

    return with_season_fallback(run, lambda r: len(r.games), spec.season, spec.competition,
                                season_named or bool(spec.last_n) or _sides_set_season(spec))


def _ranking_games(kind, result, focus_team=None):
    """How many games a ranking answer rests on, for the fallback."""
    if kind == "team_rankings":
        if focus_team is not None:
            _, name = _resolve(_team_in(result.filters), focus_team, "team")
            return next((t.games for t in result.teams if t.team == name), 0)
        return max((t.games for t in result.teams), default=0)
    if kind == "matchup":
        return min(result.team_a.games, result.team_b.games)
    if kind == "player_rankings":
        return max((p.games for p in result.players), default=0)
    if kind == "player_profile":
        return result.player.games
    return result.games  # lineups


def answer_ranking_for_question(request, season_named: bool) -> SeasonAnswer:
    """answer_ranking with the this-season fallback, in the teams' or player's own league."""
    focus = getattr(request, "focus_team", None)
    request = type(request)(request.kind, ranking_in_own_league(request.kind, request.spec, focus), focus)

    def run(season):
        if season is None:
            return answer_ranking(request)
        changed = type(request)(request.kind, request.spec.model_copy(update={"season": season}), focus)
        return answer_ranking(changed)

    spec = request.spec
    named = season_named or bool(getattr(spec, "seasons", None)) or bool(getattr(spec, "last_n", None))
    return with_season_fallback(run, lambda r: _ranking_games(request.kind, r, focus),
                                spec.season, spec.competition, named)
