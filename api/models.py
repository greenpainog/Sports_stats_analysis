"""Pydantic models for the API.

QuerySpec is the one structured description of a stat question. The API takes
it as input, and in phase 5 the LLM's only job is to produce a valid QuerySpec.
Field descriptions end up in the JSON schema, which the LLM will see.
"""
import json
from typing import Annotated, Literal, Optional, get_args

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator


from analysis.player_rankings import RANKABLE_PLAYER_STATS
from analysis.rankings import RANKABLE_TEAM_STATS
from analysis.stat_query import (
    BOX_LINE, BOX_SCORE, COUNTING_STATS, MAX_ON_FLOOR_PLAYERS, PBP_BOX_STATS, PERCENTAGE_STATS, QUARTER_STATS, RESULT_STATS,
    NOT_IN_CLUTCH, STINT_ONLY_STATS, is_box_line,
)

# Literal[...] from the tuples gives the JSON schema an exact list of allowed
# values, so an unknown stat name is rejected before any SQL runs.
StatName = Literal[COUNTING_STATS + QUARTER_STATS + tuple(PERCENTAGE_STATS) + RESULT_STATS + STINT_ONLY_STATS]
CountingStatName = Literal[COUNTING_STATS]
Venue = Literal["home", "away", "neutral"]
Competition = Literal["euroleague", "eurocup", "greek_league"]
# The leagues with a page (games, standings, best games); questions and projections know only the ones above.
LeaguePage = Literal["euroleague", "eurocup", "greek_league", "nba"]
# A stat question may also cover every league at once ("all"): what a question
# that names no league gets for a player or club in more than one league.
QueryCompetition = Literal["euroleague", "eurocup", "greek_league", "nba", "all"]
COMPETITION_DESCRIPTION = (
    "Which league's games: 'euroleague' (default), 'eurocup', 'greek_league' (Stoiximan GBL) or 'nba'. "
    "A player or club in several leagues is one subject; this picks the games."
)
SeasonName = Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}$")]
Phase = Literal["regular_season", "second_round", "play_in", "playoffs", "final_four"]
PagePhase = Literal["regular_season", "second_round", "play_in", "playoffs", "final_four", "cup_final"]  # with the NBA's


class PlayerThreshold(BaseModel):
    """Only games in which this player played and his stat in that game was in range."""

    model_config = ConfigDict(extra="forbid")

    player: str = Field(description="The player whose game stat decides which games count, e.g. 'Lessort'.")
    stat: CountingStatName = Field(description="A per-game stat of that player, e.g. 'minutes' or 'points'.")
    min: Optional[float] = Field(None, ge=0, description="At least this much in the game (inclusive).")
    max: Optional[float] = Field(None, ge=0, description="At most this much in the game (inclusive).")

    @model_validator(mode="after")
    def check_range(self):
        if self.min is None and self.max is None:
            raise ValueError("player_threshold needs a min, a max or both.")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("player_threshold min cannot be more than max.")
        return self


TeamStatName = Literal[RANKABLE_TEAM_STATS]


