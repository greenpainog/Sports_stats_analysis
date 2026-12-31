"""Read-only tools for the multi-step agent.

Each tool is a plain function that takes one validated Pydantic model and
returns text: the same answer text /ask shows, which is what the LLM reads.
The stat and ranking tools return a ToolOutput: that text plus the same result
as structured data, which the page draws as cards and the LLM never sees.
Nothing here imports LangGraph. The graph (agent/graph.py) wraps TOOLS, so the
tools can be tested without an LLM and the agent framework could be swapped.

The LLM never writes SQL: it can only pick one of these tools and fill in its
argument model, which Pydantic validates before anything runs. Every tool only
reads the database.

season_named: whether the user's question named a season itself. When it
didn't and this season has fewer than 5 matching games, the stat and ranking
tools add (or, with no games, use) last season, labelled, like /ask does
(api/service.with_season_fallback).

A tool never raises for a bad question: unknown names, impossible filters and
invalid arguments come back as text starting with "Error:", so the agent can
correct itself (for example, look the name up with resolve_name and retry).
"""
from dataclasses import dataclass
from typing import Callable, Literal, Optional

from pydantic import BaseModel, Field, ValidationError

from analysis.stat_query import LEAGUE_NAMES, LEAGUE_PAGES, QueryError, league_connection
from api.models import AgentQuerySpec, LineupSpec, MatchupSpec, PlayerProfileSpec, PlayerRankingSpec, QuerySpec, RankingSpec
from api.service import (
    answer_ranking_for_question,
    answer_spec_for_question,
    highs_text,
    lineups_spec,
    is_nba_name,
    matchup_spec,
    player_profile_spec,
    player_rankings_spec,
    player_rankings_text,
    rankings_spec,
    team_rankings_text,
    with_best_first,
)
from database.aliases import normalize_name, resolve_player, resolve_team
from database.db import NBA, get_connection, has_nba, league_file

MAX_GAMES_TEXT = 20  # games listed one by one in the text the LLM reads

Competition = Literal["euroleague", "eurocup", "greek_league", "nba"]


# --- Argument models -----------------------------------------------------------
# Where an API model already exists it is reused as is, so a tool call is
# validated exactly like the matching endpoint.

class TeamRankingsArgs(RankingSpec):
    team: Optional[str] = Field(None, description="The team the question is about: its rank is pointed out.")


class PlayerRankingsArgs(PlayerRankingSpec):
    # A shorter default than the endpoint's 50: every row costs the LLM tokens.
    limit: Optional[int] = Field(10, ge=1, le=50, description="Players listed; ranks are still out of everyone.")


class BestGamesArgs(BaseModel):
    stat: Literal["points", "total_rebounds", "assists", "steals", "blocks", "fg3_made", "ft_made", "turnovers", "pir"]
    competition: Competition = "euroleague"
    season: str = Field(pattern=r"^\d{4}-\d{2}$", description="e.g. '2026-27'.")
    limit: int = Field(5, ge=1, le=10)


class ResolveNameArgs(BaseModel):
    kind: Literal["team", "player"]
    name: str = Field(min_length=1, description="A name as the user wrote it, e.g. 'Juancho' or 'Real'.")


class TeamRosterArgs(BaseModel):
    team: str = Field(min_length=1)
    season: str = Field(pattern=r"^\d{4}-\d{2}$", description="e.g. '2026-27'.")
    competition: Competition = "euroleague"


# --- Tools -------------------------------------------------------------------

@dataclass
class ToolOutput:
    text: str  # what the LLM reads
    data: Optional[dict] = None  # the same result for the page's cards (AgentStep.data)


def _team_ids(value):
    """Every team id in a dumped result: team subjects and ranking rows."""
    ids = set()
    if isinstance(value, dict):
        if value.get("subject_type") == "team" and value.get("subject_id"):
            ids.add(value["subject_id"])
        if value.get("team_id"):
            ids.add(value["team_id"])
        for item in value.values():
            ids |= _team_ids(item)
    elif isinstance(value, list):
        for item in value:
            ids |= _team_ids(item)
    return ids


