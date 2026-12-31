"""HTTP API for stat questions.

Run locally from the project root:
    uvicorn api.main:app --reload
then open http://127.0.0.1:8000/docs for interactive documentation.
"""
import hashlib
import hmac
import logging
import os
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Security
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.security import APIKeyHeader
from openai import OpenAIError

from analysis.stat_query import (
    LEAGUE_PAGES,
    COUNTING_STATS,
    PERCENTAGE_STATS,
    RESULT_STATS,
    QueryError,
)
from api.service import (
    answer_ranking_for_question,
    asks_best_game,
    best_game_text,
    with_best_first,
    answer_spec,
    answer_spec_for_question,
    lineups_spec,
    ranking_in_own_league,
    matchup_spec,
    names_season,
    player_profile_spec,
    player_rankings_spec,
    rankings_spec,
    with_own_league,
)
from api.models import (
    AccountInfo,
    AccountRequest,
    AdminAccount,
    EmailRequest,
    PasswordRequest,
    PlanRequest,
    AgentRequest,
    AgentResponse,
    AgentStep,
    AskRequest,
    AskResponse,
    SessionResponse,
    SignInRequest,
    ClearInjuriesResponse,
    Injury,
    BoxPeriod,
    BoxPlayer,
    BoxScoreResponse,
    BoxTeam,
    ErrorResponse,
    GamesResponse,
    LeaguePage,
    LineupSpec,
    LineupsResponse,
    MatchupResponse,
    MatchupSpec,
    Named,
    PerformanceLine,
    QueryCompetition,
    PerformancesResponse,
    PlayerProfileResponse,
    PlayerProfileSpec,
    PlayerRankingSpec,
    PlayerRankingsResponse,
    QueryResponse,
    QuerySpec,
    RankingSpec,
    RankingsResponse,
    ReportOnlyInjury,
    ResolveResponse,
    ScheduleGame,
    ScheduleTeam,
    PlayerPicksRecord,
    RoundGameResponse,
    RoundInfo,
    RoundPickResponse,
    RoundPlayerPickResponse,
    RoundPlayerPicksResponse,
    RoundProjectionsResponse,
    RoundRecord,
    StatChoice,
    SeasonsResponse,
    StandingGroup,
    StandingRow,
    StandingsResponse,
    PlayerAverages,
    PlayerBio,
    PlayerGame,
    PlayerNextGame,
    PlayerPageResponse,
    PlayerSeason,
    GamePeriodLine,
    GamePreviewResponse,
    GameProjectionResponse,
    GamePlayerPicksResponse,
    PlayerOddsLine,
    PlayerOddsResponse,
    MissingPlayerResponse,
    AllowedResponse,
    OpponentAllowsResponse,
    BlowoutRisk,
    PlayerMarketLine,
    FarOffResponse, PlayerPickResponse,
    PlayerPicksRow,
    PlayerPicksTeam,
    LineCheckResponse,
    OddsPageRequest,
    OddsPageResponse,
    PricedLineResponse,
    ProjectionOffer,
    ProjectionMarket,
    MarketLineResponse,
    MarketBookmaker,
    MarketRecordResponse,
    MarketRecordRow,
    MarketTally,
    LineCheckSide,
    GameShot,
    PlayerGameResponse,
    PreviewLeader,
    PreviewMeeting,
    PreviewPlayer,
    PreviewTeam,
    ProjectedPeriod,
    ProjectionSuggestion,
    ProjectionMissing,
    ProjectionTeam,
    SeasonGameRow,
    StepUpLine,
    StepUpTeam,
    StepUpTeammate,
    StepUpView,
    TeamGameRow,
    VenueSplit,
    VenueSplits,
    TeamLeague,
    TeamPageResponse,
    TeamPlayer,
    TeamRecord,
    TeamSeason,
    TeamStatLine,
    TeamUpcomingGame,
    WithoutPlayerResponse,
)
from analysis.absences import without_player
from analysis.boxscore import box_score
from analysis.game_preview import _find_game, game_preview
from analysis.game_player_picks import game_player_picks
from analysis.game_projection import absence_shifts, game_projection
from analysis.player_projections import player_model_before
from analysis.projections import cached_models_before
from analysis.injuries import clear_team
from analysis.injury_report import source_name, team_report
from analysis.images import pictures
from analysis.performances import MAX_LIMIT, round_leaders, season_leaders
from analysis.players import player_page
from analysis.market_history import market_record
from analysis.market_lines import SOURCE
from analysis.odds import BOOKMAKER_NAMES, OddsError, store_page
from analysis.player_game import player_game
from analysis.player_odds import player_odds
from analysis.round_player_picks import round_player_picks
from analysis.round_projections import STAT_NAMES, current_round, league_rounds, round_projections
from analysis.round_projections import method as round_method
from analysis.teams import team_page
from analysis.schedule import games_between, season_games, season_names
from analysis.standings import standings as league_standings
from agent.conversations import conversation_store
from api import accounts
from agent.graph import build_graph, openai_llm, run as run_agent
from database.aliases import resolve_player, resolve_team
import database.db as db
from database.db import NBA, get_connection
from database.remote import download_backtests, download_database, download_nba
from ingestion import nba_injuries, propline
from llm.question_parser import OpenAILLM, loaded_seasons, parse_question

# The public site (Azure, where SPORTS_API_KEY is set): anyone may read, so every GET is open
# (the pages, the stats behind them, /health, /docs). Everything else needs the key: search
# (/ask and /agent call OpenAI, which costs money per question), the stat POST endpoints, and
# anything that writes (clearing injuries, odds). The key comes in an X-API-Key header (scripts, /docs:
# click "Authorize") or, in the browser, as the cookie POST /session sets after the owner types it
# once. Or the browser is signed in to an admin account (api/accounts.py): the owner's email and
# password. Accounts anyone can sign up for may search (/ask, /agent) while their plan's allowance
# lasts; each search adds its LLM tokens to it. Nothing else that isn't a read.
# Without SPORTS_API_KEY (on a PC) nothing is checked.
API_KEY_SETTING = "SPORTS_API_KEY"
READ_METHODS = {"GET", "HEAD"}
# Signing in and out check the key or the password themselves.
OPEN_PATHS = {"/session", "/account/sign-up", "/account/sign-in"}
SESSION_COOKIE = "greenstats_session"
SESSION_DAYS = 90
ACCOUNT_COOKIE = "greenstats_account"
SEARCH_PATHS = {"/ask", "/agent"}
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def _session_token(key):
    """What the sign-in cookie holds: derived from the key, so the key itself is never stored."""
    return hmac.new(key.encode(), b"greenstats browser session", hashlib.sha256).hexdigest()


def _signed_in(request, key, expected):
    # compare_digest takes the same time however much of the value matches (no timing hints).
    if key and secrets.compare_digest(key.encode(), expected.encode()):
        return True
    cookie = request.cookies.get(SESSION_COOKIE)
    return bool(cookie) and secrets.compare_digest(cookie.encode(), _session_token(expected).encode())


_account_store = None
_account_store_lock = threading.Lock()


def get_accounts():
    """Where accounts are kept (api/accounts.py), or None where they're switched off."""
    global _account_store
    with _account_store_lock:
        if _account_store is None:
            _account_store = accounts.account_store(
                os.environ.get(accounts.ACCOUNTS_URL_SETTING), public=bool(os.environ.get(API_KEY_SETTING))) or False
    return _account_store or None


def _account(request, store):
    """The account this browser is signed in to, or None."""
    token = request.cookies.get(ACCOUNT_COOKIE)
    if not token or store is None:
        return None
    return accounts.session_user(store, token)


def require_api_key(request: Request, key: str | None = Security(api_key_header),
                    store=Depends(get_accounts)):
    expected = os.environ.get(API_KEY_SETTING)
    if not expected or request.method in READ_METHODS or request.url.path in OPEN_PATHS:
        return
    if _signed_in(request, key, expected):
        return
    user = _account(request, store)
    if user and user["role"] == accounts.ADMIN:
        return
    if user and request.url.path in SEARCH_PATHS:
        try:
            accounts.check_allowance(user)
        except accounts.AccountError as error:
            raise HTTPException(status_code=error.status, detail=str(error)) from None
        request.state.charge_to = user["email"]  # the search adds its tokens to this account
        return
    if user:
        raise HTTPException(status_code=403, detail="Only the site owner can do that.")
    raise HTTPException(status_code=401, detail="This needs the site owner's key: sign in first.")