class SimilarStat(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stat: TeamStatName = Field(description="A team stat from the team rankings, e.g. 'pace' or 'fg3_attempted'.")
    side: Literal["team", "opponent"] = Field(
        "team", description="'team' for the team's own number, 'opponent' for what it allowed "
                            "(e.g. fg3_attempted with 'opponent' = threes it lets opponents take).")

    @field_validator("side", mode="before")
    @classmethod
    def default_side(cls, value):
        return "team" if value is None else value  # the /ask LLM sends null for "not said"


class SimilarTo(BaseModel):
    """Teams like one team on a few stats; code picks them, nearest first (analysis/similar.py)."""

    model_config = ConfigDict(extra="forbid")

    team: str = Field(description="The team the opponents should be like, e.g. 'Virtus'. Its own games count too.")
    stats: list[SimilarStat] = Field(min_length=1, max_length=4,
                                     description="What 'like' means: the stats to compare teams on.")
    count: int = Field(5, ge=2, le=10, description="How many similar teams besides that one (default 5).")

    @field_validator("count", mode="before")
    @classmethod
    def default_count(cls, value):
        return 5 if value is None else value

    @model_validator(mode="after")
    def check_stats(self):
        keys = [(s.stat, s.side) for s in self.stats]
        if len(set(keys)) != len(keys):
            raise ValueError("Each stat and side may be listed only once.")
        if ("win_pct", "opponent") in keys:
            raise ValueError("win_pct is the team's own record; use side 'team'.")
        return self


class OpponentIs(SimilarStat):
    """A condition on the opponent's own season number, e.g. pace < 74 (analysis/opponent_is.py)."""

    op: Literal["<", "<=", ">", ">="] = Field(description=(
        "'lower than'/'under' is <, 'at most' <=, 'more than'/'over' >, 'at least'/'74+' >=."))
    value: float = Field(description="Percentages as 0-100; the other stats per game (pace per 40 minutes).")

    @model_validator(mode="after")
    def check_side(self):
        if self.stat == "win_pct" and self.side == "opponent":
            raise ValueError("win_pct is the team's own record; use side 'team'.")
        return self


class Filters(BaseModel):
    """Which games count. Shared by QuerySpec and each side of a comparison."""

    model_config = ConfigDict(extra="forbid")  # unknown fields are an error, not ignored

    opponent: Optional[str] = Field(None, description="Only games against this team.")
    venue: Optional[Venue] = Field(None, description="From the subject's point of view.")
    last_n: Optional[int] = Field(None, ge=1, le=100, description="Most recent N games after other filters.")
    opponent_over_500: bool = Field(
        False, description="Only games where the opponent had a winning record in that season before the game."
    )
    similar_to: Optional[SimilarTo] = Field(
        None,
        description="Only games against a team and the teams most like it on some stats, e.g. 'against teams "
                    "like Virtus (similar pace and threes allowed)': {team: 'Virtus', stats: [{stat: 'pace'}, "
                    "{stat: 'fg3_attempted', side: 'opponent'}]}. Code picks the teams; the result names them.",
    )
    opponent_is: Optional[list[OpponentIs]] = Field(
        None, min_length=1, max_length=4,
        description="Only games against opponents whose own season number meets every condition, e.g. 'against teams "
                    "with pace lower than 74': [{stat: 'pace', op: '<', value: 74}]; 'that allow over 85 points': "
                    "[{stat: 'points', side: 'opponent', op: '>', value: 85}]. The result names those opponents.",
    )
    without_player: Optional[str] = Field(
        None,
        description="Only games this player missed, in seasons when he played for either team. Whole games, "
                    "not the minutes he sat on the bench (that is on_floor_without).",
    )
    with_player: Optional[str] = Field(
        None, description="Only games in which this player appeared (for either team). Whole games, not the "
                          "minutes both were on the floor (that is on_floor_with)."
    )
    on_floor_with: Optional[list[str]] = Field(
        None, min_length=1, max_length=MAX_ON_FLOOR_PLAYERS,
        description="Teammates who must be ON THE FLOOR at the same time as the subject, e.g. ['Tavares'] for "
                    "'Campazzo's plus-minus when he's on the court with Tavares'. Only the time the lineup "
                    "condition held counts: minutes and plus_minus of that time, points_for/points_against "
                    "(the team's points in it), box-score stats such as points, assists, total_rebounds or "
                    "fg_pct (the subject's own in that time), and win_pct. Euroleague and EuroCup only.",
    )
    on_floor_without: Optional[list[str]] = Field(
        None, min_length=1, max_length=MAX_ON_FLOOR_PLAYERS,
        description="Teammates who must be OFF THE FLOOR (on the bench or not playing) while the subject is "
                    "on it, e.g. 'with Tavares on the bench'. Same stats as on_floor_with.",
    )
    against_player: Optional[str] = Field(
        None, description="Only games in which this player played for the opponent, e.g. 'against Theis'."
    )
    competition: QueryCompetition = Field(
        "euroleague", description=COMPETITION_DESCRIPTION + " 'all': every European league together.")
    season: Optional[SeasonName] = Field(None, description="Season such as '2024-25'.")
    seasons: Optional[list[SeasonName]] = Field(
        None, min_length=2, max_length=10,
        description="Several seasons at once, e.g. ['2024-25', '2025-26', '2026-27'] for 'last 3 seasons'. Not with season.",
    )
    phase: Optional[Phase] = None
    max_rest_hours: Optional[float] = Field(
        None, gt=0, le=24 * 365,
        description=(
            "Only games played at most this many hours after the team's previous game, "
            "e.g. 48 for back-to-back weeks. Counts games in every loaded league (Euroleague and Greek league)."
        ),
    )
    min_rest_hours: Optional[float] = Field(
        None, gt=0, le=24 * 365,
        description="Only games played at least this many hours after the team's previous game.",
    )
    player_threshold: Optional[PlayerThreshold] = Field(
        None,
        description=(
            "Only games where a player's own stat was in a range, e.g. 'when Lessort plays 30+ minutes' "
            "or 'when Nunn scores 20+'. Games that player missed never count."
        ),
    )
    coach: Optional[str] = Field(
        None, description="Only games where the subject's own team was coached by this person, e.g. "
                          "'under Ataman'. Euroleague and EuroCup only.")
    referee: Optional[str] = Field(
        None, description="Only games this person refereed, e.g. 'when Peruga referees'. Euroleague and "
                          "EuroCup only.")
    clutch: bool = Field(
        False, description="Only clutch time: the last 5 minutes of the 4th quarter or overtime with the score "
                           "within 5 points. Stats are counted in that time (points, fg_pct, assists, "
                           "turnovers, ...; plus_minus, points_for, points_against); minutes aren't available. "
                           "Only games with clutch time count. Euroleague and EuroCup only.")


    @field_validator("seasons")
    @classmethod
    def sort_seasons(cls, value):
        if value is not None and len(set(value)) != len(value):
            raise ValueError("Each season may be listed only once.")
        return sorted(value) if value is not None else None


FILTER_FIELDS = tuple(Filters.model_fields)


class CompareSide(Filters):
    """One side of a comparison: only the filters that differ between the sides."""

    label: Optional[str] = Field(None, max_length=60, description="Short name for this side, e.g. 'without Nunn'.")


AskedStat = Literal[(*get_args(StatName), BOX_SCORE)]


class QuerySpec(Filters):
    """A stat question about exactly one player or one team.

    With `compare`, the same question is answered for each side: the side's
    filters are added to the shared ones, e.g. 'with Nunn' vs 'without Nunn'.
    """

    stats: list[AskedStat] = Field(
        min_length=1, max_length=len(BOX_LINE) + 8,
        description=(
            "Stats to report. 'box_score' is the whole box score line (minutes, points, shooting, rebounds, "
            "assists, steals, turnovers, blocks, fouls, plus-minus, PIR): use it alone when the question names no "
            "stat ('his stats', 'full stats', 'how did he play'). Percentages (fg3_pct, ...) are computed from makes and attempts; "
            "win_pct is the win-loss record of the subject's team in the matching games. "
            "points_for / points_against: the team's points scored / allowed while the subject (and any "
            "on-floor condition) was on the floor; possessions and off_rating / def_rating / net_rating "
            "(points per 100 possessions) in that same time."
        ),
    )
    player: Optional[str] = Field(None, description="Player name, e.g. 'Kendrick Nunn' or 'Nunn'.")
    team: Optional[str] = Field(None, description="Team name, e.g. 'Panathinaikos' or 'Real'.")
    compare: Optional[list[CompareSide]] = Field(
        None, min_length=2, max_length=4,
        description=(
            "Only for questions comparing conditions for the same subject ('with X vs without X', "
            "'home vs away'). Each side lists only the filters that differ; shared filters stay above."
        ),
    )

    @model_validator(mode="after")
    def check_combinations(self):
        if BOX_SCORE in self.stats:
            line = [s for s in BOX_LINE if self.player is not None or s != "minutes"]
            self.stats = [*line, *(s for s in self.stats if s != BOX_SCORE and s not in line)]
        if (self.player is None) == (self.team is None):
            raise ValueError("Give exactly one of 'player' or 'team'.")
        if len(set(self.stats)) != len(self.stats):
            raise ValueError("Each stat may be listed only once.")
        if (self.min_rest_hours is not None and self.max_rest_hours is not None
                and self.min_rest_hours > self.max_rest_hours):
            raise ValueError("min_rest_hours cannot be more than max_rest_hours.")
        if self.season is not None and self.seasons is not None:
            raise ValueError("Give either season or seasons, not both.")
        pbp_mode = bool(self.on_floor_with or self.on_floor_without or self.clutch
                        or set(self.stats) & set(STINT_ONLY_STATS))
        if pbp_mode:
            allowed = {*PBP_BOX_STATS, "plus_minus", "win_pct", "minutes", *STINT_ONLY_STATS}
            if self.clutch:
                allowed -= set(NOT_IN_CLUTCH)
            if is_box_line(self.stats):  # the part of the line that the play-by-play has
                self.stats = [s for s in self.stats if s in allowed or s not in BOX_LINE]
            other = sorted(set(self.stats) - allowed)
            if other:
                raise ValueError(f"With clutch or on-floor filters these stats aren't available: {', '.join(other)} "
                                 "(clutch time has no minutes, possessions or ratings; quarter points, shot-list and paint stats need "
                                 "the box score).")
        if (pbp_mode or (self.player is not None and set(self.stats) & set(QUARTER_STATS))) \
                and self.competition in ("greek_league", "all"):
            raise ValueError("Clutch, on-floor and a player's quarter stats need play-by-play: Euroleague, "
                             "EuroCup and NBA only.")
        if self.compare:
            self.side_specs()  # raises if a side is empty, repeated or invalid once merged
        return self

    def side_specs(self):
        """[(label, QuerySpec), ...]: one plain spec per side, shared filters plus the side's own."""
        base = self.model_dump(exclude={"compare"})
        sides, seen = [], set()
        for side in self.compare or []:
            own = side.model_dump(exclude={"label"}, exclude_defaults=True)
            # A side that says "Euroleague" (the default) still sets something:
            # "in the Euroleague vs in the Greek league" has two real sides.
            if "competition" in side.model_fields_set:
                own["competition"] = side.competition
            if not own:
                raise ValueError("Each compare side needs at least one filter.")
            key = json.dumps(own, sort_keys=True)
            if key in seen:
                raise ValueError("Two compare sides have the same filters.")
            seen.add(key)
            label = side.label or ", ".join(f"{k}={v}" for k, v in own.items())
            try:
                sides.append((label, type(self)(**{**base, **own})))
            except ValueError as exc:
                raise ValueError(f"Compare side '{label}' is invalid: {exc}") from exc
        if len({label for label, _ in sides}) != len(sides):
            raise ValueError("Compare sides need different labels.")
        # Shared filters apply to every side and a side can't remove them, so
        # {last_n: 6} on top plus a "season" side makes both sides the last 6.
        merged = {}
        for label, spec in sides:
            key = json.dumps(spec.model_dump(), sort_keys=True, default=str)
            if key in merged:
                raise ValueError(
                    f"Compare sides '{merged[key]}' and '{label}' ask for the same games once the shared "
                    "filters are added. Top-level filters apply to every side: put the filter that differs "
                    "(e.g. last_n) only in the side that needs it.")
            merged[key] = label
        return sides


class AgentQuerySpec(QuerySpec):
    """A QuerySpec with what only the agent asks for: the opponents' numbers and the games one by one."""

    opponent_stats: Optional[list[StatName]] = Field(
        None, min_length=1, max_length=8,
        description=("For a team: what its OPPONENTS did in the same games, e.g. ['fg3_made'] for the threes it "
                     "allowed. Reported next to the team's own stats, as opp_<stat>. Box-score stats only."))
    show_games: bool = Field(
        False, description="Also list every matching game (date, opponent, score and each stat). Use it when the user "
                           "asks for the games themselves: 'show those games', 'game by game', 'in each game'. "
                           "The page lists the games of one player or team anyway.")

    @model_validator(mode="after")
    def check_opponent_stats(self):
        if self.opponent_stats and self.team is None:
            raise ValueError("opponent_stats need a team.")
        return self


class GameRow(BaseModel):
    game_id: int
    start_time: str
    opponent: str
    venue: Venue
    team_score: Optional[int]
    opponent_score: Optional[int]
    rest_hours: Optional[float] = Field(description="Hours since this team's previous loaded game.")
    opponent_rest_hours: Optional[float]
    values: dict[str, Optional[float | str]]
    competition: Optional[str] = Field(None, description="The game's league, e.g. 'greek_league'.")


class StatSummary(BaseModel):
    stat: str
    games: int
    total: Optional[float] = None
    per_game: Optional[float] = None
    made: Optional[float] = None
    attempted: Optional[float] = None
    pct: Optional[float] = None
    wins: Optional[int] = None
    losses: Optional[int] = None
    value: Optional[float] = Field(
        None, description="Advanced stats (off_rating, pace, ...); for on-floor stats, the value per 40 minutes.")


class QueryResponse(BaseModel):
    subject: str
    subject_type: Literal["player", "team"]
    subject_id: Optional[int] = Field(None, description="The player's or team's id, e.g. for GET /players/{id}.")
    filters: dict
    games: list[GameRow]
    summary: dict[str, StatSummary]
    notes: list[str] = Field([], description="E.g. games left out because their play-by-play is broken.")
    answer: str = Field(description="Readable summary of the result.")
    comparison: Optional[list["ComparisonSide"]] = Field(
        None, description="With QuerySpec.compare: the result for each side. The fields above cover all sides' shared filters."
    )
    by_league: list["LeagueSplit"] = Field(
        [], description="competition 'all' with games in 2+ leagues: the same stats for each league alone.")


class LeagueSplit(BaseModel):
    competition: str
    games: int
    summary: dict[str, StatSummary]


class ComparisonSide(BaseModel):
    label: str
    result: QueryResponse


class Candidate(BaseModel):
    id: int
    name: str


class ResolveResponse(BaseModel):
    query: str
    status: Literal["match", "ambiguous", "not_found"]
    method: Optional[Literal["exact", "fuzzy", "first_name"]] = None
    candidates: list[Candidate]


class ErrorResponse(BaseModel):
    detail: str
    candidates: list[Candidate] = []


class PlanInfo(BaseModel):
    period: Literal["week", "month"] = Field(description="The allowance renews each calendar week (Monday, UTC) or month.")
    tokens: int = Field(description="The LLM tokens allowed per period.")
    used: int
    left: int
    resets_at: str


class AccountInfo(BaseModel):
    email: str
    role: Literal["admin", "user"] = Field(description="admin: the owner, searches without limit.")
    plan: Optional[PlanInfo] = Field(None, description="A user's allowance this period; none for an admin.")


class AdminAccount(AccountInfo):
    created_at: str


class PlanRequest(BaseModel):
    email: str = Field(max_length=254)
    period: Literal["week", "month"]
    tokens: int = Field(ge=0, le=100_000_000)


class PasswordRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)