def _output(kind, answer):
    """A SeasonAnswer as a ToolOutput: its text, and its results as JSON with the teams' logos."""
    from analysis.images import pictures

    dump = lambda r: r.model_dump(mode="json", exclude={"answer"}) if r is not None else None
    data = {"kind": kind, "result": dump(answer.result), "previous_result": dump(answer.previous_result),
            "season_fallback": answer.fallback, "fallback_season": answer.previous}
    ids = _team_ids(data)
    names = {}
    for league in {league_file(i) for i in ids}:
        conn = get_connection(league)
        try:
            marks = ",".join("?" * len(ids))
            names |= dict(conn.execute(f"SELECT id, name FROM teams WHERE id IN ({marks})", sorted(ids)).fetchall())
        finally:
            conn.close()
    logos = pictures(team_ids=ids)
    data["teams"] = {str(i): {"id": i, "name": names.get(i), "image": logos.team(i)} for i in sorted(ids)}
    return ToolOutput(answer.text, data)


def _other_team_in_labels(spec: QuerySpec):
    """(label, team name) when a compare side of a team question is labelled with another team, else None.

    Every side is the same subject, so "Kolossos home" vs "Aris away" would really be Kolossos away
    under Aris's name: the number check can't see a wrong label. A team the side (or the whole
    question) plays against is fine: "vs Aris".
    """
    if not spec.team or not spec.compare:
        return None
    league = NBA if has_nba() and (spec.competition == NBA or "competition" not in spec.model_fields_set
                                   and is_nba_name("team", spec.team, [spec.season] if spec.season else None)) else None
    found = resolve_team(spec.team, competition=league)
    subject = found.candidates[0][0] if found.status == "match" else None
    conn = get_connection(league)
    try:
        aliases = conn.execute("SELECT a.normalized, t.id, t.name FROM team_aliases a JOIN teams t ON t.id = a.team_id "
                               "WHERE length(a.normalized) >= 4").fetchall()
    finally:
        conn.close()
    for side in spec.compare:
        label = f" {normalize_name(side.label)} "
        against = {normalize_name(o) for o in (side.opponent, spec.opponent) if o}
        for alias, team_id, name in aliases:
            if team_id != subject and f" {alias} " in label and alias not in against                     and not any(alias in o or o in alias for o in against):
                return side.label, name
    return None


def _games_text(result) -> str:
    """Every game of a result on its own line, newest first, at most MAX_GAMES_TEXT."""
    games = sorted(result.games, key=lambda g: g.start_time, reverse=True)
    lines = ["Game by game, newest first:"]
    for g in games[:MAX_GAMES_TEXT]:
        where = {"home": "vs", "away": "at"}.get(g.venue, "vs (neutral)")
        outcome = "W" if g.team_score > g.opponent_score else "L"
        stats = ", ".join(f"{stat} {'n/a' if v is None else v if isinstance(v, str) else f'{v:g}'}"
                          for stat, v in g.values.items())
        lines.append(f"  {g.start_time[:10]} {where} {g.opponent}, {outcome} {g.team_score}-{g.opponent_score}: {stats}")
    if len(games) > MAX_GAMES_TEXT:
        lines.append(f"  ... and {len(games) - MAX_GAMES_TEXT} earlier games (the page lists them all).")
    return "\n".join(lines)


