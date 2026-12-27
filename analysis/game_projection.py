"""One game's projection with its suggested lines, each with the stats behind it.

    game_projection("greek_league", "0105F623")

Joins analysis/projections (the numbers) and analysis/edges (the reasons). The
model sees only games that started before this one, so a played game shows what
the model would have said that day.

Who's missing: as on the Player picks (analysis/game_player_picks.who_is_missing),
the latest injury report's "out" for a game not yet played, or the page's "what if
he's out". The player model says how much each one counts (his projected points
and presence), and analysis/projections.with_absences moves the scores.
"""
import json
from dataclasses import dataclass, field
from pathlib import Path

from analysis.edges import PERIOD_STATS, SCORING, team_edges
from analysis.game_factors import game_factors
from analysis.game_player_picks import MY_CHANGE, who_is_missing
from analysis.game_preview import _find_game, _meetings, league_loaded
from analysis.injury_report import report_name
from analysis.market_lines import market_lines_for
from analysis.odds import offers_for, price_lines
from analysis.player_projections import REGULAR_MINUTES, game_player_projections
from analysis.projections import (CONFIDENCE, PERIOD_NAMES, TOTAL_CORRECTION_GAMES, absence_value,
                                  cached_models_before, suggest, with_absences)
from analysis.rankings import team_rankings
from analysis.stat_query import LEAGUE_PAGES, QueryError
from database.db import NBA, get_connection

BACKTEST = Path(__file__).resolve().parent.parent / "data" / "projections" / "backtest.json"
NBA_BACKTEST = BACKTEST.with_name("backtest_nba.json")
KIND_ORDER = {"winner": 0, "handicap": 1, "total": 2, "team_total": 3}
LEAGUE_SHORT = {"euroleague": "Euroleague", "eurocup": "EuroCup", "greek_league": "GBL", NBA: "NBA"}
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
class Missing:
    """A player missing the game, and what the team projection makes of him."""

    player_id: int
    name: str
    status: str | None  # on the latest injury report
    points: float | None  # his projected points if he played (None: the model doesn't count him)
    presence: float | None  # the share of the team's recent games here he played
    value: float  # his points above absence_from x his presence: what moves the scores (0: nothing)
    note: str | None  # why nothing moves for him
    own: float = 0.0  # points his absence adds to his team's score (0 or less)
    opponent: float = 0.0  # ... and to the opponent's (0 or more)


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
    missing: dict = field(default_factory=dict)  # 'home'/'away' -> [Missing]
    out_from: str = "report"  # who said who's missing: 'report' (the injury report) or 'page' ("what if")
    market: object = None  # (MarketLines, consensus [(PricedLine, books)], [(bookmaker, [PricedLine])]) or None


def _method(projection):
    s = projection.settings
    return [
        "Ratings from each team's earlier games only: points scored and allowed per 100 possessions, "
        "and possessions per game.",
        f"Recent games count more (a game {s.half_life:g} games back counts half); last season's games count "
        f"{s.previous_season_weight:.0%} as much"
        + (f" at first and fade out over a team's first {s.previous_season_until:g} games of this season"
           if s.previous_season_until else "") +
        f"; {s.prior_games:g} games of league-average play are mixed in, "
        "so a few games can't swing it.",
        "Expected points = (own attack + the other team's defence - league average) x expected possessions, "
        f"plus the league's home edge ({projection.league.home_edge:.1f} per 100 possessions here).",
        (f"Form: the margin moves by {s.form_weight:g} x how far each team beat or missed the model's expectation "
         f"in its last {s.form_games} games (every league), {s.venue_weight:g} x the same over this season's games "
         f"at the same venue, and {s.rest_penalty:g} points after a game less than {s.short_rest_hours:g} hours before "
         "(any league), the weights the backtest found best on older seasons."
         if s.form_weight or s.venue_weight else
         f"Rest: a team that played less than {s.short_rest_hours:g} hours before (the second game of a back-to-back) "
         f"has {s.rest_penalty:g} points taken off its margin. Form, home/away form and meetings are shown as context "
         "but don't move the numbers: in the backtest, adding them made older seasons' margins no better."
         if s.rest_penalty else
         "Form, home/away form, rest and meetings (every league) are shown as context but don't move the "
         "numbers: in the backtest, adding them made older seasons' margins slightly worse, because the "
         "ratings already weigh recent games more."),
        (f"Totals: the ratings lag when a league's scoring rises or falls, so {s.total_correction:.0%} of the "
         f"league's average total miss over its last {TOTAL_CORRECTION_GAMES} games is added "
         f"({projection.total_shift:+.1f} points here). In the backtest this evened out Overs and Unders."
         if s.total_correction else "Totals come from the ratings alone."),
        (f"Totals also use the Four Factors (shooting, turnovers, offensive rebounds, free throws): each team's "
         f"points per 100 rebuilt from them, with shooting pulled {s.shoot_prior:g}x harder toward the league "
         f"average (it is the noisiest), make up {s.factor_total_weight:.0%} of the total. In the backtest this "
         "cut the total's miss; the margin stays on points, which the factors made worse."
         if s.factor_total_weight else "Totals don't use the Four Factors."),
        _absence_method(s, projection.competition),
        "Halves and quarters use the league's share of points in them.",
        "Each side of a bookmaker's line gets its chance from how far off the model was in the league's earlier "
        "games.",
    ]