class EmailRequest(BaseModel):
    email: str = Field(max_length=254)


class SessionResponse(BaseModel):
    public: bool = Field(description="The public site: search and imports need the owner's key.")
    signed_in: bool = Field(description="This browser may search (always true on a PC without a key).")
    accounts: bool = Field(False, description="Signing up and in with an email is switched on.")
    account: Optional[AccountInfo] = Field(None, description="The account this browser is signed in to.")
    nba: bool = Field(False, description="The NBA is loaded here (on the owner's PC only for now).")


class SignInRequest(BaseModel):
    key: str = Field(min_length=1, max_length=200)


class AccountRequest(BaseModel):
    """Sign up or sign in. The lengths are checked again with friendlier messages."""
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500, examples=["Nunn's 3-point percentage in his last 5 games"])


class AskResponse(BaseModel):
    """The answer to a plain-language question, or why there isn't one."""

    question: str
    status: Literal["answered", "unanswerable", "needs_clarification", "invalid", "error"] = Field(
        description=(
            "answered: result is set. unanswerable: the data can't answer it. "
            "needs_clarification: a name was unknown or ambiguous (see candidates). "
            "invalid: the question couldn't be turned into a valid query. error: the LLM call failed."
        )
    )
    message: str
    headline: Optional[str] = Field(None, description=(
        "A ready answer in one sentence, for a question about a single game (\"most points in a game\")."))
    spec: Optional[QuerySpec] = Field(None, description="The structured query the question was turned into.")
    result: Optional[QueryResponse] = None
    ranking_kind: Optional[Literal["team_rankings", "matchup", "player_rankings", "player_profile", "lineups"]] = Field(
        None, description="Set for ranking questions instead of spec/result.")
    ranking_spec: Optional[dict] = Field(None, description="The ranking request the question was turned into.")
    ranking_result: Optional[
        "RankingsResponse | MatchupResponse | PlayerRankingsResponse | PlayerProfileResponse | LineupsResponse"] = None
    candidates: list[Candidate] = []
    season_fallback: Optional[Literal["previous_season", "with_previous_season"]] = Field(None, description=(
        "Set when the question named no season and this season had too few matching games: "
        "previous_season = no games this season, so result is last season's; "
        "with_previous_season = under 5 games (a small sample), so last season is in previous_season_result too."))
    fallback_season: Optional[str] = Field(None, description="The season used for the fallback (last season).")
    previous_season_result: Optional[
        "QueryResponse | RankingsResponse | MatchupResponse | PlayerRankingsResponse | PlayerProfileResponse "
        "| LineupsResponse"] = None


class AgentRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500, examples=[
        "Is Panathinaikos rebounding better in its last 6 games than over the season?"])
    conversation_id: Optional[str] = Field(None, pattern=r"^[A-Za-z0-9_-]{1,64}$", description=(
        "Leave out to start a conversation; send back the id from the response to ask a follow-up "
        "(\"and Zalgiris?\"). Conversations keep their last 5 questions and are deleted after 30 days."))


class AgentStep(BaseModel):
    """One tool call the agent made, in order."""

    tool: str
    args: dict = Field(description="The arguments the LLM filled in (validated before the tool ran).")
    result: str = Field(description="What the tool returned, which is what the LLM read.")
    data: Optional[dict] = Field(None, description=(
        "The same result as structured data, for the page's cards (the LLM never sees it): kind "
        "('query' or a ranking kind), result (a QueryResponse or ranking result, like /ask's), "
        "previous_result, season_fallback, fallback_season, and teams {id: {id, name, image}}."))


class AgentResponse(BaseModel):
    """The agent's answer and every tool call behind it."""

    question: str
    conversation_id: str = Field(description="Send this with the next question to continue the conversation.")
    status: Literal["answered", "error"] = Field(
        description="answered: answer is set. error: the LLM call failed.")
    answer: str
    check: Optional[Literal["passed", "fixed", "fallback"]] = Field(None, description=(
        "The number check: passed (every number came from a tool result), fixed (it passed after one "
        "retry) or fallback (it failed twice, so the answer is the raw tool results)."))
    steps: list[AgentStep] = []


QueryResponse.model_rebuild()  # resolve the forward reference to ComparisonSide


# --- Rankings ----------------------------------------------------------------

TeamStatName = Literal[RANKABLE_TEAM_STATS]


class RankingSpec(BaseModel):
    """Rank every team on its stats, over the games that match the filters."""

    model_config = ConfigDict(extra="forbid")

    stats: Optional[list[TeamStatName]] = Field(
        None, min_length=1, description="Stats to rank on; null means every team stat. Rows are sorted by the first."
    )
    competition: LeaguePage = Field("euroleague", description=COMPETITION_DESCRIPTION)
    season: Optional[SeasonName] = Field(None, description="Season such as '2026-27'; null means all loaded seasons.")
    phase: Optional[Phase] = None
    venue: Optional[Venue] = Field(None, description="Only each team's home (or away, neutral) games.")
    result: Optional[Literal["won", "lost"]] = Field(None, description="Only the games each team won (or lost).")
    max_margin: Optional[int] = Field(
        None, ge=1, le=50, description="Only games decided by at most this many points, e.g. 5 for close games."
    )
    last_n: Optional[int] = Field(None, ge=1, le=100, description="Each team's N most recent matching games.")
    per: Literal["game", "total"] = Field("game", description="Per-game averages or season totals.")
    order: Literal["highest", "lowest"] = Field(
        "highest", description="'lowest' makes rank 1 the lowest value, e.g. fewest turnovers."
    )
    side: Literal["team", "opponent"] = Field(
        "team", description="'opponent' ranks what teams allowed, e.g. points conceded."
    )

    @model_validator(mode="after")
    def check_stats(self):
        if self.stats and len(set(self.stats)) != len(self.stats):
            raise ValueError("Each stat may be listed only once.")
        if self.side == "opponent" and self.stats and "win_pct" in self.stats:
            raise ValueError("win_pct is the team's own record; use side 'team'.")
        if self.side == "opponent" and self.stats and {"forced_turnovers", "forced_tov_pct"} & set(self.stats):
            raise ValueError("forced_turnovers and forced_tov_pct are already the opponents' numbers; use side 'team'.")
        return self


class MatchupSpec(RankingSpec):
    """Two teams side by side, each with its league rank for every stat."""

    team_a: str = Field(description="First team, e.g. 'Panathinaikos'.")
    team_b: str = Field(description="Second team, e.g. 'Virtus'.")
    venue_b: Optional[Venue] = Field(None, description=(
        "team_b's venue when it differs from team_a's (venue): 'A at home vs B away' -> venue 'home', "
        "venue_b 'away'. team_b is then ranked among every team's games at that venue. null = the same as venue."))


class RankingRow(BaseModel):
    team: str
    team_id: Optional[int] = None
    games: int
    values: dict[str, Optional[float]] = Field(description="Per game, total or percentage, as ranked.")
    ranks: dict[str, Optional[int]] = Field(description="1 = highest value, also for turnovers and fouls.")
    best_ranks: dict[str, Optional[int]] = Field({}, description=(
        "Matchups only: 1 = best (fewest turnovers, best defensive rating; for side 'opponent', allowed "
        "the least). Stats that are neither good nor bad (pace, possessions, 3PA rate) are left out."))
    summary: dict[str, StatSummary]


class RankingsResponse(BaseModel):
    stats: list[str]
    filters: dict
    per: str
    side: str
    team_count: int
    teams: list[RankingRow]