def _charge(request, store, tokens):
    """Count a search's tokens against the signed-in user's allowance (never fails the answer)."""
    email = getattr(request.state, "charge_to", None)
    if email and store is not None:
        try:
            accounts.charge(store, email, tokens)
        except Exception:  # noqa: BLE001 - the answer is already paid for; don't lose it
            logging.getLogger(__name__).warning("Could not count a search's tokens", exc_info=True)


def require_admin(request: Request, key: str | None = Security(api_key_header), store=Depends(get_accounts)):
    """The owner: the key (header or cookie), an admin account, or anyone on a PC without a key."""
    expected = os.environ.get(API_KEY_SETTING)
    if not expected or _signed_in(request, key, expected):
        return
    user = _account(request, store)
    if not (user and user["role"] == accounts.ADMIN):
        raise HTTPException(status_code=403, detail="Only the site owner can do that.")


@asynccontextmanager
async def lifespan(app):
    """Before the first request: on Azure, download the database and the backtests' results for the
    track records (see database/remote.py). Where the web app is served, also replay every game
    once in the background, so the first projection page after a restart doesn't wait for it
    (upcoming games all share that replay)."""
    with ThreadPoolExecutor() as pool:  # at the same time: a visitor may be waiting for the app to wake
        nba = pool.submit(download_nba)
        download_database()
        download_backtests()
        nba.result()
    if os.environ.get("SPORTS_FRONTEND_DIR"):
        threading.Thread(target=_warm_projections, daemon=True).start()
    yield


def _warm_projections():
    try:
        cached_models_before("9999")  # after every played game: what any upcoming game uses
        player_model_before("9999")  # ... and the player picks
        round_projections("euroleague")  # ... and the Projections tab
        if db.has_nba():
            cached_models_before("9999", NBA)
            player_model_before("9999", competition=NBA)
            round_projections(NBA)
    except Exception:  # noqa: BLE001 - only a head start; the page computes it itself if this fails
        pass


app = FastAPI(
    title="European basketball stats",
    description="Answers stat questions about Euroleague games from a structured QuerySpec.",
    version="0.1.0",
    lifespan=lifespan,
    dependencies=[Depends(require_api_key)],
)


class ApiPrefix:
    """/api/games -> /games: the web app calls the API under /api (as through the dev server's proxy),
    while scripts keep the short paths. Marks the request, so a missing API path answers 404, not the page."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and (scope["path"] == "/api" or scope["path"].startswith("/api/")):
            path = scope["path"][4:] or "/"
            scope = {**scope, "path": path, "raw_path": path.encode(), "state": {**scope.get("state", {}), "api": True}}
        await self.app(scope, receive, send)


app.add_middleware(ApiPrefix)
app.add_middleware(GZipMiddleware, minimum_size=2000)  # a season's games: 200 KB, 15 compressed


@app.exception_handler(QueryError)
def query_error_handler(request: Request, exc: QueryError):
    """A question that can't be answered as asked (unknown or ambiguous name, ...)."""
    body = ErrorResponse(
        detail=str(exc),
        candidates=[{"id": i, "name": n} for i, n in exc.candidates],
    )
    return JSONResponse(status_code=400, content=body.model_dump())


# --- This season by default -----------------------------------------------------
# A ranking call with no season and no time span means this season, the same rule
# as for questions sent to /ask. Send ?all_seasons=true to rank over every loaded
# season. The spec models themselves keep "no season = all seasons": /ask and the
# agent fill in the season themselves and rely on that for "career"/"all-time".
ALL_SEASONS = Query(False, description="Rank over every loaded season. Otherwise a request "
                                       "with no season, seasons or last_n means this season.")


def this_season_by_default(spec, all_seasons: bool):
    """The spec with season set to the competition's latest loaded season, unless it sets its own span."""
    if all_seasons or spec.season or getattr(spec, "seasons", None) or spec.last_n:
        return spec
    seasons = loaded_seasons(LEAGUE_PAGES[spec.competition])
    return spec.model_copy(update={"season": seasons[-1]}) if seasons else spec


@app.get("/health")
def health():
    """The app is up, and the date of each competition's newest game (is the data current?)."""
    connection = get_connection()
    try:
        rows = connection.execute(
            """SELECT c.name, MAX(g.start_time) FROM games g
               JOIN seasons s ON s.id = g.season_id
               JOIN competitions c ON c.id = s.competition_id
               GROUP BY c.name ORDER BY c.name""").fetchall()
    finally:
        connection.close()
    return {"status": "ok", "latest_games": {name: start[:10] for name, start in rows if start}}


def _session_response(request, store, user=None):
    expected = os.environ.get(API_KEY_SETTING)
    user = user or _account(request, store)
    account = AccountInfo(**accounts.public_user(user)) if user else None
    signed_in = (not expected or _signed_in(request, None, expected)
                 or bool(user and user["role"] == accounts.ADMIN))
    return SessionResponse(public=bool(expected), signed_in=signed_in, accounts=store is not None, account=account,
                           nba=db.has_nba())


@app.get("/session", response_model=SessionResponse)
def session(request: Request, store=Depends(get_accounts)):
    """What this browser may do: on the public site, search and imports need the owner's key or
    the owner's (admin) account."""
    return _session_response(request, store)


@app.post("/session", response_model=SessionResponse, responses={401: {"model": ErrorResponse}})
def sign_in(body: SignInRequest, request: Request, response: Response):
    """The owner types the key once; the browser then keeps a cookie its scripts can't read."""
    expected = os.environ.get(API_KEY_SETTING)
    if not expected:
        return SessionResponse(public=False, signed_in=True)
    if not secrets.compare_digest(body.key.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="That's not the key.")
    response.set_cookie(SESSION_COOKIE, _session_token(expected), max_age=SESSION_DAYS * 86400, httponly=True,
                        secure=request.url.scheme == "https", samesite="strict", path="/")
    return SessionResponse(public=True, signed_in=True)


@app.delete("/session", response_model=SessionResponse)
def sign_out(request: Request, response: Response, store=Depends(get_accounts)):
    """Signs this browser out of the owner's key and of its account."""
    if store is not None:
        accounts.end_session(store, request.cookies.get(ACCOUNT_COOKIE))
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(ACCOUNT_COOKIE, path="/")
    public = bool(os.environ.get(API_KEY_SETTING))
    return SessionResponse(public=public, signed_in=not public, accounts=store is not None)


def _client_address(request):
    # Behind Azure's front door the last X-Forwarded-For entry is the address it saw (earlier
    # entries come from the client and can be made up).
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


def _account_signed_in(request, response, store, user):
    token = accounts.start_session(store, user["email"])
    response.set_cookie(ACCOUNT_COOKIE, token, max_age=accounts.SESSION_DAYS * 86400, httponly=True,
                        secure=request.url.scheme == "https", samesite="strict", path="/")
    return _session_response(request, store, user)


def _accounts_on(store):
    if store is None:
        raise HTTPException(status_code=503, detail="Accounts aren't switched on yet.")


ACCOUNT_ERRORS = {code: {"model": ErrorResponse} for code in (400, 401, 409, 429, 503)}


@app.post("/account/sign-up", response_model=SessionResponse, responses=ACCOUNT_ERRORS)
def account_sign_up(body: AccountRequest, request: Request, response: Response, store=Depends(get_accounts)):
    """A new account (role user) with an email and a password of at least 10 characters; signs the
    browser in. The password is stored only as a scrypt hash."""
    _accounts_on(store)
    if not accounts.SIGN_UP_LIMIT.allow(_client_address(request)):
        raise HTTPException(status_code=429, detail="Too many new accounts from here: try again later.")
    try:
        user = accounts.sign_up(store, body.email, body.password)
    except accounts.AccountError as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from None
    return _account_signed_in(request, response, store, user)


# --- The admin page: every account, its plan and use; new password; delete ----------------
# GETs are open to everyone on the public site, so these check for the owner themselves.

ADMIN_ERRORS = {code: {"model": ErrorResponse} for code in (400, 403, 404, 503)}


def _admin_call(store, action, *args):
    _accounts_on(store)
    try:
        return action(store, *args)
    except accounts.AccountError as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from None


