"""One game's projection with its suggested lines, each with the stats behind it.

    game_projection("greek_league", "0105F623")

Joins analysis/projections (the numbers) and analysis/edges (the reasons). The
model sees only games that started before this one, so a played game shows what
the model would have said that day.
"""
import json
from dataclasses import dataclass, field
from pathlib import Path

from analysis.edges import PERIOD_STATS, SCORING, team_edges
from analysis.game_factors import game_factors
from analysis.game_preview import _find_game, _meetings
from analysis.odds import offers_for, price_lines
from analysis.projections import (CONFIDENCE, OBVIOUS, PERIOD_NAMES, SHORT_REST_HOURS, TOTAL_CORRECTION_GAMES, load_all_games, models_before,
                                  suggest)
from analysis.rankings import team_rankings
from analysis.stat_query import COMPETITIONS, QueryError
from database.db import get_connection

BACKTEST = Path(__file__).resolve().parent.parent / "data" / "projections" / "backtest.json"
KIND_ORDER = {"winner": 0, "handicap": 1, "total": 2, "team_total": 3}
LEAGUE_SHORT = {"euroleague": "Euroleague", "eurocup": "EuroCup", "greek_league": "GBL"}
MEETINGS_SHOWN = 4


@dataclass
class LineCheck:
    """A bookmaker's line: the model's chance for each side, and which side the stats favour."""

    kind: str  # 'handicap' (the home team's line) or 'total'
    line: float
    sides: list  # [(text, probability)]
    favoured: str


@dataclass
class Suggestion:
    period: str
    kind: str
    side: str
    line: float | None
    text: str
    probability: float
    mean: float
    low: float
    high: float
    reasons: list = field(default_factory=list)


@dataclass
class GameProjection:
    competition: str
    season: str
    source_game_id: str
    start_time: str
    home_id: int
    away_id: int
    names: dict
    projection: object  # analysis.projections.Projection
    suggestions: list
    edges: dict  # 'home'/'away' -> [Edge] (that team attacking)
    method: list
    track_record: dict | None  # the backtest's newest season for this league, if run
    context: list = field(default_factory=list)  # venue form, last games, rest, meetings, as sentences
    line_checks: list = field(default_factory=list)  # LineCheck for lines the caller gave
    offers: list = field(default_factory=list)  # (Offer, [PricedLine]) per bookmaker with stored odds
    factors: dict = field(default_factory=dict)  # 'home'/'away' -> sentences (analysis/game_factors.py)


def _method(projection):
    s = projection.settings
    return [
        "Ratings from each team's earlier games only: points scored and allowed per 100 possessions, "
        "and possessions per game.",
        f"Recent games count more (a game {s.half_life:g} games back counts half); last season's games count "
        f"{s.previous_season_weight:.0%} as much; {s.prior_games:g} games of league-average play are mixed in, "
        "so a few games can't swing it.",
        "Expected points = (own attack + the other team's defence - league average) x expected possessions, "
        f"plus the league's home edge ({projection.league.home_edge:.1f} per 100 possessions here).",
        (f"Form: the margin moves by {s.form_weight:g} x how far each team beat or missed the model's expectation "
         f"in its last {s.form_games} games (every league), {s.venue_weight:g} x the same over this season's games "
         f"at the same venue, and {s.rest_penalty:g} points after a game less than {SHORT_REST_HOURS} hours before "
         "(any league), the weights the backtest found best on older seasons."
         if s.form_weight or s.venue_weight or s.rest_penalty else
         "Form, home/away form, rest and meetings (every league) are shown as context but don't move the "
         "numbers: in the backtest, adding them made older seasons' margins slightly worse, because the "
         "ratings already weigh recent games more."),
        (f"Totals: the ratings lag when a league's scoring rises or falls, so {s.total_correction:.0%} of the "
         f"league's average total miss over its last {TOTAL_CORRECTION_GAMES} games is added "
         f"({projection.total_shift:+.1f} points here). In the backtest this evened out the 75% Overs and Unders."
         if s.total_correction else "Totals come from the ratings alone."),
        "Halves and quarters use the league's share of points in them.",
        f"Each line's chance comes from how far off the model was in the league's earlier games. Lines "
        f"are suggested at {CONFIDENCE:.0%} or more; favourites above {OBVIOUS:.0%} get no winner pick.",
    ]


def _track_record(competition):
    try:
        results = json.loads(BACKTEST.read_text(encoding="utf-8")).get(competition)
    except (OSError, ValueError):
        return None
    if not results or not results.get("seasons"):
        return None
    season = max(results["seasons"])
    return {"season": season, **results["seasons"][season]}