class MatchupResponse(BaseModel):
    stats: list[str]
    filters: dict
    per: str
    side: str
    team_count: int = Field(description="Ranks are out of this many teams.")
    team_b_count: Optional[int] = Field(None, description=(
        "With venue_b: team_b's ranks are out of this many teams (those with games at its venue)."))
    team_a: RankingRow
    team_b: RankingRow
    answer: str = Field(description="A readable side-by-side table.")
    team_a_games: Optional[QueryResponse] = Field(None, description=(
        "With last_n: team_a's games one by one, with the box-score stats asked for (points if there are none)."))
    team_b_games: Optional[QueryResponse] = Field(None, description="With last_n: team_b's games, the same way.")


# --- Player rankings ---------------------------------------------------------

PlayerStatName = Literal[RANKABLE_PLAYER_STATS]


class PlayerRankingSpec(BaseModel):
    """Rank every player with enough matching games."""

    model_config = ConfigDict(extra="forbid")

    stats: Optional[list[PlayerStatName]] = Field(
        None, min_length=1, description="Stats to rank on; null means every player stat. Rows are sorted by the first."
    )
    competition: LeaguePage = Field("euroleague", description=COMPETITION_DESCRIPTION)
    season: Optional[SeasonName] = None
    phase: Optional[Phase] = None
    venue: Optional[Venue] = None
    result: Optional[Literal["won", "lost"]] = None
    max_margin: Optional[int] = Field(None, ge=1, le=50, description="Only games decided by at most this many points.")
    last_n: Optional[int] = Field(None, ge=1, le=100, description="Each player's N most recent matching games.")
    team: Optional[str] = Field(None, description="Only players' games for this team.")
    per: Literal["game", "total", "per40"] = Field("game", description="Per game, totals or per 40 minutes.")
    min_games: Optional[int] = Field(
        None, ge=0, le=100,
        description="Games needed to be ranked; null = half the games of the most active player, rounded up.",
    )
    min_minutes: Optional[float] = Field(None, ge=0, le=48, description="Minutes per game needed to be ranked.")
    limit: Optional[int] = Field(50, ge=1, le=500, description="Rows returned; ranks are still out of everyone ranked.")
    order: Literal["highest", "lowest"] = Field(
        "highest", description="'lowest' makes rank 1 the lowest value, e.g. fewest turnovers."
    )

    @model_validator(mode="after")
    def check_stats(self):
        if self.stats and len(set(self.stats)) != len(self.stats):
            raise ValueError("Each stat may be listed only once.")
        return self


class PlayerProfileSpec(PlayerRankingSpec):
    """One player's value and rank in every stat."""

    player: str = Field(description="Player name, e.g. 'Nunn'.")
    limit: Optional[int] = Field(None, description="Ignored for a profile.")


class PlayerRankingRow(BaseModel):
    player: str
    team: str = Field(description="Latest team in the matching games.")
    games: int
    minutes_per_game: float
    qualified: bool = Field(description="False when below min_games/min_minutes: values but no ranks.")
    values: dict[str, Optional[float]]
    ranks: dict[str, Optional[int]]
    summary: dict[str, StatSummary]


class PlayerRankingsResponse(BaseModel):
    stats: list[str]
    filters: dict
    per: str
    min_games: int = Field(description="The minimum that was applied.")
    ranked_count: int = Field(description="Ranks are out of this many players.")
    unranked: int = Field(description="Players left out by the minimum.")
    players: list[PlayerRankingRow]


class PlayerProfileResponse(BaseModel):
    stats: list[str]
    filters: dict
    per: str
    min_games: int
    ranked_count: int
    player: PlayerRankingRow
    answer: str


# --- Lineups -----------------------------------------------------------------

LineupSort = Literal["net_rating", "off_rating", "def_rating", "net_per_40", "plus_minus", "minutes",
                     "points_for_per_40", "points_against_per_40"]


class LineupSpec(BaseModel):
    """Rank a team's duos, trios, 4- or 5-man lineups by how they did on the floor together."""

    model_config = ConfigDict(extra="forbid")

    team: str = Field(description="The team, e.g. 'Panathinaikos'.")
    size: Literal[2, 3, 4, 5] = Field(2, description="Players in the group: 2 = duos, 3 = trios, 5 = full lineups.")
    with_players: Optional[list[str]] = Field(
        None, max_length=4, description="Only groups that include all of these players, e.g. the best duo with one player.")
    competition: Literal["euroleague", "eurocup", "nba"] = Field(
        "euroleague", description="Lineups need play-by-play: Euroleague, EuroCup and NBA only.")
    season: Optional[SeasonName] = None
    seasons: Optional[list[SeasonName]] = Field(None, min_length=2, max_length=10)
    phase: Optional[Phase] = None
    last_n: Optional[int] = Field(None, ge=1, le=100, description="Only the team's N most recent games.")
    sort: LineupSort = Field("net_rating", description=(
        "net_rating = points scored minus allowed per 100 possessions together (the default 'best'); "
        "off_rating / def_rating = offense / defense per 100 possessions (def_rating with order 'lowest' = best "
        "defense); net_per_40 = plus-minus per 40 minutes; plus_minus = total; minutes = most used."))
    order: Literal["highest", "lowest"] = Field(
        "highest", description="'lowest' for the worst lineups, or the best defense with points_against_per_40.")
    limit: int = Field(10, ge=1, le=50, description="Lineups listed; there is no minimum-minutes cutoff.")

    @model_validator(mode="after")
    def check_lineup(self):
        if self.season is not None and self.seasons is not None:
            raise ValueError("Give either season or seasons, not both.")
        if self.with_players and len(self.with_players) >= self.size:
            raise ValueError(f"A {self.size}-man lineup can include at most {self.size - 1} named players.")
        return self


class LineupRow(BaseModel):
    players: list[str]
    games: int
    minutes: float
    points_for: int
    points_against: int
    plus_minus: int
    net_per_40: float = Field(description="Plus-minus per 40 minutes together.")
    possessions: float = Field(description="Estimated possessions together (average of both teams).")
    off_rating: Optional[float] = Field(description="Points scored per 100 possessions together.")
    def_rating: Optional[float] = Field(description="Points allowed per 100 possessions together.")
    net_rating: Optional[float] = Field(description="off_rating - def_rating.")
    small_sample: bool = Field(description="True when under 40 minutes together: read the per-40 numbers with care.")


class LineupsResponse(BaseModel):
    team: str
    size: int
    sort: str
    order: str
    filters: dict
    games: int = Field(description="Games the lineups were counted over (games with sound play-by-play).")
    lineup_count: int = Field(description="Every group that played together, before the limit.")
    lineups: list[LineupRow]
    notes: list[str] = []
    answer: str


AskResponse.model_rebuild()  # resolve the ranking response types defined above


# --- Scores calendar -----------------------------------------------------------

class ScheduleTeam(BaseModel):
    id: int
    name: str
    image: Optional[str] = Field(None, description="Logo or photo address on its source's own server, when "
                                                   "known (for local use only).")


class ScheduleGame(BaseModel):
    competition: LeaguePage
    source_game_id: str = Field(description="The league's own game id.")
    game_id: Optional[int] = Field(description="The game's id once it is loaded (played), else null.")
    start_time: str = Field(description="Tip-off, ISO 8601 UTC.")
    time_confirmed: bool = Field(description="False when only the day is known yet (start_time is then noon in "
                                             "Athens that day).")
    round_number: Optional[int]
    phase: Optional[str]
    venue: Optional[str] = Field(description="Arena, for scheduled games.")
    home: ScheduleTeam
    away: ScheduleTeam
    home_score: Optional[int]
    away_score: Optional[int]
    status: Literal["final", "scheduled", "in_progress", "awaiting_result"] = Field(description=(
        "final: played and loaded. scheduled: not started. in_progress: started under 3 hours ago (no live "
        "scores). awaiting_result: should be over, but the result isn't loaded yet (the daily update loads it)."))


class SeasonsResponse(BaseModel):
    competition: LeaguePage
    seasons: list[str] = Field(description="Every season with games or a schedule, newest first.")
    latest: Optional[str] = Field(description="The newest season with a played game: what the league's page opens.")


class GamesResponse(BaseModel):
    start: Optional[str] = Field(description="The range asked for; null for a whole season.")
    end: Optional[str]
    season: Optional[str] = Field(description="The season asked for; null for a range.")
    competition: Optional[LeaguePage]
    games: list[ScheduleGame]


class Named(BaseModel):
    """A player or team: its id here, its name and its picture."""
    id: int
    name: str
    image: Optional[str] = Field(None, description="Logo or photo address on its source's own server, when "
                                                   "known (for local use only).")


class PerformanceLine(BaseModel):
    game_id: int
    start_time: str = Field(description="Tip-off, ISO 8601 UTC.")
    player: Named
    team: Named
    opponent: Named
    home: bool = Field(description="True when the player's team was the home team.")
    team_score: Optional[int]
    opponent_score: Optional[int]
    stats: dict[str, Optional[float]] = Field(description=(
        "points, pir (NBA: efficiency), total_rebounds, assists and minutes (decimal minutes) in this game."))