@app.get("/admin/accounts", response_model=list[AdminAccount], responses=ADMIN_ERRORS,
         dependencies=[Depends(require_admin)])
def admin_accounts(store=Depends(get_accounts)):
    """Every account, oldest first: role, plan and this period's use (never a password hash)."""
    return _admin_call(store, accounts.list_accounts)


@app.post("/admin/accounts/plan", response_model=list[AdminAccount], responses=ADMIN_ERRORS,
          dependencies=[Depends(require_admin)])
def admin_set_plan(body: PlanRequest, store=Depends(get_accounts)):
    """A user's allowance: tokens per week or per month."""
    _admin_call(store, accounts.set_plan, body.email, body.period, body.tokens)
    return accounts.list_accounts(store)


@app.post("/admin/accounts/password", response_model=list[AdminAccount], responses=ADMIN_ERRORS,
          dependencies=[Depends(require_admin)])
def admin_set_password(body: PasswordRequest, store=Depends(get_accounts)):
    """A new password for an account (there's no reset by email): tell its owner yourself."""
    _admin_call(store, accounts.set_password, body.email, body.password)
    return accounts.list_accounts(store)


@app.post("/admin/accounts/delete", response_model=list[AdminAccount], responses=ADMIN_ERRORS,
          dependencies=[Depends(require_admin)])
def admin_delete(body: EmailRequest, store=Depends(get_accounts)):
    """Delete an account (e.g. when its owner asks)."""
    _admin_call(store, accounts.delete_account, body.email)
    return accounts.list_accounts(store)


@app.post("/account/sign-in", response_model=SessionResponse, responses=ACCOUNT_ERRORS)
def account_sign_in(body: AccountRequest, request: Request, response: Response, store=Depends(get_accounts)):
    """Signs the browser in to an account. After 5 wrong passwords in a row the account waits 15 minutes."""
    _accounts_on(store)
    if not accounts.SIGN_IN_LIMIT.allow(_client_address(request)):
        raise HTTPException(status_code=429, detail="Too many tries from here: try again in 15 minutes.")
    try:
        user = accounts.sign_in(store, body.email, body.password)
    except accounts.AccountError as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from None
    return _account_signed_in(request, response, store, user)


@app.get("/stats")
def list_stats():
    """The stat names a QuerySpec may use."""
    return {
        "counting": list(COUNTING_STATS),
        "percentages": list(PERCENTAGE_STATS),
        "results": list(RESULT_STATS),
    }


@app.get("/resolve/{kind}", response_model=ResolveResponse)
def resolve(kind: Literal["team", "player"], name: str = Query(min_length=1)):
    """Look up a messy team or player name, e.g. /resolve/team?name=Real."""
    result = (resolve_team if kind == "team" else resolve_player)(name)
    return ResolveResponse(
        query=result.query,
        status=result.status,
        method=result.method,
        candidates=[{"id": i, "name": n} for i, n in result.candidates],
    )


@app.post(
    "/query",
    response_model=QueryResponse,
    responses={400: {"model": ErrorResponse, "description": "Unknown or ambiguous name"}},
)
def run_query(spec: QuerySpec):
    """Answer one QuerySpec: the matching games plus a summary per stat (and per side, with compare)."""
    return answer_spec(spec)


@app.post("/rankings", response_model=RankingsResponse)
def rankings(spec: RankingSpec, all_seasons: bool = ALL_SEASONS):
    """Every team's value and rank for each stat, e.g. free throws made per game.

    No season means this season (?all_seasons=true for every season).
    """
    return rankings_spec(this_season_by_default(spec, all_seasons))


@app.post(
    "/matchup",
    response_model=MatchupResponse,
    responses={400: {"model": ErrorResponse, "description": "Unknown or ambiguous team, or no games"}},
)
def team_matchup(spec: MatchupSpec, all_seasons: bool = ALL_SEASONS):
    """Two teams side by side with their league rank for every stat, e.g. before they play each other."""
    return matchup_spec(this_season_by_default(spec, all_seasons))


@app.post("/player-rankings", response_model=PlayerRankingsResponse)
def rank_players(spec: PlayerRankingSpec, all_seasons: bool = ALL_SEASONS):
    """Every qualified player's value and rank for each stat: traditional, advanced, scoring and misc."""
    return player_rankings_spec(this_season_by_default(spec, all_seasons))


@app.post(
    "/player-profile",
    response_model=PlayerProfileResponse,
    responses={400: {"model": ErrorResponse, "description": "Unknown or ambiguous player, or no games"}},
)
def profile(spec: PlayerProfileSpec, all_seasons: bool = ALL_SEASONS):
    """One player's value and league rank in every stat."""
    return player_profile_spec(this_season_by_default(spec, all_seasons))


@app.post(
    "/lineups",
    response_model=LineupsResponse,
    responses={400: {"model": ErrorResponse, "description": "Unknown or ambiguous team or player"}},
)
def lineups(spec: LineupSpec, all_seasons: bool = ALL_SEASONS):
    """A team's duos, trios or 5-man lineups ranked by plus-minus per 40 minutes together (or another sort).

    No minimum-minutes cutoff: every group that shared the floor is listed. Groups with
    enough minutes together (40 for duos down to 10 for 5-man lineups) are ranked first,
    and groups under 40 minutes together are flagged small_sample.
    """
    return lineups_spec(this_season_by_default(spec, all_seasons))


@app.get(
    "/games",
    response_model=GamesResponse,
    responses={400: {"model": ErrorResponse, "description": "Bad range or competition"}},
)
def games(
    start: str | None = Query(None, description="From this moment (ISO 8601, e.g. 2026-12-01T00:00:00Z)."),
    end: str | None = Query(None, description="Up to this moment, not included. At most 62 days after start."),
    competition: LeaguePage | None = Query(None, description="One league; leave out for all of them."),
    season: str | None = Query(None, pattern=r"^(\d{4}-\d{2}|latest)$",
                               description="Instead of start and end: a league's whole season, e.g. 2011-12, or "
                                           "'latest'."),
):
    """Played and scheduled games in a time range (the scores calendar) or of one league's season (its page).

    Played games have their final score; scheduled ones their arena and whether
    the tip-off time is confirmed yet. There are no live scores.
    """
    if season is not None:
        if competition is None or start is not None or end is not None:
            raise QueryError("A season needs a competition, and no start or end.")
        season, found = season_games(competition, None if season == "latest" else season)
    elif start is None or end is None:
        raise QueryError("Give start and end, or a competition and a season.")
    else:
        found = games_between(start, end, competition)
    images = pictures(team_ids=[i for g in found for i in (g.home_team_id, g.away_team_id)])
    return GamesResponse(start=start, end=end, season=season, competition=competition, games=[
        _schedule_game(g, images) for g in found])


def _schedule_game(g, images):
    return ScheduleGame(**{k: v for k, v in vars(g).items() if not k.startswith(("home_team", "away_team"))},
                        home=ScheduleTeam(id=g.home_team_id, name=g.home_team, image=images.team(g.home_team_id)),
                        away=ScheduleTeam(id=g.away_team_id, name=g.away_team, image=images.team(g.away_team_id)))


@app.get("/seasons", response_model=SeasonsResponse)
def seasons(competition: LeaguePage = Query(description="Which league.")):
    """A league's seasons, newest first."""
    names, latest = season_names(competition)
    return SeasonsResponse(competition=competition, seasons=names, latest=latest)


@app.get(
    "/games/{game_id}/boxscore",
    response_model=BoxScoreResponse,
    responses={404: {"model": ErrorResponse, "description": "No played game with that id"}},
)
def boxscore(game_id: int):
    """A played game's box score: score by quarter, coaches, referees and every player's line.

    game_id is the `game_id` that GET /games gives for final games. Greek league games
    have no quarter scores, starters or staff in the source, so those parts are empty.
    """
    found = box_score(game_id)
    if found is None:
        raise HTTPException(status_code=404, detail=f"No played game with id {game_id}.")
    sides = (found.home, found.away)
    images = pictures(team_ids=[s.team_id for s in sides], player_ids=[p.player_id for s in sides for p in s.players])

    def team(side):
        return BoxTeam(team=Named(id=side.team_id, name=side.team, image=images.team(side.team_id)),
                       score=side.score, coach=side.coach, totals=side.totals, advanced=side.advanced, players=[
                           BoxPlayer(player=Named(id=p.player_id, name=p.player, image=images.player(p.player_id)),
                                     started=p.started, stats=p.stats)
                           for p in side.players])

    return BoxScoreResponse(
        game_id=found.game_id, source_game_id=found.source_game_id, competition=found.competition,
        season=found.season, phase=found.phase, round_number=found.round_number, start_time=found.start_time,
        neutral_venue=found.neutral_venue, home=team(found.home), away=team(found.away), referees=found.referees,
        periods=[BoxPeriod(period=period, home=home, away=away) for period, home, away in found.periods])

