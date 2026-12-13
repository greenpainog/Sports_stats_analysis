"""One game's player picks: each player's projected line, and the sides the stats lean to, with reasons.

    game_player_picks("euroleague", "E2026-165")

Joins analysis/player_projections (the numbers) with each player's season so far (the reasons).
The page checks a bookmaker's own line from the mean and spread given for each market. The picks
are the sides the model backs most against the player's season average (every league), near where
a bookmaker usually sets his line (player_projections.season_average_pick; its backtest is in
eval/backtest_player_projections.py, "the page's picks").

Suggestions, not predictions: the model doesn't yet know who is missing, the opponent's defence
or his games against them, so his games against this opponent are listed as a reason to weigh.
For a game not yet played, each player's status on the latest injury report (per Basketnews,
analysis/injuries.py) is shown, and a player listed out or doubtful gets no pick.
"""
import json
from dataclasses import dataclass, field
from pathlib import Path

from analysis.game_preview import _find_game
from analysis.injuries import team_injuries
from analysis.player_projections import (CHANCE_SHRINK, MARKET_NAMES, MARKETS, PICK_FROM, PICK_MARKETS,
                                         PICK_MIN_MOVE, game_player_projections, load_player_lines, market_value,
                                         season_average_pick)
from analysis.projections import _cached, _database_version, cached_models_before, load_all_games
from analysis.stat_query import COMPETITIONS, QueryError
from database.db import get_connection

BACKTEST = Path(__file__).resolve().parent.parent / "data" / "projections" / "player_backtest.json"
PICK_MIN_GAMES = 3  # his games this season (the backtest's rule)
NO_PICK_STATUSES = ("out", "doubtful")  # on the latest injury report
PICKS_PER_PLAYER = 2
PICKS_SHOWN = 12
LAST_GAMES = 5
SMALL_SAMPLE_GAMES = 3


@dataclass
class MarketLine:
    market: str
    label: str
    mean: float
    low: int | None  # 80% range (10th to 90th percentile)
    high: int | None
    variance: float | None  # the curve's spread, for checking a line (None: not enough past misses yet)
    shrink: float  # a chance is pulled toward 50-50 by this (CHANCE_SHRINK)
    season_average: float | None
    last_games: list  # his latest games first
    versus: list  # his games against this opponent this season, latest first


@dataclass
class PlayerRow:
    player_id: int
    name: str
    position: str | None
    minutes: float
    games: int  # his games this season before tip-off, every league
    league_games: int
    season_minutes: float | None
    note: str | None
    markets: list  # MarketLine
    injury: str | None = None  # his status on the latest injury report (games not yet played)


@dataclass
class Pick:
    player_id: int
    name: str
    side_key: str  # 'home' or 'away'
    market: str
    side: str  # 'over' or 'under'
    line: float
    text: str
    probability: float
    mean: float
    reasons: list = field(default_factory=list)


@dataclass
class GamePlayerPicks:
    competition: str
    season: str
    source_game_id: str
    start_time: str
    home_id: int
    away_id: int
    names: dict  # team id -> name
    possessions: float | None
    players: dict  # 'home'/'away' -> [PlayerRow]
    picks: list  # Pick
    method: list
    track_record: dict | None


@dataclass
class _Game:
    start_time: str
    competition: str
    opponent_id: int
    possessions: float
    minutes: float
    values: dict  # market -> value


def _season_games(player_ids, season, before):
    """{player_id: [_Game]} this season before `before`, every league, oldest first."""
    version = _database_version()
    games = _cached(("games", version), load_all_games)
    lines, _ = _cached(("player_lines", version), lambda: load_player_lines(games))
    wanted = set(player_ids)
    found = {player_id: [] for player_id in wanted}
    for competition, played in games.items():
        for game in played:
            if game.season != season or game.start_time >= before:
                continue
            for line in lines.get(game.game_id, ()):
                if line.player_id in wanted:
                    opponent = game.away_id if line.team_id == game.home_id else game.home_id
                    found[line.player_id].append(_Game(
                        game.start_time, competition, opponent, game.possessions, line.minutes,
                        {market: market_value(market, line.counts) for market in MARKETS}))
    for history in found.values():
        history.sort(key=lambda g: g.start_time)
    return found


def _average(values):
    return sum(values) / len(values) if values else None


def _number(value):
    return f"{value:g}" if float(value).is_integer() else f"{value:.1f}"