class PerformancesResponse(BaseModel):
    competition: LeaguePage
    season: str
    phase: Optional[str] = Field(description="Null for a whole season.")
    round_number: Optional[int] = Field(description="Null for games without a round number (Greek playoffs): "
                                                    "then the round is the phase's games of the last 7 days.")
    games_played: int = Field(description="Games of the round loaded so far.")
    games_in_round: Optional[int] = Field(description="Played plus scheduled games of the round; null if unknown "
                                                         "and for a whole season.")
    first_game: str = Field(description="Start of the round's first played game, ISO 8601 UTC.")
    last_game: str = Field(description="Start of the round's latest played game, ISO 8601 UTC.")
    leaders: dict[str, list[PerformanceLine]] = Field(description=(
        "points, pir (NBA: efficiency), total_rebounds and assists: the round's best single games, best first."))


class StandingRow(BaseModel):
    rank: int
    team: Named
    played: int
    wins: int
    losses: int
    win_pct: float
    league_points: Optional[int] = Field(description="Greek league only: 2 per win, 1 per loss (its ranking).")
    games_behind: Optional[float] = Field(None, description="NBA only: games behind the conference's first.")
    conference_wins: Optional[int] = Field(None, description="NBA only: record against its own conference.")
    conference_losses: Optional[int] = None
    points_for: int = Field(description="Regulation points: overtime is left out, as in the official tables "
                                        "(Greek games keep their full scores).")
    points_against: int
    point_diff: int
    home_wins: int
    home_losses: int
    away_wins: int
    away_losses: int
    last_games: list[Literal["W", "L"]] = Field(description="The last 5 results, oldest first.")
    streak: str = Field(description="e.g. 'W3': three wins in a row.")


class StandingGroup(BaseModel):
    name: Optional[str] = Field(description="'A', 'B', ... for EuroCup groups, 'East' and 'West' for the NBA; null for a single table.")
    teams: list[StandingRow]


class StandingsResponse(BaseModel):
    competition: LeaguePage
    season: str
    games: int = Field(description="Regular-season games counted.")
    groups: list[StandingGroup]


class BoxPlayer(BaseModel):
    player: Named
    started: Optional[bool] = Field(description="Null when the source doesn't say (Greek league).")
    stats: dict[str, Optional[float]] = Field(description=(
        "The player's game: points, minutes (decimal minutes), fg2/fg3/ft made and attempted, rebounds, "
        "assists, steals, turnovers, blocks, fouls, pir, plus_minus, ... (the stats the source gives)."))


class BoxTeam(BaseModel):
    team: Named
    score: Optional[int]
    coach: Optional[str]
    players: list[BoxPlayer] = Field(description="Starters first, then by minutes played.")
    totals: dict[str, Optional[float]] = Field(description="The team's own totals for the game.")
    advanced: dict[str, float] = Field(default_factory=dict, description=(
        "The game's possessions, pace, ratings (per 100 possessions), eFG%, TS%, rebound shares..."))


class BoxPeriod(BaseModel):
    period: Literal["q1", "q2", "q3", "q4", "ot"] = Field(description="ot: all overtime periods together.")
    home: Optional[int]
    away: Optional[int]


class BoxScoreResponse(BaseModel):
    game_id: int
    source_game_id: str
    competition: LeaguePage
    season: str
    phase: Optional[str]
    round_number: Optional[int]
    start_time: str = Field(description="Tip-off, ISO 8601 UTC.")
    neutral_venue: bool
    home: BoxTeam
    away: BoxTeam
    periods: list[BoxPeriod] = Field(description="Points per quarter; empty when the source has none (Greek league).")
    referees: list[str]


# --- Player page ------------------------------------------------------------------

class PlayerBio(BaseModel):
    """From the Euroleague people lists; all empty for Greek-league-only players."""
    position: Optional[str]
    jersey: Optional[str] = Field(description="Shirt number at his latest club.")
    height_cm: Optional[int]
    weight_kg: Optional[int]
    birth_date: Optional[str]
    age: Optional[int]
    birth_country: Optional[str]
    country: Optional[str] = Field(description="Nationality.")


class Shooting(BaseModel):
    made: float
    attempted: float
    pct: Optional[float] = Field(description="0-100; null with no attempts.")


class PlayerAverages(BaseModel):
    games: int
    wins: int
    losses: int
    per_game: dict[str, Optional[float]] = Field(
        description="Per-game averages; null when no game recorded the stat (the Greek league has no plus_minus).")
    shooting: dict[str, Shooting] = Field(description="fg_pct, fg2_pct, fg3_pct, ft_pct from summed makes and attempts.")


class PlayerSeason(BaseModel):
    competition: str
    season: str = Field(description="e.g. '2025-26', or 'career' for all loaded seasons of the league.")
    phase: Optional[PagePhase] = Field(None, description="The NBA: 'regular_season' or 'playoffs'; null: every phase.")
    teams: list[Named] = Field(description="The teams he played for, in order.")
    averages: PlayerAverages


class PlayerGame(BaseModel):
    game_id: int
    start_time: str
    competition: str
    season: str
    team: Named
    opponent: Named
    venue: Venue
    team_score: Optional[int]
    opponent_score: Optional[int]
    started: Optional[bool] = Field(description="Null when the source doesn't say (Greek league).")
    stats: dict[str, Optional[float]]
    phase: Optional[PagePhase] = None


class PlayerNextGame(BaseModel):
    competition: str
    start_time: str
    time_confirmed: bool
    venue: Literal["home", "away"]
    opponent: Named
    versus: Optional[PlayerAverages] = Field(
        description="His loaded games against this opponent (every league), null if none.")
    source_game_id: str = Field(description="The league's own game id, for GET /previews.")


class PlayerPageResponse(BaseModel):
    player: Named
    team: Optional[Named] = Field(description="The team of his latest game.")
    bio: PlayerBio
    season: Optional[str] = Field(description="The season of `games`.")
    seasons: list[PlayerSeason] = Field(description="Per league and season, newest first.")
    career: list[PlayerSeason] = Field(description="Per league, over the loaded seasons only (2007-08 on).")
    games: list[PlayerGame] = Field(description="Game log of `season`, every league, newest first.")
    next_game: Optional[PlayerNextGame]


# --- One player's game (the box score popup) ---------------------------------------

class GameShot(BaseModel):
    x: int = Field(description="cm sideways from the basket (negative: left as seen from half court).")
    y: int = Field(description="cm from the basket towards half court (the baseline is about -157).")
    value: Literal[2, 3]
    made: bool
    period: int = Field(description="1-4, 5+ for overtimes.")
    clock: Optional[str] = Field(description="Time left in the period, e.g. '07:56'.")
    zone: Optional[str]


class GamePeriodLine(BaseModel):
    period: int = Field(description="1-4, 5+ for overtimes.")
    stats: dict[str, Optional[float]] = Field(description="Counted from his play-by-play events; minutes from the stints.")


class PlayerGameResponse(BaseModel):
    game_id: int
    competition: str
    season: str
    start_time: str
    player: Named
    team: Named
    opponent: Named
    venue: Venue
    team_score: Optional[int]
    opponent_score: Optional[int]
    started: Optional[bool]
    stats: dict[str, Optional[float]] = Field(description="His box score line for the game.")
    periods: list[GamePeriodLine] = Field(description="One line per quarter (and overtime); empty without play-by-play (Greek league).")
    shots: list[GameShot] = Field(description="His field-goal attempts with their spot; empty without a shot list (Greek league).")


# --- Team page ----------------------------------------------------------------------

class TeamLeague(BaseModel):
    competition: LeaguePage
    games: int


class TeamRecord(BaseModel):
    """This league and season, every phase (the NBA: the regular season)."""
    wins: int
    losses: int
    home_wins: int
    home_losses: int
    away_wins: int
    away_losses: int


class TeamGameRow(BaseModel):
    game_id: int
    start_time: str
    phase: Optional[PagePhase]
    round_number: Optional[int]
    venue: Venue
    opponent: Named
    team_score: int
    opponent_score: int
    wins: int = Field(description="The running record after this game.")
    losses: int
    stats: dict[str, Optional[float]] = Field(description="The team's line: points, rebounds, shooting, ...")


class TeamUpcomingGame(BaseModel):
    start_time: str
    time_confirmed: bool
    round_number: Optional[int]
    phase: Optional[str]
    venue: Literal["home", "away"]
    opponent: Named
    arena: Optional[str]
    source_game_id: str = Field(description="The league's own game id, for GET /previews.")


class TeamStatLine(BaseModel):
    stat: str
    value: Optional[float] = Field(description="Per game; percentages 0-100.")
    rank: Optional[int] = Field(description="Among the league's teams; 1 = best (fewest turnovers, ...).")
    opponent: Optional[float] = Field(None, description="What opponents did against the team (box-score stats).")
    opponent_rank: Optional[int] = Field(None, description="1 = allowed the least (forced the most turnovers).")