@app.get(
    "/performances",
    response_model=PerformancesResponse,
    responses={404: {"model": ErrorResponse, "description": "No games loaded for the league"}},
)
def performances(
    competition: LeaguePage = Query(description="Which league."),
    limit: int = Query(5, ge=1, le=MAX_LIMIT, description="Players per list."),
    scope: Literal["round", "season"] = Query("round", description="The latest round, or a whole season."),
    season: str | None = Query(None, pattern=r"^\d{4}-\d{2}$",
                               description="With scope=season: e.g. 2011-12; the newest if left out."),
):
    """The latest round's (or a season's) best single-game lines: points, PIR (NBA: efficiency), rebounds
    and assists.

    The latest round is the round of the league's newest loaded game, so while a
    round is being played it is that round, partly played (games_played of
    games_in_round).
    """
    if season is not None and scope != "season":
        raise QueryError("A season needs scope=season.")
    found = season_leaders(competition, season, limit) if scope == "season" else round_leaders(competition, limit)
    if found is None:
        raise HTTPException(status_code=404, detail=f"No {competition} games are loaded.")
    shown = [line for stat_lines in found.leaders.values() for line in stat_lines]
    images = pictures(team_ids=[i for line in shown for i in (line.team_id, line.opponent_id)],
                      player_ids=[line.player_id for line in shown])
    return PerformancesResponse(
        **{k: v for k, v in vars(found).items() if k != "leaders"},
        leaders={stat: [PerformanceLine(
            game_id=line.game_id, start_time=line.start_time, home=line.home, stats=line.stats,
            team_score=line.team_score, opponent_score=line.opponent_score,
            player=Named(id=line.player_id, name=line.player, image=images.player(line.player_id)),
            team=Named(id=line.team_id, name=line.team, image=images.team(line.team_id)),
            opponent=Named(id=line.opponent_id, name=line.opponent, image=images.team(line.opponent_id)))
            for line in lines]
            for stat, lines in found.leaders.items()})


@app.get(
    "/standings",
    response_model=StandingsResponse,
    responses={404: {"model": ErrorResponse, "description": "No regular-season results for that season"}},
)
def standings(
    competition: LeaguePage = Query(description="Which league."),
    season: str | None = Query(None, pattern=r"^\d{4}-\d{2}$", description="e.g. 2025-26; this season if left out."),
):
    """The regular-season table: one per group in the EuroCup, one per conference in the NBA.

    Ranked by wins (Greek league: league points), then the official-style tiebreakers:
    head-to-head once the tied teams have met home and away, then point difference
    and points scored, without overtime points. The NBA goes by win percentage and its own tiebreakers.
    """
    found = league_standings(competition, season)
    if found is None:
        raise HTTPException(status_code=404, detail=f"No {competition} regular-season results"
                                                    f"{f' for {season}' if season else ''}.")
    images = pictures(team_ids=[row.team_id for group in found.groups for row in group.teams])
    return StandingsResponse(competition=found.competition, season=found.season, games=found.games,
                             groups=[_standing_group(group, images) for group in found.groups])


def _standing_row(row, images):
    return StandingRow(
        rank=row.rank, team=Named(id=row.team_id, name=row.team, image=images.team(row.team_id)),
        played=row.played, wins=row.wins, losses=row.losses, win_pct=row.win_pct, league_points=row.league_points,
        games_behind=row.games_behind, conference_wins=row.conference_wins, conference_losses=row.conference_losses,
        points_for=row.points_for, points_against=row.points_against, point_diff=row.point_diff,
        home_wins=row.home_wins, home_losses=row.home_losses, away_wins=row.away_wins,
        away_losses=row.away_losses, last_games=row.last_games, streak=row.streak)


def _standing_group(group, images):
    return StandingGroup(name=group.name, teams=[_standing_row(row, images) for row in group.teams])


@app.get(
    "/teams/{team_id}",
    response_model=TeamPageResponse,
    responses={404: {"model": ErrorResponse, "description": "No team with that id"},
               400: {"model": ErrorResponse, "description": "Unknown competition"}},
)
def team(
    team_id: int,
    competition: LeaguePage | None = Query(
        None, description="Which league's page; its main league if left out (the Euroleague when it plays there)."),
    season: str | None = Query(None, pattern=r"^\d{4}-\d{2}$",
                               description="e.g. 2025-26; its latest season in that league if left out."),
):
    """One team's page in one league and season.

    Record, standings, played games with the running record, upcoming games, per-game stats with
    league ranks (1 = best) and what opponents did, everyone who played for it with averages and
    bio, and its loaded seasons in that league.
    """
    found = team_page(team_id, competition, season)
    if found is None:
        raise HTTPException(status_code=404, detail=f"No team with id {team_id}.")
    names = found.team_names
    images = pictures(team_ids=list(names) or [team_id], player_ids=[p.player_id for p in found.players])

    def named(tid):
        return Named(id=tid, name=names.get(tid, found.name if tid == team_id else "?"), image=images.team(tid))

    return TeamPageResponse(
        team=named(team_id), competition=found.competition, season=found.season,
        leagues=[TeamLeague(competition=c, games=n) for c, n in found.leagues], seasons=found.seasons,
        record=TeamRecord(wins=found.wins, losses=found.losses, home_wins=found.home[0], home_losses=found.home[1],
                          away_wins=found.away[0], away_losses=found.away[1]),
        standing=_standing_row(found.standing, images) if found.standing else None,
        standings=_standing_group(found.standings, images) if found.standings else None,
        games=[TeamGameRow(**{k: v for k, v in vars(g).items() if k != "opponent_id"}, opponent=named(g.opponent_id))
               for g in found.games],
        upcoming=[TeamUpcomingGame(**{k: v for k, v in vars(u).items() if k != "opponent_id"},
                                   opponent=named(u.opponent_id)) for u in found.upcoming],
        team_count=found.team_count, stats=[TeamStatLine(**vars(s)) for s in found.stats],
        players=[TeamPlayer(player=Named(id=p.player_id, name=p.name, image=images.player(p.player_id)),
                            bio=PlayerBio(**p.bio), averages=PlayerAverages(**vars(p.averages)))
                 for p in found.players],
        history=[TeamSeason(**vars(h)) for h in found.history])


@app.get(
    "/teams/{team_id}/without/{player_id}",
    response_model=WithoutPlayerResponse,
    responses={404: {"model": ErrorResponse, "description": "No team or player with that id"},
               400: {"model": ErrorResponse, "description": "He never played for that team, or not that season"}},
)
def team_without(
    team_id: int,
    player_id: int,
    season: str | None = Query(None, pattern=r"^\d{4}-\d{2}$",
                               description="A season he played for the team, e.g. 2025-26; his latest if left out."),
    competition: QueryCompetition = Query(
        "all", description="Which league's games count; every league by default."),
):
    """Who steps up when this player is out: each teammate with him and without him.

    `missed`: the team's games he didn't play (every league, from the box scores), each teammate's
    per-game numbers in them next to the games both played. `on_floor`: the games he played, split by
    whether he was on the floor (play-by-play: not the Greek league), each teammate's numbers
    per 40 minutes on the floor. Shot share is the teammate's part of the team's field-goal attempts
    in that time. Small samples are flagged, never left out. A missed game says nothing about injuries.
    """
    try:
        found = without_player(team_id, player_id, season, competition)
    except QueryError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if found is None:
        raise HTTPException(status_code=404, detail=f"No team {team_id} or player {player_id}.")
    views = (found.missed, found.on_floor)
    images = pictures(team_ids=[team_id], player_ids=[player_id, *{t.player_id for v in views for t in v.teammates}])

    def line(value):
        return None if value is None else StepUpLine(**vars(value))

    def view(value):
        return StepUpView(
            games=value.games, note=value.note,
            team_with=StepUpTeam(**vars(value.team_with)) if value.team_with else None,
            team_without=StepUpTeam(**vars(value.team_without)) if value.team_without else None,
            teammates=[StepUpTeammate(player=Named(id=t.player_id, name=t.name, image=images.player(t.player_id)),
                                      position=t.position, with_him=line(t.with_him),
                                      without_him=line(t.without_him), small_sample=t.small_sample)
                       for t in value.teammates])

    return WithoutPlayerResponse(
        team=Named(id=team_id, name=found.team_name, image=images.team(team_id)),
        player=Named(id=player_id, name=found.player_name, image=images.player(player_id)),
        season=found.season, competition=found.competition, seasons=found.seasons, leagues=found.leagues,
        absent=line(found.absent), missed=view(found.missed), on_floor=view(found.on_floor))