def _absence_method(s, competition):
    if competition == NBA:
        return (f"Missing players: before tip-off, those the latest injury report (per {report_name(competition)}) lists "
                f"as out, or your what-if on Player picks. Each one's projected points above {s.absence_from:g}, times "
                f"how often he played lately, count: his team scores {s.absence_own:g} x that less (the backtest's best on older seasons, 2024-26; a small effect, and none "
                "to see yet on 2026-27: in the NBA his teammates take over most of his shots). After weeks out, the "
                "ratings already show most of it.")
    return (f"Missing players: before tip-off, those the latest injury report (per Basketnews) lists as out, or "
            f"your what-if on Player picks. Each one's projected points above {s.absence_from:g}, times how often he "
            f"played lately, count: his team scores {s.absence_own:g} x that less and the opponent "
            f"{s.absence_opponent:g} x it more. In the backtest only top scorers' absences moved the scores; the "
            "others' minutes went to teammates who scored about as much. After weeks out, the ratings already "
            "show most of it. A small effect so far: on 2024-26's 177 games with a top scorer out (where the "
            "weights were picked) the margin missed by 10.6 points instead of 10.75; on 2026-27's 33, by 10.1 "
            "either way (better in the Euroleague, worse in the EuroCup and GBL), the total by 16.1 instead of 16.4.")


def _missing(team, injuries, team_id, absent, settings):
    """[Missing] of one team: its roster's missing, those who move the scores most first, then anyone the report
    lists as out who hasn't played for the team this season."""
    rows = []
    for player_id, name, absence in team.missing:
        status = injuries[player_id].status if player_id in injuries else None
        if absence is None:
            rows.append(Missing(player_id, name, status, None, None, 0.0,
                                f"Under {REGULAR_MINUTES} projected minutes, or no games here lately: "
                                "the scores don't move for him."))
            continue
        value = absence_value([absence], settings)
        own, opponent = round(-settings.absence_own * value, 1), round(settings.absence_opponent * value, 1)
        if value <= 0:
            note = (f"{absence.points:.1f} points projected, under {settings.absence_from:g}: the scores don't move "
                    "(in the backtest, teammates covered such absences).")
        elif own == 0:
            note = (f"{absence.points:.1f} points projected, just over {settings.absence_from:g}"
                    + (f", and he played {absence.presence:.0%} of the team's recent games" if absence.presence < 0.95
                       else "") + ": under 0.1 points either way.")
        else:
            note = None
        rows.append(Missing(player_id, name, status, round(absence.points, 1), round(absence.presence, 2),
                            round(value, 2), note, own + 0.0, opponent + 0.0))
    rows.sort(key=lambda m: (m.own, -(m.points or 0), m.name))
    listed = {m.player_id for m in rows}
    for player_id, injury in sorted(injuries.items(), key=lambda item: item[1].name):
        if injury.team_id == team_id and player_id in absent and player_id not in listed:
            rows.append(Missing(player_id, injury.name, injury.status, None, None, 0.0,
                                "No games for them this season: nothing to take off."))
    return rows