def _row(name, projection, history, opponent_id, injury=None):
    """A PlayerRow from his projection and this season's games."""
    recent = list(reversed(history[-LAST_GAMES:]))
    versus = [g for g in reversed(history) if g.opponent_id == opponent_id]
    markets = []
    for market in MARKETS:
        average = _average([g.values[market] for g in history])
        spread = projection.range(market)
        variance = projection.variances.get(market)
        markets.append(MarketLine(
            market, MARKET_NAMES[market], round(projection.means[market], 2), spread[0] if spread else None,
            spread[1] if spread else None, None if variance is None else round(variance, 4),
            CHANCE_SHRINK.get(market, 1.0), None if average is None else round(average, 2),
            [g.values[market] for g in recent], [g.values[market] for g in versus]))
    if not history:
        note = "No games this season yet: this leans on earlier seasons and the league average for his position."
    elif len(history) < SMALL_SAMPLE_GAMES:
        note = f"Only {len(history)} game{'s' if len(history) > 1 else ''} this season: a rough guess."
    else:
        note = None
    return PlayerRow(projection.player_id, name, projection.position, round(projection.minutes, 1), len(history),
                     projection.league_games, round(_average([g.minutes for g in history]), 1) if history else None,
                     note, markets, injury)


def _reasons(row, market_line, history, possessions, opponent_name):
    label = market_line.label.lower()
    low, high = market_line.low, market_line.high
    reasons = [f"Projection {market_line.mean:.1f} {label} in {row.minutes:.0f} minutes"
               + (f" (80% range {low} to {high})." if low is not None else ".")]
    recent = market_line.last_games
    reasons.append(f"This season {market_line.season_average:.1f} a game in {row.games} games (every league); "
                   f"last {len(recent)}, latest first: {', '.join(_number(v) for v in recent)}.")
    last_minutes = _average([g.minutes for g in history[-LAST_GAMES:]])
    reasons.append(f"Minutes: {row.minutes:.1f} projected; {last_minutes:.1f} a game in his last "
                   f"{min(LAST_GAMES, len(history))}, {row.season_minutes:.1f} this season.")
    played = sum(g.minutes for g in history)
    if played > 0 and row.minutes > 0:
        projected = market_line.mean / row.minutes * 36
        season = sum(g.values[market_line.market] for g in history) / played * 36
        if season > 0 and abs(projected / season - 1) >= 0.05:
            reasons.append(f"Per 36 minutes: {projected:.1f} projected, {season:.1f} this season (the model also "
                           f"weighs his earlier seasons and other leagues, and the league average for his position).")
    usual = _average([g.possessions for g in history])
    if possessions is not None and usual is not None and abs(possessions - usual) >= 2:
        pace = "faster" if possessions > usual else "slower"
        reasons.append(f"Pace: {possessions:.1f} possessions expected, {pace} than the {usual:.1f} of his games "
                       f"this season.")
    if market_line.versus:
        reasons.append(f"Against {opponent_name} this season: {', '.join(_number(v) for v in market_line.versus)} "
                       f"(not in the model yet: weigh it yourself).")
    if row.injury:
        reasons.append(f"On the latest injury report as {row.injury} (per Basketnews): a line is void if he "
                       f"doesn't play.")
    return reasons


def _picks(players, projections, histories, possessions, names, opponent):
    """The strongest leans: PICK_FROM or more, at most PICKS_PER_PLAYER per player, PICKS_SHOWN in all."""
    candidates = []
    for side, rows in players.items():
        for row in rows:
            if row.games < PICK_MIN_GAMES or row.injury in NO_PICK_STATUSES:
                continue
            history = histories[row.player_id]
            for m in row.markets:
                if m.market in PICK_MARKETS:
                    # The exact average (the row's is rounded for the page).
                    average = _average([g.values[m.market] for g in history])
                    found = season_average_pick(projections[row.player_id], m.market, average)
                    if found:
                        direction, line, chance = found
                        candidates.append((chance, side, row, m, direction, line))
    candidates.sort(key=lambda c: (-c[0], c[2].name, c[3].market))
    picks, per_player = [], {}
    for chance, side, row, m, direction, line in candidates:
        if per_player.get(row.player_id, 0) >= PICKS_PER_PLAYER:
            continue
        per_player[row.player_id] = per_player.get(row.player_id, 0) + 1
        text = f"{row.name}: {direction.title()} {line:g} {m.label.lower()}"
        picks.append(Pick(row.player_id, row.name, side, m.market, direction, line, text, round(chance, 3),
                          m.mean, _reasons(row, m, histories[row.player_id], possessions,
                                           names[opponent[side]])))
        if len(picks) == PICKS_SHOWN:
            break
    return picks