class TeamPlayer(BaseModel):
    player: Named
    bio: PlayerBio
    averages: PlayerAverages


class TeamSeason(BaseModel):
    season: str
    wins: int
    losses: int
    regular_wins: int
    regular_losses: int
    rank: Optional[int] = Field(description="Regular-season place (in its group for the EuroCup).")
    group: Optional[str]
    teams_in_table: Optional[int]
    furthest: Phase = Field(description="The latest phase it played in.")
    points_per_game: float
    allowed_per_game: float
    margin_per_game: float
    playoff_rounds: Optional[int] = Field(None, description="The NBA: playoff rounds it played (4 = the Finals).")
    champion: bool = Field(False, description="The NBA: it won the Finals.")


class TeamPageResponse(BaseModel):
    team: Named
    competition: LeaguePage
    season: Optional[str] = Field(description="Null when the team has no games in this league.")
    leagues: list[TeamLeague] = Field(description="The leagues it played in this season (else in any season).")
    seasons: list[str] = Field(description="Seasons it has games in, in this league, newest first.")
    record: TeamRecord
    standing: Optional[StandingRow] = Field(description="Its row in the regular-season table.")
    standings: Optional[StandingGroup] = Field(description="The table (its group in the EuroCup) it is in.")
    games: list[TeamGameRow] = Field(description="Played games of the season, oldest first.")
    upcoming: list[TeamUpcomingGame] = Field(description="Its next games in this league, soonest first.")
    team_count: int = Field(description="Teams in the league's stat ranks.")
    stats: list[TeamStatLine]
    players: list[TeamPlayer] = Field(description="Everyone who played for it in this league and season.")
    history: list[TeamSeason] = Field(description="Each loaded season in this league, newest first.")


# --- Who steps up without a player ----------------------------------------------------


class StepUpLine(BaseModel):
    """One player's numbers with the absent player, or without him."""
    games: int
    minutes: float = Field(description="Games he missed: per game. Minutes he sat: in all.")
    values: dict[str, float] = Field(description=(
        "Games he missed: per game. Minutes he sat: per 40 minutes on the floor. points, fg2_made, "
        "fg2_attempted, fg3_made, fg3_attempted, ft_made, ft_attempted, total_rebounds, assists, steals, "
        "blocks, turnovers, fg_attempted (2PA + 3PA)."))
    shot_share: Optional[float] = Field(description="% of the team's field-goal attempts in that time.")


class StepUpTeam(BaseModel):
    """The team with him or without him. Games he missed: record and points per game.
    Minutes he sat: minutes, points in that time and ratings per 100 possessions."""
    games: int
    minutes: Optional[float] = None
    wins: Optional[int] = None
    losses: Optional[int] = None
    points_for: Optional[float] = None
    points_against: Optional[float] = None
    off_rating: Optional[float] = None
    def_rating: Optional[float] = None
    net_rating: Optional[float] = None


class StepUpTeammate(BaseModel):
    player: Named
    position: Optional[str]
    with_him: Optional[StepUpLine] = Field(description="Null: never played (or on the floor) with him in these games.")
    without_him: StepUpLine
    small_sample: bool = Field(description="Fewer than 3 games, or under 40 minutes, with him or without him.")


class StepUpView(BaseModel):
    games: int = Field(description="Games he missed, or games he played that have sound play-by-play.")
    teammates: list[StepUpTeammate] = Field(description="Most extra shots without him first, small samples last.")
    team_with: Optional[StepUpTeam]
    team_without: Optional[StepUpTeam]
    note: Optional[str] = Field(description="Why the view is empty or partial.")


class WithoutPlayerResponse(BaseModel):
    team: Named
    player: Named
    season: str
    competition: QueryCompetition
    seasons: list[str] = Field(description="Every season he played for the team, newest first.")
    leagues: list[LeaguePage] = Field(description="The team's leagues this season where he played for it.")
    absent: Optional[StepUpLine] = Field(description="His own numbers per game in the games he played.")
    missed: StepUpView = Field(description="The games he missed, from the box scores (every league).")
    on_floor: StepUpView = Field(description="The minutes he sat in the games he played, from the play-by-play "
                                             "(not the Greek league).")


# --- One game's preview -------------------------------------------------------------


class PreviewLeader(BaseModel):
    stat: Literal["points", "total_rebounds", "assists", "pir", "efficiency"]
    player: Named
    value: float = Field(description="Per game, this league and season.")
    games: int


class PreviewPlayer(BaseModel):
    player: Named
    bio: PlayerBio
    averages: PlayerAverages = Field(description="For this team, this league and season.")
    versus: Optional[PlayerAverages] = Field(
        description="His loaded games against the other team (any club, every league, 2007-08 on), null if none.")


InjuryStatus = Literal["out", "doubtful", "questionable", "probable", "available", "listed"]


class Injury(BaseModel):
    player: Named
    team_id: int
    status: InjuryStatus = Field(description="listed: on the report, with no status word found.")
    note: str = Field(description="The report's comment (or its line).")
    reported_at: str = Field(description="When the report was saved, ISO 8601 UTC.")
    source: str = Field(description="Who wrote the report, as shown after \"per\": 'Basketnews'.")
    source_url: str = Field(description="The report's article.")
    position: Optional[str] = Field(None, description="As the report writes it: 'PG'.")
    status_text: Optional[str] = Field(None, description="The report's own status words: 'Game-time'.")
    round: Optional[str] = Field(None, description="Which round the line is about: 'Round 18'.")
    comment: Optional[str] = Field(None, description="The report's comment on him.")
    new: bool = Field(False, description="The line is new on the report (its first 24 hours).")


class ReportOnlyInjury(BaseModel):
    name: str = Field(description="As the report writes it; he has no game here yet, so no player page.")
    position: Optional[str] = None
    status: InjuryStatus
    status_text: Optional[str] = None
    round: Optional[str] = None
    comment: Optional[str] = None
    new: bool = False


class SeasonGameRow(BaseModel):
    game_id: int
    start_time: str
    competition: LeaguePage
    phase: Optional[PagePhase]
    round_number: Optional[int]
    venue: Venue
    opponent: Named
    team_score: int
    opponent_score: int


class VenueSplit(BaseModel):
    games: int = Field(description="Games at this venue this season, in this league.")
    stats: list[TeamStatLine] = Field(description=(
        "Per game over those games only, ranked among every team's games at that venue (1 = best)."))


class VenueSplits(BaseModel):
    home: VenueSplit
    away: VenueSplit


class PreviewTeam(BaseModel):
    team: Named
    record: TeamRecord
    last_10_wins: int
    last_10_losses: int
    streak: Optional[str] = Field(description="e.g. 'W3' (every phase); null before its first game.")
    standing: Optional[StandingRow] = Field(description="Its row in the regular-season table.")
    season_games: list[SeasonGameRow] = Field(description=(
        "Every game it played this season, in any league (Euroleague and Greek league...), newest first."))
    stats: list[TeamStatLine] = Field(description="Per game, with league ranks (1 = best).")
    venue_stats: VenueSplits = Field(description="The same stats over its home games and its away games only.")
    leaders: list[PreviewLeader] = Field(description=(
        "Best per-game points, rebounds, assists and PIR (the NBA: efficiency) among players with at least half of the team's games."))
    players: list[PreviewPlayer] = Field(description="Everyone who played for it this season, most points first.")
    injuries: list[Injury] = Field(description="From the latest Basketnews injury report, worst first.")
    report_only: list[ReportOnlyInjury] = Field(default_factory=list, description=(
        "The report's players with no game here yet (no player row), worst first."))


class PreviewMeeting(BaseModel):
    game_id: int
    start_time: str
    competition: LeaguePage
    season: str
    home: Named
    away: Named
    home_score: int
    away_score: int


class GamePreviewResponse(BaseModel):
    competition: LeaguePage
    season: str
    source_game_id: str = Field(description="The league's own game id.")
    game_id: Optional[int] = Field(description="The played game's id (for its box score), null until played.")
    status: Literal["scheduled", "final"] = Field(description=(
        "final: played and loaded; its numbers then include this game."))
    start_time: str = Field(description="Tip-off, ISO 8601 UTC.")
    time_confirmed: bool
    round_number: Optional[int]
    phase: Optional[str]
    arena: Optional[str]
    home_score: Optional[int]
    away_score: Optional[int]
    home: PreviewTeam
    away: PreviewTeam
    standings: list[StandingGroup] = Field(description="The table the teams are in (each one's group in the EuroCup).")
    team_count: int = Field(description="Teams in the league's stat ranks.")
    head_to_head: list[PreviewMeeting] = Field(description="Every loaded meeting, every league, newest first.")