def query_stats(spec: AgentQuerySpec, season_named=True) -> ToolOutput:
    """One player's or team's stats with any filters (opponent, venue, last N, with/without a player, ...)."""
    wrong = _other_team_in_labels(spec)
    if wrong:
        raise QueryError(f"every compare side is {spec.team}, but the side '{wrong[0]}' is labelled with another "
                         f"team ({wrong[1]}). For two teams, call query_stats once per team with that team's "
                         "filters (the same stats in both calls).")
    answer = answer_spec_for_question(spec, season_named)
    out = _output("query", answer)
    if not answer.result.comparison and len(answer.result.games) > 1:
        out.text += f"\n  {highs_text(answer.result)}"
    if spec.team and "turnovers" in spec.stats:  # the LLM has given these as forced turnovers
        out.text += (f"\n  note: turnovers are {spec.team}'s OWN, not the ones it forced (for those: team_rankings "
                     "with forced_turnovers).")
    if not spec.show_games:
        return out
    out.data["show_games"] = True  # the page draws the games table
    parts = ([(f"{s.label}. ", s.result) for s in answer.result.comparison] if answer.result.comparison
             else [("", answer.result)])
    return ToolOutput("\n".join([out.text, *(label + _games_text(r) for label, r in parts if r.games)]), out.data)


def _ranked(kind, spec, season_named, focus_team=None):
    from llm.question_parser import RankingRequest

    return _output(kind, answer_ranking_for_question(RankingRequest(kind, spec, focus_team), season_named))


def team_rankings(args: TeamRankingsArgs, season_named=True) -> ToolOutput:
    spec = RankingSpec(**args.model_dump(exclude={"team"}, exclude_unset=True))
    return _ranked("team_rankings", with_best_first("team_rankings", spec), season_named, args.team)


def matchup(spec: MatchupSpec, season_named=True) -> ToolOutput:
    return _ranked("matchup", spec, season_named)


def player_rankings(args: PlayerRankingsArgs, season_named=True) -> ToolOutput:
    return _ranked("player_rankings", args, season_named)


def best_games(args: BestGamesArgs, season_named=True) -> str:
    """The league's best single games of a season in one stat, playoffs included."""
    from analysis.performances import best_games as find

    stat = "efficiency" if args.competition == NBA and args.stat == "pir" else args.stat
    season, lines = find(args.competition, stat, args.season, args.limit)
    if not lines:
        return f"No {LEAGUE_NAMES[args.competition]} games in {args.season}."
    return "\n".join([f"Best single games by {stat}, {LEAGUE_NAMES[args.competition]} {season} (every phase):"] + [
        f"  {i}. {l.player} ({l.team}) {l.stats[stat]:g} on {l.start_time[:10]} {'vs' if l.home else 'at'} {l.opponent}, "
        f"{l.stats['minutes'] or 0:.0f} min" for i, l in enumerate(lines, 1)])


def player_profile(spec: PlayerProfileSpec, season_named=True) -> ToolOutput:
    return _ranked("player_profile", spec, season_named)


def lineup_rankings(spec: LineupSpec, season_named=True) -> ToolOutput:
    return _ranked("lineups", spec, season_named)


def resolve_name(args: ResolveNameArgs, season_named=True) -> str:
    resolve = resolve_team if args.kind == "team" else resolve_player
    result = resolve(args.name)
    if has_nba():  # look in both files, and say which one a name is from
        there = resolve(args.name, competition=NBA)
        if there.status != "not_found" and (there.method == "exact" or result.status == "not_found"):
            nba = ", ".join(name for _, name in there.candidates)
            if result.method != "exact":
                return (f"'{args.name}' is {nba} (NBA: competition 'nba')." if there.status == "match" else
                        f"'{args.name}' is ambiguous in the NBA: {nba}. Ask the user which one they mean.")
            ours = ", ".join(name for _, name in result.candidates)
            return f"'{args.name}' is {ours} in the European leagues, and {nba} in the NBA (competition 'nba')."
    if result.status == "not_found":
        return f"No {args.kind} matches '{args.name}'."
    names = ", ".join(name for _, name in result.candidates)
    if result.status == "match":
        return f"'{args.name}' is {names}."
    return f"'{args.name}' is ambiguous: {names}. Ask the user which one they mean."