def absence_shifts(projection, period="game"):
    """{'home', 'away'}: the points the missing players add to each team's score in `period` (0 when nobody)."""
    share = 1 if period == "game" else projection.league.shares.get(period, 0)
    shift = {"home": 0.0, "away": 0.0}
    for side, team in projection.absences.items():
        shift[side] += team.own * share
        shift["away" if side == "home" else "home"] += team.opponent * share
    return shift


def _absence_reason(line, projection, names, missing):
    """One sentence on what the missing players do to this line's number, or None when they move it by less than
    0.05 points."""
    shift = absence_shifts(projection, line.period)
    if line.kind == "total":
        moved, what = shift["home"] + shift["away"], "the total"
    elif line.kind == "team_total":
        team = line.side.split("_")[0]
        moved, what = shift[team], f"{names[team]}'s points"
    else:
        other = "away" if line.side == "home" else "home"
        moved, what = shift[line.side] - shift[other], f"{names[line.side]}'s margin"
    if abs(moved) < 0.05:
        return None
    who = []
    for side in ("home", "away"):
        parts = [f"{m.name} ({m.points:.1f} points projected"
                 + (f"; he played {m.presence:.0%} of its recent games" if m.presence < 0.95 else "") + ")"
                 for m in missing.get(side, []) if m.value > 0]
        if parts:
            who.append(f"{names[side]} without {', '.join(parts)}")
    before = line.mean - moved
    before = f"{before:.1f}" if line.kind in ("total", "team_total") else f"{before:+.1f}"
    return f"Missing: {'; '.join(who)}. That moves {what} by {moved:+.1f} ({before} without the absences)."


def _track_record(competition):
    try:
        results = json.loads((NBA_BACKTEST if competition == NBA else BACKTEST).read_text(encoding="utf-8")).get(competition)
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
    league = None if g.competition == NBA else LEAGUE_SHORT.get(g.competition, g.competition)
    return (f"{result} {'+' if g.margin > 0 else ''}{g.margin:.0f} {where} {team_names.get(g.opponent_id, '?')}"
            f"{f' ({league})' if league else ''}")


def _context(projection, names, team_names, meetings, home_id):
    """Sentences about form, venue form, rest and meetings, from every league's games."""
    lines = []
    leagues = "" if projection.competition == NBA else " (every league)"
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
                         f" this season{leagues}: {wins}-{len(f.venue_games) - wins}, average margin "
                         f"{avg:+.1f}, {vs_model:+.1f} a game against the model's expectation.")
        if f.recent:
            vs_model = sum(g.miss for g in f.recent) / len(f.recent)
            games = "; ".join(_game_text(g, team_names) for g in f.recent)
            lines.append(f"{name} last {len(f.recent)}: {games} ({vs_model:+.1f} a game against expectation).")
        if f.rest_hours is not None and f.rest_hours < projection.settings.short_rest_hours:
            lines.append(f"{name} played {f.rest_hours / 24:.1f} days before this game (short rest).")
    if meetings:
        shown = meetings[:MEETINGS_SHOWN]
        parts = []
        for m in shown:
            home_name = team_names.get(m.home_team_id, "?")
            away_name = team_names.get(m.away_team_id, "?")
            parts.append(f"{m.start_time[:10]} {away_name} {m.away_score}-{m.home_score} {home_name}"
                         if projection.competition == NBA else  # the NBA's order: away @ home
                         f"{m.start_time[:10]} {home_name} {m.home_score}-{m.away_score} {away_name}")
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


def _reasons(line, projection, edges, names, missing=None):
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
    absent = _absence_reason(line, projection, names, missing or {})
    if absent:
        reasons.insert(1, absent)
    if line.period != "game":
        share = projection.league.shares.get(line.period)
        if share:
            reasons.append(f"The league scores {share:.1%} of its points in the {PERIOD_NAMES[line.period]}.")
    return reasons