class ProjectionMissing(BaseModel):
    player: Named
    status: Optional[str] = Field(description="His status on the latest injury report, if listed.")
    points: Optional[float] = Field(description="His projected points if he played, when the model counts him.")
    presence: Optional[float] = Field(description="The share of the team's recent games here he played (0-1).")
    value: float = Field(description=(
        "His projected points above the model's line for a top scorer, times his presence: what moves the "
        "scores (0: nothing)."))
    note: Optional[str] = Field(description="Why nothing moves for him, when nothing does.")
    own: float = Field(0.0, description="Points his absence adds to his team's projected score (0 or less).")
    opponent: float = Field(0.0, description="Points his absence adds to the opponent's projected score (0 or more).")


class ProjectionTeam(BaseModel):
    team: Named
    offence: float = Field(description="Points scored per 100 possessions, as the model rates it.")
    defence: float = Field(description="Points allowed per 100 possessions (lower is better).")
    possessions: float = Field(description="Possessions per game.")
    games: int = Field(description="This season's earlier games the rating rests on.")
    edges: list[str] = Field(description=(
        "Where this team's attack meets a defence that lets it through (strongest first), then where it "
        "struggles against a defence that stops it."))
    missing: list[ProjectionMissing] = Field(default_factory=list, description=(
        "The team's players missing the game (the injury report's out, or the `out` list), the ones who move the "
        "scores most first."))
    absence_points: float = Field(0.0, description=(
        "Points the missing players (both teams') add to this team's projected score in the game: negative for "
        "its own top scorers out, positive for the opponent's. Its score without the absences is the period's "
        "points minus this."))


class ProjectedPeriod(BaseModel):
    period: Literal["game", "first_half", "second_half", "q1", "q2", "q3", "q4"]
    home: float
    away: float
    total: float
    margin: float = Field(description="Home minus away.")
    team_sd: Optional[float] = Field(description="Spread of the model's past misses on a team's points.")
    total_sd: Optional[float]
    margin_sd: Optional[float]


class ProjectionSuggestion(BaseModel):
    period: str
    kind: Literal["winner", "handicap", "total", "team_total"]
    side: str = Field(description=(
        "total: over/under; team_total: home_over, home_under, away_over, away_under; winner and "
        "handicap: home/away."))
    line: Optional[float] = Field(description="Handicap lines are added to that team's score: -4.5 = wins by 5+.")
    text: str = Field(examples=["Olympiacos Piraeus over 78.5 points"])
    probability: float = Field(description="The model's chance, 0-1.")
    mean: float = Field(description="The projected number the line is about (points, total or this team's margin).")
    low: float = Field(description="80% range, low end.")
    high: float
    reasons: list[str] = Field(description="The projection and the stats behind the line.")


class LineCheckSide(BaseModel):
    text: str = Field(examples=["Kolossos Rhodes +6.5"])
    probability: float = Field(description="The model's chance, 0-1.")


class LineCheckResponse(BaseModel):
    kind: Literal["handicap", "total"]
    line: float = Field(description="handicap: the home team's line (+6.5 = the home team gets 6.5 points).")
    sides: list[LineCheckSide]
    favoured: str = Field(examples=["The stats favour Kolossos Rhodes +6.5 (62%)."])


class PricedLineResponse(BaseModel):
    period: str
    kind: Literal["winner", "handicap", "total", "team_total"]
    side: str
    line: Optional[float]
    price: float = Field(description="Decimal odds.")
    text: str = Field(examples=["Kolossos Rhodes +7.5"])
    probability: Optional[float] = Field(description="The model's chance it wins, 0-1 (null: spread not known yet).")
    implied: float = Field(description="1 / price: the bookmaker's chance, its margin included.")
    likely: bool = Field(description="The model gives it 75% or more, and the price isn't an obvious one (1.15+).")


class ProjectionOffer(BaseModel):
    bookmaker: str = Field(examples=["Stoiximan"])
    fetched_at: str
    source_url: str
    lines: list[PricedLineResponse] = Field(description="Most likely first.")


class MarketLineResponse(PricedLineResponse):
    books: int = Field(description="How many bookmakers offer this line (the market line: the one most offer).")


class MarketBookmaker(BaseModel):
    bookmaker: str = Field(examples=["Betsson"])
    lines: list[PricedLineResponse] = Field(description="Most likely first.")


class MarketTally(BaseModel):
    won: int
    lost: int
    pushed: int = Field(description="Landed exactly on the line: neither won nor lost.")
    returned: float = Field(description="Won (+) or lost (-) in all with 1 staked on each line at its median price.")


class MarketRecordRow(BaseModel):
    kind: Literal["winner", "handicap", "total"]
    favoured: MarketTally = Field(description="The side the model gave the higher chance.")
    green: MarketTally = Field(description="Those of them the model also gave more than the bookmakers did.")


class MarketRecordResponse(BaseModel):
    season: str
    games: int = Field(description="Finished games with odds read before tip-off.")
    replayed: int = Field(description=(
        "How many of them had the model's chance worked out afterwards, from an old reading and the games before it."))
    markets: list[MarketRecordRow]


class ProjectionMarket(BaseModel):
    source: str = Field(examples=["The Odds API"])
    fetched_at: str
    updated_at: Optional[str] = Field(description="The newest change at any of the bookmakers.")
    books: int = Field(description="How many bookmakers priced the game.")
    lines: list[MarketLineResponse] = Field(description=(
        "Both sides of each market at the market line: the winner's median prices, and the handicap and total "
        "most bookmakers offer, with their median prices."))
    bookmakers: list[MarketBookmaker]
    record: Optional[MarketRecordResponse] = Field(None, description=(
        "How often the side the stats favoured won this season, on each game's last lines before tip-off."))


class OddsPageRequest(BaseModel):
    url: str = Field(max_length=1000, examples=["https://www.stoiximan.gr/apodoseis/kolossos-aris/0000/"],
                     description="The bookmaker page's address (Stoiximan, Superbet or bet365).")
    text: str = Field(min_length=1, max_length=2000000, description="The page's text (or, from Stoiximan, its event data as JSON).")


class PlayerOddsLine(BaseModel):
    player_id: int
    market: str = Field(description="As in the player picks' markets: 'points', 'pra', 'threes', ...")
    bookmaker: str
    line: float
    over_price: Optional[float] = Field(description="Decimal odds; null when that side isn't offered.")
    under_price: Optional[float]


class PlayerOddsResponse(BaseModel):
    available: bool = Field(description="False on the public site, without a key, and for leagues nobody prices.")
    status: Optional[Literal["fetched", "fresh", "failed", "closed", "no key"]] = Field(None, description=(
        "fetched: asked for just now; fresh: asked for in the last 15 minutes; failed: the service didn't answer, so "
        "these are the last saved lines; closed: the game has started, so nothing is asked."))
    fetched_at: Optional[str] = Field(None, description="When these lines were read, ISO 8601 UTC; null: none yet.")
    lines: list[PlayerOddsLine] = []


class OddsPageResponse(BaseModel):
    status: Literal["stored", "saved"] = Field(description=(
        "stored: odds read and kept for the game; saved: the page was only saved (no reader yet, or no odds read)."))
    message: str
    bookmaker: str
    competition: Optional[str] = None
    source_game_id: Optional[str] = None
    prices: int = 0


class GameProjectionResponse(BaseModel):
    """A suggestion, not a promise: see method and track_record."""
    competition: LeaguePage
    season: str
    source_game_id: str
    start_time: str
    home: ProjectionTeam
    away: ProjectionTeam
    possessions: float = Field(description="Expected possessions in the game.")
    periods: list[ProjectedPeriod]
    suggestions: list[ProjectionSuggestion] = Field(description=(
        "For each market the boldest line the model gives 75% or more, with its reasons. Not value bets (the "
        "page no longer shows them: it judges the bookmaker's own lines)."))
    line_checks: list[LineCheckResponse] = Field(description=(
        "A bookmaker's lines (the handicap and total query parameters): each side's chance by the model."))
    factors: dict[str, list[str]] = Field(description=(
        "'home'/'away': this week's picture for each team, from games before tip-off: games in the last 7 and 14 "
        "days, form in this league alone (for teams in two competitions), rotation depth and Greek players' "
        "minutes next to its other competition and the league average, heaviest minutes, and the latest injury "
        "report. Reasons to read next to a line, not weights in the model."))
    offers: list[ProjectionOffer] = Field(description=(
        "Odds sent from a bookmaker's page with the bookmark (kept on this PC only), each next to the model's chance."))
    context: list[str] = Field(description=(
        "Each team's record at this venue and its last games (every league), short rest, and the last meetings."))
    method: list[str]
    track_record: Optional[dict] = Field(description=(
        "The backtest of this league's newest season (eval/backtest_projections.py): average misses next to "
        "a season-average baseline, winners right, and how often the 75% lines hit. Null until it is run."))
    out_from: Literal["report", "page"] = Field("report", description=(
        "Who said who's missing: the latest injury report's out, or the `out` list sent with the request."))
    market: Optional[ProjectionMarket] = Field(None, description=(
        "Bookmakers' lines from The Odds API (Euroleague only), each next to the model's chance; null without any."))