ROSTER_SQL = """
SELECT p.name, COUNT(*) AS games,
       SUM(ga.started) AS starts,
       AVG((SELECT gs.stat_value FROM game_stats gs WHERE gs.game_id = ga.game_id AND gs.player_id = ga.player_id
            AND gs.entity_type = 'player' AND gs.period = 'match' AND gs.stat_name = 'minutes')) AS minutes
FROM game_appearances ga
JOIN games g ON g.id = ga.game_id
JOIN seasons s ON s.id = g.season_id
JOIN competitions c ON c.id = s.competition_id
JOIN players p ON p.id = ga.player_id
WHERE ga.team_id = ? AND s.name = ? AND c.source_competition_id = ?
GROUP BY p.id
ORDER BY minutes DESC, games DESC
"""


def team_roster(args: TeamRosterArgs, season_named=True) -> str:
    """Who played for a team in a season: games, starts and minutes per game, most minutes first."""
    if "competition" not in args.model_fields_set and is_nba_name("team", args.team, [args.season]):
        args = args.model_copy(update={"competition": NBA})
    conn = league_connection(args.competition)
    try:
        found = resolve_team(args.team, conn)
    finally:
        conn.close()
    if found.status != "match":
        names = ", ".join(name for _, name in found.candidates) or "none"
        raise QueryError(f"Team '{args.team}' is {found.status.replace('_', ' ')} (candidates: {names}).")
    team_id, team_name = found.candidates[0]
    conn = get_connection(args.competition)
    try:
        team_games = conn.execute(
            """SELECT COUNT(*) FROM games g JOIN seasons s ON s.id = g.season_id
               JOIN competitions c ON c.id = s.competition_id
               WHERE ? IN (g.home_team_id, g.away_team_id) AND s.name = ? AND c.source_competition_id = ?
                 AND g.home_score IS NOT NULL""",
            (team_id, args.season, LEAGUE_PAGES[args.competition]),
        ).fetchone()[0]
        rows = conn.execute(ROSTER_SQL, (team_id, args.season, LEAGUE_PAGES[args.competition])).fetchall()
        coaches = conn.execute(
            """SELECT st.name, COUNT(*) FROM game_staff st JOIN games g ON g.id = st.game_id
               JOIN seasons s ON s.id = g.season_id JOIN competitions c ON c.id = s.competition_id
               WHERE st.role = 'coach' AND st.team_id = ? AND s.name = ? AND c.source_competition_id = ?
               GROUP BY st.normalized ORDER BY MIN(g.start_time)""",
            (team_id, args.season, LEAGUE_PAGES[args.competition]),
        ).fetchall()
    finally:
        conn.close()
    if not rows:
        return f"{team_name} has no players in {LEAGUE_NAMES[args.competition]} {args.season}."
    lines = [f"{team_name}, {LEAGUE_NAMES[args.competition]} {args.season}: {team_games} games played."]
    if coaches:
        lines.append("Head coach: " + ", ".join(f"{name} ({games} games)" for name, games in coaches))
    lines.append("Players (games, starts, minutes per game):")
    for name, games, starts, minutes in rows:
        shown = "-" if minutes is None else f"{minutes:.1f}"
        lines.append(f"  {name}: {games} games, {starts or 0} starts, {shown} min")
    return "\n".join(lines)


# --- Registry ----------------------------------------------------------------

@dataclass(frozen=True)
class Tool:
    name: str
    args: type  # the Pydantic model the LLM fills in
    run: Callable[..., "str | ToolOutput"]  # (args, season_named) -> text, or text and data
    description: str  # what the LLM reads to choose a tool


