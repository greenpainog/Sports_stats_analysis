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
from analysis.game_preview import _find_game
from analysis.projections import CONFIDENCE, LEAGUE_SETTINGS, OBVIOUS, PERIOD_NAMES, model_before, suggest
from analysis.rankings import team_rankings
from analysis.stat_query import COMPETITIONS, QueryError
from database.db import get_connection

BACKTEST = Path(__file__).resolve().parent.parent / "data" / "projections" / "backtest.json"
KIND_ORDER = {"winner": 0, "handicap": 1, "total": 2, "team_total": 3}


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
        reasons += picked(side, True, 2) + picked(other, False, 2)
    if line.period != "game":
        share = projection.league.shares.get(line.period)
        if share:
            reasons.append(f"The league scores {share:.1%} of its points in the {PERIOD_NAMES[line.period]}.")
    return reasons


def game_projection(competition, source_game_id, confidence=CONFIDENCE):
    """The GameProjection, or None when the league has no game with that id.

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
    model = model_before(competition, before=game["start_time"], settings=LEAGUE_SETTINGS[competition])
    projection = model.project(competition, season, home_id, away_id)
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
    return GameProjection(competition, season, source_game_id, game["start_time"], home_id, away_id,
                          {home_id: names["home"], away_id: names["away"]}, projection, suggestions, edges,
                          _method(projection), _track_record(competition))