# A reader's own changes to the injury report (kept in their browser, frontend/src/lib/myinjuries.js): sent with
# each request and never stored, so nobody changes the report for anyone else.
ADDED = Query(None, max_length=500, pattern=r"^[0-9,]*$", examples=["44"], description=(
    "Your own additions to the injury report: the ids of players to count as out, comma-separated."))
REMOVED = Query(None, max_length=500, pattern=r"^[0-9,]*$", description=(
    "Players to take off the injury report: they count as playing. Comma-separated ids."))


def _player_lines(competition, source_game_id):
    """The bookmakers' saved lines on a game's players; None on the public site, where they stay out of everything."""
    if os.environ.get(API_KEY_SETTING) or competition not in propline.SPORTS:
        return None
    return player_odds(competition, source_game_id)


def _ids(text):
    """[82, 1043] from "82,1043"."""
    return [int(part) for part in (text or "").split(",") if part]


@app.get(
    "/previews/{competition}/{source_game_id}/projection",
    response_model=GameProjectionResponse,
    responses={404: {"model": ErrorResponse, "description": "No game with that id in that league"},
               400: {"model": ErrorResponse, "description": "No earlier games to project from"}},
)
def projection(competition: LeaguePage, source_game_id: str,
               handicap: Optional[float] = Query(None, ge=-60, le=60, description=(
                   "A bookmaker's handicap for the HOME team, e.g. 6.5 when the away team is -6.5.")),
               total: Optional[float] = Query(None, ge=50, le=300, description="A bookmaker's total points line."),
               out: Optional[str] = Query(None, max_length=500, pattern=r"^[0-9,]*$", examples=["82,1043"], description=(
                   "\"What if he's out\": the ids of the players missing the game, comma-separated (empty: nobody). "
                   "Default: those the latest injury report lists as out.")),
               add: Optional[str] = ADDED, remove: Optional[str] = REMOVED):
    """One game's projection, as suggestions: each team's points, the total, the margin and lines.

    Made from the games before tip-off only. Every suggested line is the boldest one the model
    gives 75% or more, with the stats behind it; `method` says how, and `track_record` how the
    model did in the league's newest season (run `python -m eval.backtest_projections` to fill it).
    With `handicap` and/or `total` (a bookmaker's lines), `line_checks` gives each side's chance.
    A missing top scorer takes points off his team and adds some to the opponent (`missing`, `absence_points`).
    """
    absent = None if out is None else _ids(out)
    _fresh_injuries(competition, source_game_id)
    try:
        found = game_projection(competition, source_game_id, handicap=handicap, total=total, out=absent,
                                added=_ids(add), removed=_ids(remove), odds=_player_lines(competition, source_game_id))
    except QueryError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if found is None:
        raise HTTPException(status_code=404, detail=f"No {competition} game with id {source_game_id}.")
    p = found.projection
    images = pictures(team_ids=[found.home_id, found.away_id],
                      player_ids=[m.player_id for rows in found.missing.values() for m in rows])
    shifts = absence_shifts(p)

    def team(side, rating):
        tid = found.home_id if side == "home" else found.away_id
        return ProjectionTeam(team=Named(id=tid, name=found.names[tid], image=images.team(tid)),
                              offence=round(rating.offence, 1), defence=round(rating.defence, 1),
                              possessions=round(rating.possessions, 1), games=rating.games,
                              edges=[e.text for e in found.edges[side]],
                              missing=[ProjectionMissing(player=Named(id=m.player_id, name=m.name,
                                                                      image=images.player(m.player_id)),
                                                         status=m.status, points=m.points, presence=m.presence,
                                                         value=m.value, note=m.note, own=m.own,
                                                         opponent=m.opponent)
                                       for m in found.missing.get(side, [])],
                              absence_points=round(shifts[side], 1))

    def sd(value):
        return None if value is None else round(value, 1)

    periods = [ProjectedPeriod(period=period, home=round(p.means[(period, "home")], 1),
                               away=round(p.means[(period, "away")], 1), total=round(p.means[(period, "total")], 1),
                               margin=round(p.means[(period, "margin")], 1), team_sd=sd(p.sds[(period, "home")]),
                               total_sd=sd(p.sds[(period, "total")]), margin_sd=sd(p.sds[(period, "margin")]))
               for period in p.periods()]
    return GameProjectionResponse(
        competition=competition, season=found.season, source_game_id=source_game_id, start_time=found.start_time,
        home=team("home", p.home), away=team("away", p.away), possessions=round(p.possessions, 1), periods=periods,
        suggestions=[ProjectionSuggestion(**vars(s)) for s in found.suggestions],
        line_checks=[LineCheckResponse(kind=c.kind, line=c.line, favoured=c.favoured,
                                       sides=[LineCheckSide(text=t, probability=p) for t, p in c.sides])
                     for c in found.line_checks],
        offers=[ProjectionOffer(bookmaker=BOOKMAKER_NAMES.get(o.bookmaker, o.bookmaker), fetched_at=o.fetched_at,
                                source_url=o.source_url, lines=[PricedLineResponse(**vars(line)) for line in lines])
                for o, lines in found.offers],
        factors=found.factors, context=found.context, method=found.method, track_record=found.track_record,
        out_from=found.out_from, market=_market_response(found.market, competition))


def _market_response(market, competition):
    if market is None:
        return None
    lines, consensus, bookmakers = market
    record = market_record(competition)
    return ProjectionMarket(
        source=SOURCE, fetched_at=lines.fetched_at, updated_at=lines.updated_at, books=lines.books,
        lines=[MarketLineResponse(**vars(line), books=books) for line, books in consensus],
        bookmakers=[MarketBookmaker(bookmaker=name, lines=[PricedLineResponse(**vars(p)) for p in priced])
                    for name, priced in bookmakers],
        record=record and MarketRecordResponse(
            season=record.season, games=record.games, replayed=record.replayed,
            markets=[MarketRecordRow(kind=kind, **{name: MarketTally(**vars(t)) for name, t in tallies.items()})
                     for kind, tallies in record.markets.items()]))