def game_projection(competition, source_game_id, confidence=CONFIDENCE, handicap=None, total=None, out=None,
                    added=(), removed=(), odds=None):
    """The GameProjection, or None when the league has no game with that id.

    handicap: a bookmaker's line for the home team (+6.5 = the home team gets 6.5 points);
    total: a bookmaker's total. Each comes back as a LineCheck with both sides' chances.
    out: the ids of the players missing the game (the page's "what if he's out"); None: those the latest
    injury report lists as out (nobody for a game already played).
    added, removed: the reader's own changes to that report, as player ids.
    odds: the bookmakers' player lines (player_odds.PlayerOdds): an uncertain player they leave out counts as missing.
    Raises QueryError when the model has no earlier games to go on.
    """
    if competition not in LEAGUE_PAGES:
        raise QueryError(f"competition must be one of {', '.join(LEAGUE_PAGES)}.")
    if not league_loaded(competition):
        return None
    conn = get_connection(competition)
    try:
        game = _find_game(conn, LEAGUE_PAGES[competition], source_game_id)
        if game is None:
            return None
        rows = conn.execute("SELECT id, name FROM teams WHERE id IN (?, ?)", (game["home_id"], game["away_id"]))
        team_names = dict(rows.fetchall())
        injuries, absent, out_from = who_is_missing(conn, game, out, added, removed, odds)
        if game["game_id"]:
            added = removed = ()
    finally:
        conn.close()
    home_id, away_id, season = game["home_id"], game["away_id"], game["season"]
    model = cached_models_before(game["start_time"], competition)[competition]
    projection = model.project(competition, season, home_id, away_id, start_time=game["start_time"])
    if projection is None:
        raise QueryError("No earlier games in this league to project from.")
    names = {"home": team_names.get(home_id, "Home"), "away": team_names.get(away_id, "Away")}
    missing = {"home": [], "away": []}
    if absent:
        rosters = game_player_projections(competition, season, home_id, away_id, game["start_time"],
                                          projection.possessions, absent=absent)
        projection = with_absences(projection, *([a for _, _, a in rosters[side].missing if a]
                                                  for side in ("home", "away")))
        missing = {side: _missing(rosters[side], injuries, team_id, absent, projection.settings)
                   for side, team_id in (("home", home_id), ("away", away_id))}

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
                                      round(line.high, 1), _reasons(line, projection, edges, names, missing)))
    order = {p: i for i, p in enumerate(("game", "first_half", "second_half", "q1", "q2", "q3", "q4"))}
    suggestions.sort(key=lambda s: (order[s.period], KIND_ORDER[s.kind], s.side))

    conn = get_connection(competition)
    try:
        meetings = [m for m in _meetings(conn, home_id, away_id) if m.start_time < game["start_time"]]
        ids = {g.opponent_id for f in projection.form.values() for g in f.recent + f.venue_games}
        ids |= {home_id, away_id}
        all_names = dict(conn.execute(f"SELECT id, name FROM teams WHERE id IN ({','.join('?' * len(ids))})",
                                      sorted(ids)).fetchall())
        lines = market_lines_for(competition, source_game_id, conn)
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
                              LEAGUE_PAGES[competition], season, home_id, away_id, game["start_time"],
                              {i for i in added if i in injuries and injuries[i].source == MY_CHANGE}, removed, injuries).items()},
                          missing, out_from, _market(lines, projection, names, confidence))


def _market(lines, projection, names, confidence):
    """The Odds API's lines priced against the model: market lines with their book counts, then each bookmaker."""
    if lines is None:
        return None
    consensus = price_lines(projection, names, [p for p, _ in lines.consensus], confidence)
    books = {(p.kind, p.side): n for p, n in lines.consensus}
    order = {(p.kind, p.side): i for i, (p, _) in enumerate(lines.consensus)}
    consensus = sorted(((line, books[(line.kind, line.side)]) for line in consensus),
                       key=lambda item: order[(item[0].kind, item[0].side)])
    return (lines, consensus,
            [(name, price_lines(projection, names, prices, confidence)) for name, prices in lines.bookmakers])