TOOLS = {tool.name: tool for tool in (
    Tool("query_stats", AgentQuerySpec, query_stats,
         "One player's or one team's stats over matching games, with filters: opponent, venue, last_n, "
         "opponent_over_500, with/without/against a player (whole games), on_floor_with/on_floor_without "
         "(teammates on the court / on the bench at the same time: minutes, plus_minus, points_for, "
         "points_against, possessions, off/def/net_rating per 100 possessions and the subject's box-score stats in that time), clutch (last 5 minutes of the 4th quarter/OT, "
         "score within 5), player_threshold, similar_to (against a team and the teams most like it on "
         "stats you name: code picks them, and the result names them and gives the all-games number "
         "too), opponent_is (against opponents whose own number is above or below a value: pace < 74), rest, season(s), phase, "
         "competition, coach (the subject's own team's coach), referee, and compare: 2-4 sides, each with a label and at least one filter that differs "
         "(e.g. [{label: 'season', season: '2026-27'}, {label: 'last 6', last_n: 6}]). Top-level "
         "filters apply to EVERY side, so never put the filter that differs (like last_n) at the top level. "
         "opponent_stats adds what a team's opponents did in the same games; show_games lists the games one by one. "
         "The main tool."),
    Tool("team_rankings", TeamRankingsArgs, team_rankings,
         "Rank every team on stats (also advanced ones like off_rating, pace, forced_turnovers, and "
         "quarter/half points like points_q4, points_first_half). "
         "side='opponent' for what teams allowed. Set team to point out one team's rank."),
    Tool("matchup", MatchupSpec, matchup,
         "Two teams side by side with their value and league rank for each stat. Its filters (venue, last_n, "
         "...) apply to BOTH teams, except venue_b: A at home vs B away is venue 'home', venue_b 'away'. When "
         "the teams need other different filters (A's last 5 vs B's season), use query_stats once per team "
         "instead, with the same stats in both calls."),
    Tool("player_rankings", PlayerRankingsArgs, player_rankings,
         "List the league's (or one team's) players by a stat: leaders, top N."),
    Tool("best_games", BestGamesArgs, best_games,
         "The league's best SINGLE games of a season in one stat ('who scored the most points in a game'). For one "
         "player's or team's best game use query_stats: its text gives the highest single game."),
    Tool("player_profile", PlayerProfileSpec, player_profile,
         "One player's value and league rank in every player stat."),
    Tool("lineup_rankings", LineupSpec, lineup_rankings,
         "A team's duos (size 2), trios (3) or 5-man lineups ranked by how they did on the floor together: "
         "net rating per 100 possessions by default ('best duo', 'net rating'), or sort by off_rating, def_rating "
         "(order lowest = best defense), net_per_40, plus_minus or minutes ('most used'). with_players keeps only groups with those players "
         "('best duo with X'). No minutes cutoff: groups with enough minutes together (40 for duos, "
         "10 for 5-man lineups) are ranked first, shorter ones after them; groups under 40 minutes are marked SMALL SAMPLE."),
    Tool("resolve_name", ResolveNameArgs, resolve_name,
         "Check what a team or player name refers to, or list candidates when it is ambiguous."),
    Tool("team_roster", TeamRosterArgs, team_roster,
         "Who played for and coached a team in a season, with games, starts and minutes per game."),
)}


def run_tool_output(name: str, raw_args: dict, season_named: bool = True) -> ToolOutput:
    """Validate raw_args (from the LLM) against the tool's model and run it.

    Always returns a ToolOutput: the answer (with its data, for the stat and ranking tools), or
    "Error: ..." for an unknown tool, invalid arguments or a question the data can't answer.
    """
    tool = TOOLS.get(name)
    if tool is None:
        return ToolOutput(f"Error: there is no tool named '{name}'. Tools: {', '.join(TOOLS)}.")
    try:
        args = tool.args.model_validate(raw_args)
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'arguments'}: {e['msg']}" for e in exc.errors())
        return ToolOutput(f"Error: invalid arguments for {name}: {problems}")
    try:
        out = tool.run(args, season_named)
    except QueryError as exc:
        hint = f" Candidates: {', '.join(name for _, name in exc.candidates)}." if exc.candidates else ""
        return ToolOutput(f"Error: {exc}{hint}")
    return out if isinstance(out, ToolOutput) else ToolOutput(out)


def run_tool(name: str, raw_args: dict, season_named: bool = True) -> str:
    """run_tool_output's text only: what the LLM reads."""
    return run_tool_output(name, raw_args, season_named).text