def _text(line, names):
    prefix = f"{PERIOD_NAMES[line.period]}: " if line.period != "game" else ""
    if line.kind == "total":
        return f"{prefix}{line.side.title()} {line.line:g} points"
    if line.kind == "team_total":
        team, direction = line.side.split("_")
        return f"{prefix}{names[team]} {direction} {line.line:g} points"
    if line.kind == "handicap":
        return f"{prefix}{names[line.side]} {line.line:+g}"
    return f"{prefix}{names[line.side]} to win"


def _rating_text(projection, side, names):
    me, them = (projection.home, projection.away) if side == "home" else (projection.away, projection.home)
    other = "away" if side == "home" else "home"
    small = " (small sample)" if me.games < 5 else ""
    return (f"{names[side]} scores {me.offence:.1f} per 100 possessions ({me.games} games this season{small}); "
            f"{names[other]} allows {them.defence:.1f}; league average {projection.league.rating:.1f}.")


def _game_text(g, team_names):
    result = "W" if g.margin > 0 else "L"
    where = {"home": "vs", "away": "at", "neutral": "vs"}[g.venue]
    league = LEAGUE_SHORT.get(g.competition, g.competition)
    return (f"{result} {'+' if g.margin > 0 else ''}{g.margin:.0f} {where} {team_names.get(g.opponent_id, '?')}"
            f"{f' ({league})' if league else ''}")


def _context(projection, names, team_names, meetings, home_id):
    """Sentences about form, venue form, rest and meetings, from every league's games."""
    lines = []
    for side in ("home", "away"):
        f = projection.form.get(side)
        if f is None:
            continue
        name = names[side]
        if f.venue_games:
            wins = sum(g.margin > 0 for g in f.venue_games)
            avg = sum(g.margin for g in f.venue_games) / len(f.venue_games)
            vs_model = sum(g.miss for g in f.venue_games) / len(f.venue_games)
            lines.append(f"{name} {'at home' if f.venue == 'home' else 'away' if f.venue == 'away' else 'on neutral courts'}"
                         f" this season (every league): {wins}-{len(f.venue_games) - wins}, average margin "
                         f"{avg:+.1f}, {vs_model:+.1f} a game against the model's expectation.")
        if f.recent:
            vs_model = sum(g.miss for g in f.recent) / len(f.recent)
            games = "; ".join(_game_text(g, team_names) for g in f.recent)
            lines.append(f"{name} last {len(f.recent)}: {games} ({vs_model:+.1f} a game against expectation).")
        if f.rest_hours is not None and f.rest_hours < SHORT_REST_HOURS:
            lines.append(f"{name} played {f.rest_hours / 24:.1f} days before this game (short rest).")
    if meetings:
        shown = meetings[:MEETINGS_SHOWN]
        parts = []
        for m in shown:
            home_name = team_names.get(m.home_team_id, "?")
            away_name = team_names.get(m.away_team_id, "?")
            parts.append(f"{m.start_time[:10]} {home_name} {m.home_score}-{m.away_score} {away_name}")
        margins = [abs(m.home_score - m.away_score) for m in shown]
        lines.append(f"Last {len(shown)} meetings (average gap {sum(margins) / len(margins):.1f}): " + "; ".join(parts) + ".")
    return lines


def check_line(projection, names, kind, line):
    """A bookmaker's line: kind 'handicap' with the HOME team's line (+6.5 = home gets 6.5), or 'total'."""
    if kind == "handicap":
        home = projection.probability("game", "handicap", "home", line)
        away = projection.probability("game", "handicap", "away", -line)
        if home is None:
            return None
        sides = [(f"{names['home']} {line:+g}", round(home, 3)), (f"{names['away']} {-line:+g}", round(away, 3))]
    else:
        over = projection.probability("game", "total", "over", line)
        if over is None:
            return None
        sides = [(f"Over {line:g}", round(over, 3)), (f"Under {line:g}", round(1 - over, 3))]
    best = max(sides, key=lambda x: x[1])
    return LineCheck(kind, line, sides, f"The stats favour {best[0]} ({best[1]:.0%}).")


def _form_reason(projection, names):
    parts = []
    for side in ("home", "away"):
        f = projection.form.get(side)
        if f is not None and abs(f.adjustment) >= 0.05:
            parts.append(f"{names[side]} {f.adjustment:+.1f}")
    if not parts:
        return None
    return (f"Form, venue form and rest move the margin: {', '.join(parts)} points "
            f"(ratings alone: {names['home']} {projection.base_margin:+.1f}).")