@app.get(
    "/previews/{competition}/{source_game_id}/players",
    response_model=GamePlayerPicksResponse,
    responses={404: {"model": ErrorResponse, "description": "No game with that id in that league"},
               400: {"model": ErrorResponse, "description": "No earlier games to project from"}},
)
def player_picks(competition: LeaguePage, source_game_id: str,
                 out: Optional[str] = Query(None, max_length=500, pattern=r"^[0-9,]*$", examples=["82,1043"], description=(
                     "\"What if he's out\": the ids of the players missing the game, comma-separated (empty: nobody). "
                     "Default: those the latest injury report lists as out.")),
                 add: Optional[str] = ADDED, remove: Optional[str] = REMOVED):
    """Both rosters' projected lines for one game, and the sides of the bookmakers' lines the model backs.

    Made from the games before tip-off only. Each market comes with its mean and spread, so the page can give
    both sides' chances for any bookmaker's line. The picks are judged at the lines saved by `/player-odds` (call it
    first): without a bookmaker's line there is no pick, so the public site has none. A missing regular's minutes and output go to the teammates
    who play; each row keeps what he'd get if everyone played. Each player's output is scaled by what the
    opponent allows his position (`opponent_allows`); each market keeps its number without it.
    """
    absent = None if out is None else _ids(out)
    _fresh_injuries(competition, source_game_id)
    try:
        found = game_player_picks(competition, source_game_id, absent, _ids(add), _ids(remove),
                                  _player_lines(competition, source_game_id))
    except QueryError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if found is None:
        raise HTTPException(status_code=404, detail=f"No {competition} game with id {source_game_id}.")
    player_ids = [row.player_id for rows in found.players.values() for row in rows] + \
        [m.player_id for rows in found.missing.values() for m in rows]
    images = pictures(team_ids=[found.home_id, found.away_id], player_ids=player_ids)

    def named(player_id, name):
        return Named(id=player_id, name=name, image=images.player(player_id))

    def side(key):
        tid = found.home_id if key == "home" else found.away_id
        return PlayerPicksTeam(
            team=Named(id=tid, name=found.names[tid], image=images.team(tid)),
            players=[PlayerPicksRow(player=named(r.player_id, r.name), position=r.position, minutes=r.minutes,
                                    games=r.games, league_games=r.league_games, season_minutes=r.season_minutes,
                                    note=r.note, markets=[PlayerMarketLine(**vars(m)) for m in r.markets],
                                    injury=r.injury, everyone_minutes=r.everyone_minutes,
                                    blowout_minutes=r.blowout_minutes)
                     for r in found.players[key]],
            missing=[MissingPlayerResponse(player=named(m.player_id, m.name), status=m.status, minutes=m.minutes,
                                           handed_out=m.handed_out, note=m.note)
                     for m in found.missing.get(key, [])],
            opponent_allows=None if not found.allows.get(key) else OpponentAllowsResponse(
                games=found.allows[key]["games"],
                items=[AllowedResponse(**vars(a)) for a in found.allows[key]["items"]]),
            blowout=None if not found.blowout.get(key) else BlowoutRisk(**found.blowout[key]))

    return GamePlayerPicksResponse(
        competition=competition, season=found.season, source_game_id=source_game_id, start_time=found.start_time,
        possessions=found.possessions, home=side("home"), away=side("away"),
        picks=[PlayerPickResponse(player=named(p.player_id, p.name), side_key=p.side_key, market=p.market,
                                  side=p.side, line=p.line, text=p.text, probability=p.probability, mean=p.mean,
                                  bookmaker=p.bookmaker, price=p.price, book_probability=p.book_probability,
                                  reasons=p.reasons) for p in found.picks],
        far_off=[FarOffResponse(player=named(f.player_id, f.name), label=f.label, line=f.line, bookmaker=f.bookmaker,
                                mean=f.mean) for f in found.far_off],
        method=found.method, out_from=found.out_from)


def _first_to_come(competition, round_key):
    """The first game of a round (None: the current one) that hasn't started, or None."""
    _season, rounds = league_rounds(competition)
    if not rounds:
        return None
    key = round_key or current_round(rounds).key
    return next((g.source_game_id for r, games in rounds if r.key == key for g in games if g.status == "scheduled"), None)


def _no_round(competition):
    return HTTPException(status_code=404, detail=f"No such round of the {competition} season, or no games.")


ROUND = Query(None, alias="round", max_length=40, examples=["regular_season-20"], description=(
    "The round's key (see `rounds`); default: the one being played or coming next."))


@app.get("/rounds/{competition}/projections", response_model=RoundProjectionsResponse,
         responses={404: {"model": ErrorResponse, "description": "No such round"}})
def league_round_projections(competition: LeaguePage, round_key: Optional[str] = ROUND,
                             stat: Optional[str] = Query(None, max_length=30, examples=["rebounds"], description=(
                                 "Picks on one stat alone (see `stats`).")),
                             add: Optional[str] = ADDED, remove: Optional[str] = REMOVED):
    """A round's games projected, and its team picks, best first: who wins, who gets more of each stat, and the
    overs and unders. The lines are the model's own, not a bookmaker's. A played round shows what came in."""
    coming = _first_to_come(competition, round_key)
    if coming:
        _fresh_injuries(competition, coming)
    found = round_projections(competition, round_key, _ids(add), _ids(remove), _player_lines, stat)
    if found is None:
        raise _no_round(competition)
    images = pictures(team_ids=[tid for g in found.games for tid in (g.game.home_team_id, g.game.away_team_id)])

    def one(value):
        return None if value is None else round(value, 1)

    def listed(picks):
        return [RoundPickResponse(
            source_game_id=p.source_game_id, stat=p.pick.stat, kind=p.pick.kind, who=p.pick.who, line=p.pick.line,
            text=p.text, probability=round(p.pick.probability, 3), mean=one(p.pick.mean), usual=one(p.pick.usual),
            result=p.result, actual=p.actual) for p in picks]

    return RoundProjectionsResponse(
        competition=competition, season=found.season, rounds=[RoundInfo(**vars(r)) for r in found.rounds],
        round=RoundInfo(**vars(found.round)), stat=stat or None,
        stats=[StatChoice(key=key, name=name) for key, name in STAT_NAMES.items()],
        games=[RoundGameResponse(
            game=_schedule_game(g.game, images), projected_home=one(g.home), projected_away=one(g.away),
            home_wins=None if g.home_wins is None else round(g.home_wins, 3),
            stats={key: (one(h), one(a)) for key, (h, a) in g.stats.items()}, missing=g.missing) for g in found.games],
        matchups=listed(found.matchups), over_unders=listed(found.over_unders),
        record={name: RoundRecord(**r) for name, r in found.record.items()}, method=round_method())


@app.get("/rounds/{competition}/player-picks", response_model=RoundPlayerPicksResponse,
         responses={404: {"model": ErrorResponse, "description": "No such round"}})
def league_round_player_picks(competition: LeaguePage, round_key: Optional[str] = ROUND, add: Optional[str] = ADDED,
                              remove: Optional[str] = REMOVED):
    """A round's player picks at the bookmakers' real lines, best first (Euroleague and NBA, on the user's PC only).

    Reads new lines when there are games to come (at most once in 15 minutes per league). The picks made before
    tip-off are kept, and scored once their games are played."""
    if os.environ.get(API_KEY_SETTING) or competition not in propline.SPORTS:
        return RoundPlayerPicksResponse(available=False)
    coming = _first_to_come(competition, round_key)
    if coming:
        propline.refresh(competition)
        _fresh_injuries(competition, coming)
    found = round_player_picks(competition, round_key, _ids(add), _ids(remove))
    if found is None:
        raise _no_round(competition)
    images = pictures(player_ids=[p.player_id for p in found.picks])
    return RoundPlayerPicksResponse(
        available=True, priced=found.priced, left_out=found.left_out, record=PlayerPicksRecord(**found.record),
        picks=[RoundPlayerPickResponse(
            source_game_id=p.source_game_id, player=Named(id=p.player_id, name=p.name, image=images.player(p.player_id)),
            market=p.market, side=p.side, line=p.line, text=p.text, bookmaker=p.bookmaker, price=p.price,
            probability=p.probability, book_probability=p.book_probability, mean=p.mean, result=p.result,
            actual=p.actual) for p in found.picks])


@app.get("/previews/{competition}/{source_game_id}/player-odds", response_model=PlayerOddsResponse)
def game_player_odds(competition: LeaguePage, source_game_id: str):
    """Bookmakers' lines on the game's players, fetched when asked for (Euroleague and NBA, on the user's PC only).

    One request brings the whole league's coming games, and a league is asked at most once in 15 minutes: until
    then, and once the game has started, these are the saved lines. On the public site (SPORTS_API_KEY set)
    nothing is fetched or shown: the lines are for the user alone.
    """
    if os.environ.get(API_KEY_SETTING) or competition not in propline.SPORTS:
        return PlayerOddsResponse(available=False)
    status = propline.refresh(competition) if _to_come(competition, source_game_id) else "closed"
    found = player_odds(competition, source_game_id)
    return PlayerOddsResponse(available=status != "no key" or bool(found.lines), status=status,
                              fetched_at=found.fetched_at, lines=[PlayerOddsLine(**line) for line in found.lines])


@app.post("/odds/page", response_model=OddsPageResponse,
          responses={400: {"model": ErrorResponse, "description": "Not a bookmaker's page, or no game of ours fits"},
                     403: {"model": ErrorResponse, "description": "On Azure: odds are kept on the user's PC only"}})