class PlayerMarketLine(BaseModel):
    market: str = Field(examples=["points", "pra"])
    label: str = Field(examples=["Points + rebounds + assists"])
    mean: float = Field(description="The projected number.")
    low: Optional[int] = Field(description="80% range (10th percentile); null before the league has enough misses.")
    high: Optional[int]
    variance: Optional[float] = Field(description=(
        "The count curve's spread: with the mean (a negative binomial, Poisson when not wider) it gives the chance "
        "of any line. Null before the league has enough past misses."))
    shrink: float = Field(description="A chance from the curve is pulled toward 50-50: 0.5 + shrink x (chance - 0.5).")
    season_average: Optional[float] = Field(description="This season before tip-off, every league.")
    last_games: list[float] = Field(description="His last 5 games, latest first.")
    versus: list[float] = Field(description="His games against this opponent this season, latest first.")
    everyone_mean: Optional[float] = Field(None, description=(
        "The projection if nobody was missing; null when the missing players don't move it."))
    without_opponent: Optional[float] = Field(None, description=(
        "The projection without the opponent's defence; null when it doesn't move it."))


class PlayerPicksRow(BaseModel):
    player: Named
    position: Optional[str]
    minutes: float = Field(description="Projected minutes.")
    games: int = Field(description="His games this season before tip-off, every league.")
    league_games: int = Field(description="His earlier games in this league (every season).")
    season_minutes: Optional[float]
    note: Optional[str] = Field(description="A warning: no games or few games this season.")
    markets: list[PlayerMarketLine]
    injury: Optional[str] = Field(None, description=(
        "His status on the latest injury report (per Basketnews), for a game not yet played: out, doubtful, "
        "questionable, probable, available or listed."))
    everyone_minutes: Optional[float] = Field(None, description=(
        "Projected minutes if nobody was missing; null when the missing players don't move them."))
    blowout_minutes: Optional[float] = Field(None, description=(
        "The minutes blowout risk takes off his projection (already out of `minutes`); null when none."))


class MissingPlayerResponse(BaseModel):
    player: Named
    status: Optional[str] = Field(description="His status on the latest injury report, if listed.")
    minutes: Optional[float] = Field(description="His projected minutes, when the model counts him.")
    handed_out: Optional[float] = Field(description=(
        "The minutes the model hands to his teammates: a share of his own (the backtest's), and fewer when he "
        "has missed games lately (his teammates' recent games already show it)."))
    note: Optional[str] = Field(description="Why nothing moves for him, when nothing does.")


class AllowedResponse(BaseModel):
    position: Literal["Guard", "Forward", "Center"]
    market: str
    label: str
    change: float = Field(description="% more (+) or fewer (-) than players of the position usually get.")


class OpponentAllowsResponse(BaseModel):
    games: int = Field(description="The opponent's games this season, every league.")
    items: list[AllowedResponse]


class BlowoutRisk(BaseModel):
    margin: float = Field(description="The team's expected margin by the team model (negative: it's expected to lose), "
                                      "before who's missing.")
    share: float = Field(description="The share of each player's minutes above 18 that comes off.")


class PlayerPicksTeam(BaseModel):
    team: Named
    players: list[PlayerPicksRow] = Field(description="Who played for the team this season, is still with it and "
                                                      "isn't missing, most projected minutes first.")
    missing: list[MissingPlayerResponse] = Field(default_factory=list, description=(
        "Who misses the game: the injury report's out, or the page's choice (`out`)."))
    opponent_allows: Optional[OpponentAllowsResponse] = Field(None, description=(
        "The defence this team's players face: what the opponent allows each position, next to what they "
        "usually get (null before it has played)."))
    blowout: Optional[BlowoutRisk] = Field(None, description=(
        "Blowout risk, when the team model expects a lopsided game; null when nothing moves."))


class PlayerPickResponse(BaseModel):
    player: Named
    side_key: Literal["home", "away"]
    market: str
    side: Literal["over", "under"]
    line: float = Field(description="The bookmaker's line.")
    text: str = Field(examples=["Cory Joseph: Over 3.5 rebounds + assists"])
    probability: float = Field(description="The model's chance, 0-1.")
    mean: float
    bookmaker: str
    price: float = Field(description="Decimal odds of that side.")
    book_probability: float = Field(description="The chance in the bookmaker's own prices, his margin taken out.")
    reasons: list[str]


class FarOffResponse(BaseModel):
    player: Named
    label: str = Field(examples=["points"])
    line: float
    bookmaker: str
    mean: float = Field(description="Our projection.")


class GamePlayerPicksResponse(BaseModel):
    competition: str
    season: str
    source_game_id: str
    start_time: str
    possessions: Optional[float] = Field(description="The team model's expected possessions (each team).")
    home: PlayerPicksTeam
    away: PlayerPicksTeam
    picks: list[PlayerPickResponse] = Field(description=(
        "Sides of the bookmakers' real lines that the model backs, strongest first; none without lines (always so "
        "on the public site). Suggestions, not value bets."))
    far_off: list[FarOffResponse] = Field(default_factory=list, description=(
        "No picks: the model is too far from the bookmaker's own chance to be trusted. One per player."))
    method: list[str]
    out_from: Literal["report", "page"] = Field("report", description=(
        "Who said who's missing: the latest injury report's out, or the `out` list sent with the request."))


class RoundInfo(BaseModel):
    key: str = Field(examples=["regular_season-20"], description="What `round` takes. For the NBA, the American date.")
    title: str = Field(examples=["Round 20"])
    start: str
    end: str
    games: int
    played: int


class RoundGameResponse(BaseModel):
    game: ScheduleGame
    projected_home: Optional[float] = Field(description="Projected points; null without earlier games to go on.")
    projected_away: Optional[float]
    home_wins: Optional[float] = Field(description="The home team's chance, 0-1.")
    stats: dict[str, tuple[float, float]] = Field(description="stat -> projected (home, away).")
    missing: list[str] = Field(description="Regulars counted as out (coming games only).")


class RoundPickResponse(BaseModel):
    source_game_id: str
    stat: str
    kind: Literal["win", "most", "over", "under"]
    who: Literal["total", "home", "away"]
    line: Optional[float] = Field(description="The model's own line, not a bookmaker's; null for win and most.")
    text: str = Field(examples=["Both teams under 20.5 3-pointers made"])
    probability: float
    mean: float = Field(description="The projected number; for win and most, by how many more.")
    usual: Optional[float] = Field(description="The league's average of the same number (overs and unders).")
    result: Optional[bool] = Field(description="Did it come in? Null before the game is played.")
    actual: Optional[str] = Field(description="What happened: '38-31' (home-away), or the number.")


class RoundRecord(BaseModel):
    rounds: int
    picks: int
    won: int
    expected: Optional[float] = Field(description="The chance the model gave them, on average.")


class StatChoice(BaseModel):
    key: str
    name: str


class RoundProjectionsResponse(BaseModel):
    competition: str
    season: str
    rounds: list[RoundInfo]
    round: RoundInfo
    stat: Optional[str]
    stats: list[StatChoice] = Field(description="What `stat` takes.")
    games: list[RoundGameResponse]
    matchups: list[RoundPickResponse] = Field(description="Who wins and who gets more of a stat, the surest first.")
    over_unders: list[RoundPickResponse] = Field(description=(
        "The boldest line with a chance of 75%, ordered by how far the projection is from the league's average."))
    record: dict[str, RoundRecord] = Field(description="How each list's picks did in the season's played rounds.")
    method: list[str]


class RoundPlayerPickResponse(BaseModel):
    source_game_id: str
    player: Named
    market: str
    side: Literal["over", "under"]
    line: float = Field(description="The bookmaker's line.")
    text: str
    bookmaker: str
    price: float
    probability: float
    book_probability: float
    mean: float
    result: Optional[Literal["won", "lost", "void"]] = Field(description="void: he didn't play. Null: not known yet.")
    actual: Optional[float]


class PlayerPicksRecord(BaseModel):
    picks: int
    won: int
    void: int
    expected: Optional[float]
    book_expected: Optional[float] = Field(description="The bookmakers' own chance, their margin taken out.")
    returned: float = Field(description="What 1 on each scored pick would have paid back in all.")


class RoundPlayerPicksResponse(BaseModel):
    available: bool = Field(description="False on the public site and for leagues without bookmakers' player lines.")
    picks: list[RoundPlayerPickResponse] = []
    priced: int = Field(0, description="The round's games with bookmakers' lines.")
    left_out: int = Field(0, description="Players without a pick: the model is too far from a bookmaker.")
    record: Optional[PlayerPicksRecord] = None


class ClearInjuriesResponse(BaseModel):
    removed: int