def _reasons(line, projection, edges, names):
    reasons = []
    period_stat = PERIOD_STATS.get(line.period)
    relevant = SCORING | ({period_stat} if period_stat else set())

    def picked(side, positive, count):
        found = [e for e in edges[side] if e.stat in relevant and (e.strength > 0) == positive]
        return [e.text for e in found[:count]]

    range_text = f"projection {line.mean:.1f} (80% range {line.low:.1f} to {line.high:.1f})"
    if line.kind == "team_total":
        team, direction = line.side.split("_")
        reasons.append(f"{names[team]} {range_text}.")
        reasons.append(_rating_text(projection, team, names))
        reasons += picked(team, direction == "over", 3)
    elif line.kind == "total":
        reasons.append(f"Total {range_text}.")
        reasons.append(f"Expected possessions {projection.possessions:.1f} (league {projection.league.possessions:.1f}"
                       f"; {names['home']} {projection.home.possessions:.1f}, {names['away']} "
                       f"{projection.away.possessions:.1f}).")
        for side in ("home", "away"):
            reasons += picked(side, line.side == "over", 2)
    else:  # winner or handicap
        side = line.side
        other = "away" if side == "home" else "home"
        reasons.append(f"{names[side]} margin {range_text}.")
        reasons.append(_rating_text(projection, side, names))
        reasons.append(_rating_text(projection, other, names))
        if not projection.neutral:
            reasons.append(f"Home edge in this league: {projection.league.home_edge:.1f} points per 100 possessions.")
        form = _form_reason(projection, names)
        if form:
            reasons.append(form)
        reasons += picked(side, True, 2) + picked(other, False, 2)
    if line.period != "game":
        share = projection.league.shares.get(line.period)
        if share:
            reasons.append(f"The league scores {share:.1%} of its points in the {PERIOD_NAMES[line.period]}.")
    return reasons


def game_projection(competition, source_game_id, confidence=CONFIDENCE, handicap=None, total=None):
    """The GameProjection, or None when the league has no game with that id.

    handicap: a bookmaker's line for the home team (+6.5 = the home team gets 6.5 points);
    total: a bookmaker's total. Each comes back as a LineCheck with both sides' chances.
    Raises QueryError when the model has no earlier games to go on.
    """
    if competition not in COMPETITIONS:
        raise QueryError(f"competition must be one of {', '.join(COMPETITIONS)}.")
    conn = get_connection()
    try:
        game = _find_game(conn, COMPETITIONS[competition], source_game_id)
        if game is None:
            return None
        rows = conn.execute("SELECT id, name FROM teams WHERE id IN (?, ?)", (game["home_id"], game["away_id"]))
        team_names = dict(rows.fetchall())
    finally:
        conn.close()
    home_id, away_id, season = game["home_id"], game["away_id"], game["season"]
    model = models_before(before=game["start_time"], games_by_competition=load_all_games())[competition]
    projection = model.project(competition, season, home_id, away_id, start_time=game["start_time"])
    if projection is None:
        raise QueryError("No earlier games in this league to project from.")
    names = {"home": team_names.get(home_id, "Home"), "away": team_names.get(away_id, "Away")}

    try:
        own = team_rankings(None, season=season, competition=competition, side="team")
        allowed = team_rankings(None, season=season, competition=competition, side="opponent")
        edges = {"home": team_edges(competition, season, home_id, away_id, own, allowed),
                 "away": team_edges(competition, season, away_id, home_id, own, allowed)}
    except QueryError:  # no games this season yet
        edges = {"home": [], "away": []}

    suggestions = []
    for line in suggest(projection, confidence):
        suggestions.append(Suggestion(line.period, line.kind, line.side, line.line, _text(line, names),
                                      round(line.probability, 3), round(line.mean, 1), round(line.low, 1),
                                      round(line.high, 1), _reasons(line, projection, edges, names)))
    order = {p: i for i, p in enumerate(("game", "first_half", "second_half", "q1", "q2", "q3", "q4"))}
    suggestions.sort(key=lambda s: (order[s.period], KIND_ORDER[s.kind], s.side))

    conn = get_connection()
    try:
        meetings = [m for m in _meetings(conn, home_id, away_id) if m.start_time < game["start_time"]]
        ids = {g.opponent_id for f in projection.form.values() for g in f.recent + f.venue_games}
        ids |= {home_id, away_id}
        all_names = dict(conn.execute(f"SELECT id, name FROM teams WHERE id IN ({','.join('?' * len(ids))})",
                                      sorted(ids)).fetchall())
    finally:
        conn.close()
    checks = [c for c in (check_line(projection, names, "handicap", handicap) if handicap is not None else None,
                          check_line(projection, names, "total", total) if total is not None else None) if c]
    return GameProjection(competition, season, source_game_id, game["start_time"], home_id, away_id,
                          {home_id: names["home"], away_id: names["away"]}, projection, suggestions, edges,
                          _method(projection), _track_record(competition),
                          _context(projection, names, all_names, meetings, home_id), checks,
                          [(offer, price_lines(projection, names, offer.prices, confidence))
                           for offer in offers_for(competition, source_game_id)],
                          {side: f.sentences for side, f in game_factors(
                              COMPETITIONS[competition], season, home_id, away_id, game["start_time"]).items()})