def store_odds_page(request: OddsPageRequest):
    """A bookmaker's game page, sent by the "Odds to GreenStats" bookmark from the user's own browser.

    The app never fetches a bookmaker. The page is saved as it came under data/raw/odds/, then (once
    that bookmaker has a reader) its odds are matched to our game by the two team names and the date
    and kept in data/odds/odds.db, which is never uploaded. They then appear in the game's projection
    (`offers`), each price next to the model's chance. Refused on Azure (where SPORTS_API_KEY is set).
    """
    if os.environ.get(API_KEY_SETTING):
        raise HTTPException(status_code=403, detail="Odds are kept on your PC only: use the app on your PC.")
    try:
        result = store_page(request.url, request.text)
    except OddsError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    offer = result.offer
    return OddsPageResponse(status=result.status, message=result.message, bookmaker=result.bookmaker,
                            competition=offer.competition if offer else None,
                            source_game_id=offer.source_game_id if offer else None,
                            prices=len(offer.prices) if offer else 0)


@app.get(
    "/previews/{competition}/{source_game_id}",
    response_model=GamePreviewResponse,
    responses={404: {"model": ErrorResponse, "description": "No game with that id in that league"}},
)
def preview(competition: LeaguePage, source_game_id: str):
    """One game's preview: both teams side by side.

    The game is found by its league and the league's own id (`source_game_id` in GET /games).
    Each team: record, last 10, streak, standing, every game this season in any league, stats with
    league ranks (all games, home games, away games), season leaders, and its roster with this season's averages and each player's games against the other
    team. Plus the table and every loaded meeting between them.
    """
    _fresh_injuries(competition, source_game_id)
    found = game_preview(competition, source_game_id)
    if found is None:
        raise HTTPException(status_code=404, detail=f"No {competition} game with id {source_game_id}.")
    names = found.team_names
    sides = (found.home, found.away)
    images = pictures(team_ids=list(names), player_ids=[p.player_id for s in sides for p in s.players])

    def named(tid):
        return Named(id=tid, name=names.get(tid, "?"), image=images.team(tid))

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = get_connection(competition)
    try:
        report = {s.team_id: team_report(conn, s.team_id, now) for s in sides}
    finally:
        conn.close()

    def team(side):
        lines = report[side.team_id]
        details = {line.player_id: line for line in lines if line.player_id is not None}
        return PreviewTeam(
            team=named(side.team_id),
            record=TeamRecord(wins=side.wins, losses=side.losses, home_wins=side.home[0], home_losses=side.home[1],
                              away_wins=side.away[0], away_losses=side.away[1]),
            last_10_wins=side.last_10[0], last_10_losses=side.last_10[1], streak=side.streak,
            standing=_standing_row(side.standing, images) if side.standing else None,
            season_games=[SeasonGameRow(**{k: v for k, v in vars(g).items() if k != "opponent_id"},
                                        opponent=named(g.opponent_id)) for g in side.season_games],
            stats=[TeamStatLine(**vars(s)) for s in side.stats],
            venue_stats=VenueSplits(**{
                venue: VenueSplit(games=side.venue_games.get(venue, 0),
                                  stats=[TeamStatLine(**vars(s)) for s in side.venue_stats.get(venue, [])])
                for venue in ("home", "away")}),
            leaders=[PreviewLeader(stat=l.stat, value=l.value, games=l.games,
                                   player=Named(id=l.player_id, name=l.name, image=images.player(l.player_id)))
                     for l in side.leaders],
            players=[PreviewPlayer(player=Named(id=p.player_id, name=p.name, image=images.player(p.player_id)),
                                   bio=PlayerBio(**p.bio), averages=PlayerAverages(**vars(p.averages)),
                                   versus=PlayerAverages(**vars(p.versus)) if p.versus else None)
                     for p in side.players],
            injuries=[_injury(i, images, details.get(i.player_id)) for i in side.injuries],
            report_only=[ReportOnlyInjury(name=line.name, position=line.position, status=line.status,
                                          status_text=line.status_text, round=line.round, comment=line.comment,
                                          new=line.new)
                         for line in lines if line.player_id is None])

    return GamePreviewResponse(
        competition=found.competition, season=found.season, source_game_id=found.source_game_id,
        game_id=found.game_id, status=found.status, start_time=found.start_time,
        time_confirmed=found.time_confirmed, round_number=found.round_number, phase=found.phase,
        arena=found.arena, home_score=found.home_score, away_score=found.away_score,
        home=team(found.home), away=team(found.away),
        standings=[_standing_group(g, images) for g in found.standings], team_count=found.team_count,
        head_to_head=[PreviewMeeting(game_id=m.game_id, start_time=m.start_time, competition=m.competition,
                                     season=m.season, home=named(m.home_team_id), away=named(m.away_team_id),
                                     home_score=m.home_score, away_score=m.away_score)
                      for m in found.head_to_head])


def _to_come(competition, source_game_id):
    """Whether the game is one of ours and hasn't started: only then is anything asked of another service."""
    if competition == NBA and not db.has_nba():
        return False
    conn = get_connection(competition)
    try:
        game = _find_game(conn, LEAGUE_PAGES[competition], source_game_id)
    finally:
        conn.close()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return bool(game and not game["game_id"] and (game["start_time"] or "") > now)


def _fresh_injuries(competition, source_game_id):
    """The NBA's injury report, asked for when a coming game is opened and the stored one is old. The other
    leagues' comes from a file (ingestion/injury_report.py)."""
    if competition == NBA and _to_come(competition, source_game_id):
        nba_injuries.refresh()


def _injury(found, images=None, line=None):
    """One stored injury; line: his analysis.injury_report.ReportLine, for the report's own details."""
    image = images.player(found.player_id) if images else None
    details = {}
    if line is not None:
        details = dict(position=line.position, status_text=line.status_text, round=line.round,
                       comment=line.comment, new=line.new)
    return Injury(player=Named(id=found.player_id, name=found.name, image=image), team_id=found.team_id,
                  status=found.status, note=found.note, reported_at=found.reported_at,
                  source=source_name(found.source), source_url=found.source_url, **details)


@app.delete("/injuries/teams/{team_id}", response_model=ClearInjuriesResponse)
def clear_injuries(team_id: int):
    """Forget one team's stored injuries."""
    return ClearInjuriesResponse(removed=clear_team(team_id))


@app.get(
    "/games/{game_id}/players/{player_id}",
    response_model=PlayerGameResponse,
    responses={404: {"model": ErrorResponse, "description": "The player didn't play in that game"}},
)
def game_player(game_id: int, player_id: int):
    """One player's game, for the box score popup: his line, a line per quarter, and his shots.

    Quarter lines are counted from the play-by-play and shots come from the shot list,
    so a Greek league game has only the box score line.
    """
    found = player_game(game_id, player_id)
    if found is None:
        raise HTTPException(status_code=404, detail=f"Player {player_id} didn't play in game {game_id}.")
    images = pictures(team_ids=[found.team_id, found.opponent_id], player_ids=[player_id])
    return PlayerGameResponse(
        game_id=game_id, competition=found.competition, season=found.season, start_time=found.start_time,
        player=Named(id=player_id, name=found.player, image=images.player(player_id)),
        team=Named(id=found.team_id, name=found.team, image=images.team(found.team_id)),
        opponent=Named(id=found.opponent_id, name=found.opponent, image=images.team(found.opponent_id)),
        venue=found.venue, team_score=found.team_score, opponent_score=found.opponent_score, started=found.started,
        stats=found.stats, periods=[GamePeriodLine(period=p, stats=line) for p, line in found.periods],
        shots=[GameShot(**vars(s)) for s in found.shots])