def _method(possessions):
    pace = (f"scaled to the {possessions:.1f} possessions the team model expects in this game"
            if possessions is not None else "at the usual pace of his games")
    return [
        "Minutes from his recent games: a game counts half after 4 of his games, and games in another league "
        "count 10% (rotations differ between leagues).",
        "Output per possession on the floor (shots, rebounds, assists and the rest) from a longer run of his "
        "games, mixed with the league average for his position.",
        f"Every counting stat is {pace}. Points = 2 x 2-pointers + 3 x 3-pointers + free throws; the combos are "
        "sums.",
        "The chance of each side of a line comes from a count curve fitted to the model's past misses in this "
        "league.",
        "Picks: a bookmaker's line usually sits near a player's season average (every league). A pick is the "
        f"side of the half point next to it where the projection moved at least {PICK_MIN_MOVE:g} of its spread "
        f"away from that average, and the model gives {PICK_FROM:.0%} or more. Players with {PICK_MIN_GAMES}+ "
        f"games this season and 15+ projected minutes, at most {PICKS_PER_PLAYER} per player; lines of 0.5 are "
        "left out (too obvious to price).",
        "Not in the model yet: who is missing, the opponent's defence and his games against them. A projection "
        "assumes he plays; bookmakers void a line when he doesn't. Before tip-off, players the latest injury "
        "report (per Basketnews) lists as out or doubtful get no pick.",
    ]


def _track_record(competition):
    """How the page's picks did in the league's newest season of the backtest, or None before it's run."""
    try:
        leagues = json.loads(BACKTEST.read_text(encoding="utf-8")).get("leagues", {})
    except (OSError, ValueError):
        return None
    seasons = leagues.get(competition)
    if not seasons:
        return None
    season = max(seasons)
    rule = seasons[season].get("page_picks")
    if not rule:
        return None
    return {"season": season, "player_games": seasons[season].get("player_games"), **rule}


def game_player_picks(competition, source_game_id):
    """The GamePlayerPicks, or None when the league has no game with that id.
    Raises QueryError when nothing earlier is known to project from."""
    if competition not in COMPETITIONS:
        raise QueryError(f"competition must be one of {', '.join(COMPETITIONS)}.")
    conn = get_connection()
    try:
        game = _find_game(conn, COMPETITIONS[competition], source_game_id)
        if game is None:
            return None
        names = dict(conn.execute("SELECT id, name FROM teams WHERE id IN (?, ?)",
                                  (game["home_id"], game["away_id"])).fetchall())
        # The latest report is about now: it says nothing about a game already played.
        injuries = {} if game["game_id"] else {
            i.player_id: i.status for tid in (game["home_id"], game["away_id"]) for i in team_injuries(conn, tid)}
    finally:
        conn.close()
    home_id, away_id, season, start = game["home_id"], game["away_id"], game["season"], game["start_time"]
    team = cached_models_before(start)[competition].project(competition, season, home_id, away_id, start_time=start)
    possessions = team.possessions if team is not None else None
    sides = game_player_projections(competition, season, home_id, away_id, start, possessions)
    if not sides["home"] and not sides["away"]:
        raise QueryError("No earlier games for either roster to project from.")
    ids = {"home": home_id, "away": away_id}
    opponent = {"home": away_id, "away": home_id}
    histories = _season_games([p.player_id for rows in sides.values() for _, p in rows], season, start)
    players = {side: [_row(name, p, histories[p.player_id], opponent[side], injuries.get(p.player_id))
                      for name, p in rows] for side, rows in sides.items()}
    projections = {p.player_id: p for rows in sides.values() for _, p in rows}
    return GamePlayerPicks(competition, season, source_game_id, start, home_id, away_id,
                           {ids["home"]: names.get(home_id, "Home"), ids["away"]: names.get(away_id, "Away")},
                           None if possessions is None else round(possessions, 1), players,
                           _picks(players, projections, histories, possessions, names, opponent),
                           _method(possessions),
                           _track_record(competition))