@app.get(
    "/players/{player_id}",
    response_model=PlayerPageResponse,
    responses={404: {"model": ErrorResponse, "description": "No player with that id"}},
)
def player(
    player_id: int,
    season: str | None = Query(None, pattern=r"^\d{4}-\d{2}$",
                               description="The game log's season, e.g. 2025-26; his latest season if left out."),
):
    """One player's page: bio, averages per league and season, career (loaded seasons), game log, next game.

    player_id is the id in box scores and other answers (`player.id`). A player in two
    leagues gets a row per league; the game log mixes them, newest first.
    """
    found = player_page(player_id, season)
    if found is None:
        raise HTTPException(status_code=404, detail=f"No player with id {player_id}.")
    teams = found.team_names
    images = pictures(team_ids=list(teams), player_ids=[player_id])

    def team(team_id):
        return Named(id=team_id, name=teams.get(team_id, "?"), image=images.team(team_id))

    def season_row(row):
        return PlayerSeason(competition=row.competition, season=row.season, phase=row.phase, teams=[team(t) for t in row.teams],
                            averages=PlayerAverages(**vars(row.averages)))

    upcoming = found.next_game
    return PlayerPageResponse(
        player=Named(id=player_id, name=found.name, image=images.player(player_id)),
        team=team(found.team_id) if found.team_id is not None else None,
        bio=PlayerBio(**vars(found.bio)), season=found.season,
        seasons=[season_row(r) for r in found.seasons], career=[season_row(r) for r in found.career],
        games=[PlayerGame(**{k: v for k, v in vars(g).items() if k not in ("team_id", "opponent_id")},
                          team=team(g.team_id), opponent=team(g.opponent_id)) for g in found.games],
        next_game=None if upcoming is None else PlayerNextGame(
            competition=upcoming.competition, start_time=upcoming.start_time,
            time_confirmed=upcoming.time_confirmed, venue=upcoming.venue, opponent=team(upcoming.opponent_id),
            versus=None if upcoming.versus is None else PlayerAverages(**vars(upcoming.versus)),
            source_game_id=upcoming.source_game_id)
    )


@lru_cache
def get_llm():
    """The LLM used by /ask. Tests replace it via app.dependency_overrides."""
    return OpenAILLM()


@app.post("/ask", response_model=AskResponse, responses={503: {"model": AskResponse}})
def ask(request: AskRequest, http_request: Request, llm=Depends(get_llm), store=Depends(get_accounts)):
    """Answer a plain-language question.

    The LLM turns the question into a QuerySpec (or, for "who leads" and "where
    does X rank" questions, a ranking request); it is validated and run exactly
    like POST /query or the ranking endpoints. The LLM never writes SQL.
    """
    question = request.question
    parsed = parse_question(question, llm=llm)
    if parsed.status != "error":  # the LLM answered: its tokens count against a user's allowance
        _charge(http_request, store, getattr(llm, "tokens", 0))
    if parsed.status == "error":
        body = AskResponse(question=question, status="error",
                           message="The question service is unavailable right now. Try POST /query instead.")
        return JSONResponse(status_code=503, content=body.model_dump())
    if parsed.status in ("unanswerable", "invalid"):
        return AskResponse(question=question, status=parsed.status, message=parsed.reason)

    if parsed.ranking is not None:
        ranking = parsed.ranking
        if ranking.kind == "player_rankings" and asks_best_game(question):
            # The best single games of the league: the agent has a tool for them (best_games).
            return AskResponse(question=question, status="unanswerable", message=(
                "A ranking compares averages and totals, not single games."))
        ranking = replace(ranking, spec=with_best_first(ranking.kind, ranking.spec, question))
        league_error = None
        try:  # no league named: the league the teams or the player play in
            ranking = replace(ranking, spec=ranking_in_own_league(ranking.kind, ranking.spec, ranking.focus_team))
        except QueryError as exc:
            league_error = exc
        spec = {**ranking.spec.model_dump(exclude_none=True), **({"team": ranking.focus_team}
                                                                if ranking.focus_team else {})}
        try:
            if league_error:
                raise league_error
            answer = answer_ranking_for_question(ranking, names_season(question))
        except QueryError as exc:
            return AskResponse(
                question=question, status="needs_clarification", message=str(exc),
                ranking_kind=ranking.kind, ranking_spec=spec,
                candidates=[{"id": i, "name": n} for i, n in exc.candidates],
            )
        return AskResponse(question=question, status="answered", message=answer.text,
                           ranking_kind=ranking.kind, ranking_spec=spec, ranking_result=answer.result,
                           **_fallback_fields(answer))

    spec = with_own_league(parsed.spec)  # no league named: the player's or team's own league
    try:
        answer = answer_spec_for_question(spec, names_season(question))
    except QueryError as exc:
        return AskResponse(
            question=question, status="needs_clarification", message=str(exc), spec=spec,
            candidates=[{"id": i, "name": n} for i, n in exc.candidates],
        )
    headline = best_game_text(question, spec if answer.fallback != "previous_season" else
                              spec.model_copy(update={"season": answer.previous}), answer.result)
    return AskResponse(question=question, status="answered", headline=headline,
                       message=f"{headline}\n{answer.text}" if headline else answer.text,
                       spec=spec, result=answer.result, **_fallback_fields(answer))


def _fallback_fields(answer):
    """The AskResponse fields that say whether last season stood in for, or was added to, this one."""
    if answer.fallback is None:
        return {}
    return {"season_fallback": answer.fallback, "fallback_season": answer.previous,
            "previous_season_result": answer.previous_result}


def _without_nulls(value):
    """The LLM fills every optional field with null; leave those out of the steps shown."""
    if isinstance(value, dict):
        return {k: _without_nulls(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_without_nulls(v) for v in value]
    return value


@lru_cache(maxsize=1)
def _agent_for(today):
    return build_graph(openai_llm(), today=today)


@lru_cache(maxsize=1)
def get_conversations():
    """Every /agent conversation, by conversation_id (agent/conversations.py): in Blob Storage
    on Azure, so follow-ups survive restarts; in memory on a PC. Tests replace it."""
    return conversation_store()


def get_agent():
    """The agent graph used by /agent. Tests replace it via app.dependency_overrides.

    It is built once per day: the system prompt says what today is, and
    building the graph each request would redo that work for nothing.
    """
    return _agent_for(date.today())


@app.post("/agent", response_model=AgentResponse, responses={503: {"model": AgentResponse}})
def agent(request: AgentRequest, http_request: Request, graph=Depends(get_agent),
          conversations=Depends(get_conversations), store=Depends(get_accounts)):
    """Answer a question that may need several lookups (multi-step agent).

    The LLM plans tool calls (the same validated queries as the other
    endpoints, never SQL), reads each result and calls more until it can
    answer: at most 6 calls. Every number in the answer is checked against the
    tool results before it is returned; `steps` shows each call and result.
    Slower than /ask (several LLM calls), so use /ask for one-lookup questions.
    Send the returned conversation_id with the next question for a follow-up.
    """
    conversation_id = request.conversation_id or uuid4().hex
    try:
        result = run_agent(graph, request.question, conversation_id, store=conversations)
    except OpenAIError as exc:  # network, rate limit, bad key: the LLM's fault, not the question's
        body = AgentResponse(question=request.question, conversation_id=conversation_id, status="error",
                             answer=f"The agent's LLM is unavailable right now ({type(exc).__name__}). Try /ask.")
        return JSONResponse(status_code=503, content=body.model_dump())
    _charge(http_request, store, result.tokens)
    return AgentResponse(
        question=request.question, conversation_id=conversation_id, status="answered", answer=result.answer, check=result.check,
        steps=[AgentStep(tool=name, args=_without_nulls(args), result=text, data=data)
               for name, args, text, data in result.steps],
    )


# --- The web app (GreenStats) ---------------------------------------------------
# In the Docker image the built Vue app sits in SPORTS_FRONTEND_DIR. Any GET that no API route
# answered gets its file, or index.html for the app's own pages (/scores, /player/12, ...).
# Registered last, so the API routes always win. Without the folder (on a PC: npm run dev), nothing.
def add_web_app(target, folder):
    """Serve the built web app in `folder` from `target` (call after every API route)."""
    root = Path(folder).resolve()

    @target.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def web_app(path: str, request: Request):
        if request.scope.get("state", {}).get("api"):
            raise HTTPException(status_code=404, detail="Not Found")
        file = (root / path).resolve()
        if path and file.is_file() and file.is_relative_to(root):
            # Vite names built files by content (index-3f9a.js): they never change, cache them for a year.
            cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
            return FileResponse(file, headers={"Cache-Control": cache})
        return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})


FRONTEND_DIR = os.environ.get("SPORTS_FRONTEND_DIR")
if FRONTEND_DIR and (Path(FRONTEND_DIR) / "index.html").is_file():
    add_web_app(app, FRONTEND_DIR)
