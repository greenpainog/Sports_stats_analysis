"""Game projections, as suggestions: each team's points, the total, the margin and
the winner, with the chance of any line and the stats behind it.

The method (Projection.method says it in words):
1. Ratings from each team's earlier games only (nothing after tip-off): offence =
   points scored per 100 possessions, defence = points allowed per 100, and
   possessions per game. A game counts half as much every `half_life` games back,
   a game from an earlier season `previous_season_weight` as much (fading to nothing once
   the team has played `previous_season_until` games this season), and
   `prior_games` games of league-average play are mixed in, so a few games can't
   swing a rating.
2. Expected possessions = home possessions x away possessions / league average.
3. Expected points per 100 = own offence + the opponent's defence - the league
   average, plus half the league's home edge at home (minus half away).
   Points = that x possessions / 100. Halves and quarters (Euroleague, EuroCup):
   the league's share of points in that period.
4. Missing players (with_absences): a regular who misses the game (the injury
   report's "out" before tip-off; in the backtest, the regulars who didn't play)
   counts by his projected points above `absence_from` (analysis/player_projections),
   times his presence (how often he played lately: after weeks out, the ratings
   already show it). His team scores `absence_own` x that less, and the opponent
   `absence_opponent` x it more. Other players' absences barely moved scores in the
   backtest: their minutes go to teammates who score about as much.
5. The chance of a line comes from a normal curve around the projection, as wide
   as the model's own misses in the league's earlier games (their standard
   deviation). So a line's probability is only as good as those past misses say.

The NBA works the same way with settings of its own (LEAGUE_SETTINGS), from its own database: its games are
never mixed with the European leagues' (load_all_games and the kept replays take a league, for its group).

The app never claims these are certain: they are suggestions, with their reasons
(analysis/edges.py) and the backtest's record (eval/backtest_projections.py).
"""
import math
from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime

from analysis.advanced import possessions
from analysis.cache import Cache
from analysis.stat_query import COMPETITIONS, LEAGUE_PAGES, QueryError
from database.db import NBA, get_connection

POSSESSION_STATS = ("points", "fg2_attempted", "fg3_attempted", "offensive_rebounds", "turnovers", "ft_attempted")
# The rest of the box score the Four Factors need (Settings.factor_total_weight).
FACTOR_STATS = ("fg2_made", "fg3_made", "ft_made", "defensive_rebounds")
BOX_STATS = POSSESSION_STATS + FACTOR_STATS
QUARTERS = ("q1", "q2", "q3", "q4")
HALVES = {"first_half": ("q1", "q2"), "second_half": ("q3", "q4")}
PERIODS = ("game", "first_half", "second_half") + QUARTERS
PERIOD_NAMES = {"game": "", "first_half": "1st half", "second_half": "2nd half",
                "q1": "1st quarter", "q2": "2nd quarter", "q3": "3rd quarter", "q4": "4th quarter"}

# How sure a suggested line must be (its probability by the model).
CONFIDENCE = 0.75
# A favourite this likely to win is "obvious" (odds around 1.10 or lower): no winner pick.
OBVIOUS = 0.90
# Misses kept for the spread of each market, and how many are needed before a line gets a probability.
RESIDUAL_WINDOW = 400
MIN_RESIDUALS = 60
SHORT_REST_HOURS = 72
TOTAL_CORRECTION_GAMES = 100  # the league's last games the total correction averages over
MIN_TOTAL_MISSES = 20
# Pseudo-games of "as expected" mixed into form averages, so one blowout can't swing them.
FORM_SHRINK = 2
VENUE_SHRINK = 4


@dataclass(frozen=True)
class Settings:
    """The model's knobs, picked by the backtest on older seasons (see eval/backtest_projections.py)."""

    half_life: float = 12  # games: a game this many games back counts half
    previous_season_weight: float = 0.5
    # Last season fades out: its weight falls evenly to nothing once the team has played this many games this
    # season (None: it only fades with age, through half_life).
    previous_season_until: float | None = None
    prior_games: float = 6  # games of league-average play mixed into every rating
    # Form: how a team did against the model's expectation (its margin miss), in every league.
    form_weight: float = 0.0  # x the average miss of its last form_games games
    form_games: int = 5
    venue_weight: float = 0.0  # x the average miss of this season's games at the same venue (home/away)
    rest_penalty: float = 0.0  # points off the margin after a game less than short_rest_hours ago
    short_rest_hours: float = SHORT_REST_HOURS
    league_window: int = 400  # team-games used for the league averages (about a season of one league)
    # Totals: the ratings ran 1-2 points low in most leagues and seasons (scoring rises, and last season's and
    # league-average play are mixed in), so 75% Unders hit 73.6% and Overs 77.8%. Adding back this share of the
    # league's average total miss over its last TOTAL_CORRECTION_GAMES games evened them (76.8% / 75.3%).
    total_correction: float = 0.5
    # Missing players (point 4 of the module's notes): each missing regular's projected points above absence_from,
    # times his presence, take absence_own of them off his team's score and add absence_opponent to the opponent's.
    # Picked by `python -m eval.backtest_projections --tune-absences` on the seasons before 2026-27 (2026-12-13):
    # margin + total miss 23.516 -> 23.481 on the older seasons, 24.856 -> 24.830 on 2026-27. Counting every
    # missing player's points, or his minutes, did worse; from 8-10 or 14 points, a little worse; the opponent at
    # 0.5 worse on 2026-27. Few games have a top scorer out (about one in nine), so the average moves little.
    absence_from: float = 12.0
    absence_own: float = 0.8
    absence_opponent: float = 0.25
    # The Four Factors (Dean Oliver): points per 100 rebuilt from shooting, turnovers, offensive rebounds and free
    # throws (Model.factor_offence), blended into the points-based ratings: factor_total_weight for the total,
    # factor_margin_weight for the margin (0: points alone). Each factor gets prior_games of league-average play
    # mixed in; shooting shoot_prior times as many (shooting is the noisiest), and the shooting a team allows
    # defence_shoot_prior times more again.
    # Picked by `python -m eval.backtest_projections --tune-factors` on the seasons before 2026-27 (2026-12-22):
    # the total miss 13.667 -> 13.594 on the older seasons and 15.014 -> 14.807 on 2026-27, better in every
    # league (Greek league 13.39 -> 12.75). Factors in the margin made 2026-27's margin worse in every league
    # (a 0.25 weight won the older seasons by 0.001 only), so the margin stays on points.
    factor_total_weight: float = 0.75
    factor_margin_weight: float = 0.0
    shoot_prior: float = 8.0
    defence_shoot_prior: float = 2.0


DEFAULT_SETTINGS = Settings()
# Picked by `python -m eval.backtest_projections --tune` on the seasons before 2026-27
# (EuroCup had only 2025-26 to pick on).
# The user's rule (2026-12-25): team projections are about this season, and lean on last season only while this
# one is young. So its weight fades out over a team's first 15 games. Backtested against the weights before
# (never fading; Euroleague 0.25), 2025-26 | 2026-27, points miss per team: Euroleague 8.363 -> 8.356 | 8.995 ->
# 9.000 (margin 9.63 -> 9.61), Greek league 8.738 -> 8.767 | 8.362 -> 8.206, EuroCup no earlier season | 8.786 ->
# 8.794. Ignoring last season from the first game did worse: Greek league winners 76.6% -> 70.1% on 2026-27.
LEAGUE_SETTINGS = {
    "euroleague": Settings(half_life=25, previous_season_weight=0.5, previous_season_until=15, prior_games=6),
    "eurocup": Settings(half_life=6, previous_season_weight=0.25, previous_season_until=15, prior_games=3),
    "greek_league": Settings(half_life=12, previous_season_weight=0.5, previous_season_until=15, prior_games=3),
    # Picked on 2024-25 and 2025-26 (2,534 games), held on 2026-27's first 410 (2026-12-27); margin + total miss.
    # The Euroleague's settings were already close (26.332). What helped: 2 points off after a game the day before
    # (0.07), league averages over 600 games instead of 200 (0.02: the NBA plays 200 in two weeks), half of the
    # total from the Four Factors (0.03). Last season fading out by game 50 instead of 15 won 0.02 on the older
    # seasons and lost 0.07 on 2026-27, so the user's rule stands. Form and venue form didn't help.
    # Missing players move NBA scores far less than Europe's: Europe's own weights did much worse than none (27.32
    # against 26.24); these 26.19 on the older seasons, and 25.92 against 25.90 without them on 2026-27.
    NBA: Settings(half_life=25, previous_season_weight=0.5, previous_season_until=15, prior_games=6,
                  rest_penalty=2.0, short_rest_hours=36, league_window=1200, factor_total_weight=0.5,
                  absence_from=14.0, absence_own=0.2, absence_opponent=0.0),
}


def league_group(competition=None):
    """The leagues replayed together: the NBA alone, or every European one (whose clubs play in two of them)."""
    return (NBA,) if competition == NBA else tuple(COMPETITIONS)


@dataclass
class Played:
    """One played game with what the model needs."""

    game_id: int
    season: str
    start_time: str
    home_id: int
    away_id: int
    neutral: bool
    home_points: float
    away_points: float
    possessions: float
    periods: dict  # period -> (home points, away points), when the quarters are loaded
    boxes: tuple | None = None  # (home box, away box): {stat: value}, for the Four Factors


# The projections read only the newest seasons loaded (this one and the two before), whatever else is in
# the database (seasons back to 2007-08): rosters and styles change, a season back already counts half or
# less, and reading every game would slow the first page down and fill the server's 1 GB of memory.
PROJECTION_SEASONS = 3


def recent_seasons(conn, count=PROJECTION_SEASONS):
    """The names of the newest `count` seasons with games in any league, newest first (None = all of them)."""
    names = [name for (name,) in conn.execute(
        """SELECT DISTINCT s.name FROM seasons s
           WHERE EXISTS (SELECT 1 FROM games g WHERE g.season_id = s.id) ORDER BY s.name DESC""")]
    return names if count is None else names[:count]


def load_games(competition, seasons=PROJECTION_SEASONS):
    """The league's played games with box scores in the newest `seasons` seasons (None = all), oldest first."""
    if competition not in LEAGUE_PAGES:
        raise QueryError(f"competition must be one of {', '.join(LEAGUE_PAGES)}.")
    code = LEAGUE_PAGES[competition]
    conn = get_connection(competition)
    try:
        names = recent_seasons(conn, seasons)
        marks = ", ".join("?" * len(names))
        games = conn.execute(
            f"""SELECT g.id, s.name, g.start_time, g.home_team_id, g.away_team_id, COALESCE(g.is_neutral_venue, 0),
                      g.home_score, g.away_score
               FROM games g JOIN seasons s ON s.id = g.season_id JOIN competitions c ON c.id = s.competition_id
               WHERE c.source_competition_id = ? AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL
                 AND s.name IN ({marks})
               ORDER BY g.start_time, g.id""", (code, *names)).fetchall()
        rows = conn.execute(
            f"""SELECT gs.game_id, gs.team_id, gs.stat_name, gs.period, gs.stat_value
                FROM game_stats gs JOIN games g ON g.id = gs.game_id JOIN seasons s ON s.id = g.season_id
                JOIN competitions c ON c.id = s.competition_id
                WHERE c.source_competition_id = ? AND s.name IN ({marks}) AND gs.entity_type = 'team'
                  AND ((gs.period = 'match' AND gs.stat_name IN ({','.join('?' * len(BOX_STATS))}))
                       OR (gs.stat_name = 'points' AND gs.period IN ('q1', 'q2', 'q3', 'q4')))""",
            (code, *names, *BOX_STATS)).fetchall()
    finally:
        conn.close()
    box, quarters = {}, {}
    for game_id, team_id, stat, period, value in rows:
        if period == "match":
            box.setdefault((game_id, team_id), {})[stat] = value or 0
        else:
            quarters.setdefault((game_id, team_id), {})[period] = value or 0
    played = []
    for game_id, season, start, home_id, away_id, neutral, home_score, away_score in games:
        home, away = box.get((game_id, home_id)), box.get((game_id, away_id))
        if not home or not away or any(s not in home or s not in away for s in POSSESSION_STATS[1:]):
            continue  # no box score: no possessions
        poss = possessions(home, away)
        if poss <= 0:
            continue
        periods = {}
        hq, aq = quarters.get((game_id, home_id), {}), quarters.get((game_id, away_id), {})
        if all(q in hq and q in aq for q in QUARTERS):
            periods = {q: (hq[q], aq[q]) for q in QUARTERS}
            for half, (first, second) in HALVES.items():
                periods[half] = (hq[first] + hq[second], aq[first] + aq[second])
        boxes = (home, away) if all(s in home and s in away for s in FACTOR_STATS) else None
        played.append(Played(game_id, season, start, home_id, away_id, bool(neutral),
                             home_score, away_score, poss, periods, boxes))
    return played


@dataclass
class League:
    """League averages over its recent games, before the projected game."""

    points: float  # per team per game
    possessions: float  # per game
    rating: float  # points per 100 possessions
    home_edge: float  # home minus away, points per 100 possessions (shrunk toward 0 when few games)
    shares: dict  # period -> share of a team's points
    games: int
    factors: dict = field(default_factory=dict)  # factor -> (numerator, denominator) per team-game (_factor_parts)


@dataclass
class Rating:
    """One team's ratings before the projected game."""

    team_id: int
    offence: float  # points per 100 possessions
    defence: float  # points allowed per 100 possessions (lower is better)
    possessions: float  # per game
    games: int  # this season's earlier games
    earlier_games: int  # earlier seasons' games used (weighted less)


@dataclass
class Projection:
    competition: str
    season: str
    home: Rating
    away: Rating
    league: League
    neutral: bool
    possessions: float
    means: dict  # (period, 'home'|'away'|'total'|'margin') -> projected points
    sds: dict  # same keys -> standard deviation of past misses (None: too few yet)
    settings: Settings = DEFAULT_SETTINGS
    base_margin: float = 0.0  # the margin from the ratings alone, before form, venue form and rest
    total_shift: float = 0.0  # points added to the total by the total correction (half to each team)
    form: dict = field(default_factory=dict)  # 'home'/'away' -> TeamForm
    suggestions: list = field(default_factory=list)  # Line, filled by suggest()
    absences: dict = field(default_factory=dict)  # 'home'/'away' -> TeamAbsences, filled by with_absences()

    def periods(self):
        return [p for p in PERIODS if (p, "total") in self.means]

    def probability(self, period, kind, side, line=None):
        """The model's chance that a bet wins, or None when the spread isn't known yet.

        kind 'total': side 'over'/'under' the line. kind 'team_total': side
        'home_over', 'home_under', 'away_over', 'away_under'. kind 'handicap': side
        'home'/'away' with the line added to that team's score (-4.5 means it wins
        by 5+). kind 'winner': side 'home'/'away'.
        """
        if kind == "total":
            key, over = (period, "total"), side == "over"
        elif kind == "team_total":
            team, direction = side.split("_")
            key, over = (period, team), direction == "over"
        elif kind in ("handicap", "winner"):
            key = (period, "margin")
            mean, sd = self.means.get(key), self.sds.get(key)
            if mean is None or sd is None:
                return None
            sign = 1 if side == "home" else -1
            return _above(sign * mean, sd, -(line or 0.0))
        else:
            raise ValueError(f"unknown kind {kind}")
        mean, sd = self.means.get(key), self.sds.get(key)
        if mean is None or sd is None:
            return None
        p = _above(mean, sd, line)
        return p if over else 1 - p


@dataclass
class TeamAbsences:
    """One team's missing regulars and what they move (with_absences)."""

    players: list  # analysis.player_projections.Absence: each one's presence, projected minutes and points
    value: float  # their projected points above absence_from, each times his presence
    own: float  # points added to this team's score (0 or less)
    opponent: float  # points added to the other team's score (0 or more)


def absence_value(players, settings):
    """The missing players' projected points above settings.absence_from, each times his presence."""
    return sum(a.presence * max(0.0, a.points - settings.absence_from) for a in players)


def with_absences(projection, home=(), away=()):
    """The projection with each team's missing regulars counted (point 4 of the module's notes).

    home, away: [Absence] (analysis/player_projections.PlayerModel.project_team), the players each team misses.
    Every period moves by the league's share of points in it. Returns a new Projection (the walk's own one is
    left as it was, so the model's past misses stay those of the ratings alone); `absences` says what moved.
    """
    s = projection.settings
    found = {}
    for side, players in (("home", home), ("away", away)):
        if players:
            value = absence_value(players, s)
            found[side] = TeamAbsences(list(players), value, -s.absence_own * value, s.absence_opponent * value)
    if not found:
        return projection
    move = {"home": 0.0, "away": 0.0}
    for side, team in found.items():
        move[side] += team.own
        move["away" if side == "home" else "home"] += team.opponent
    means = dict(projection.means)
    for period in projection.periods():
        share = 1 if period == "game" else projection.league.shares[period]
        h = means[(period, "home")] + move["home"] * share
        a = means[(period, "away")] + move["away"] * share
        means.update({(period, "home"): h, (period, "away"): a, (period, "total"): h + a, (period, "margin"): h - a})
    return replace(projection, means=means, suggestions=[], absences=found)


def _above(mean, sd, line):
    """P(X > line) for X ~ Normal(mean, sd)."""
    return 0.5 * (1 - math.erf((line - mean) / (sd * math.sqrt(2))))


# z for the confidence: P(Normal > mean - z sd) = CONFIDENCE.
def _z(confidence):
    low, high = 0.0, 5.0
    for _ in range(60):
        mid = (low + high) / 2
        if 0.5 * (1 + math.erf(mid / math.sqrt(2))) < confidence:
            low = mid
        else:
            high = mid
    return (low + high) / 2


def half_point_below(value):
    """The highest x.5 line under value: over it wins whenever the result reaches value."""
    return math.floor(value - 0.5) + 0.5


def half_point_above(value):
    return math.ceil(value + 0.5) - 0.5


@dataclass
class Line:
    """A suggested bet at CONFIDENCE (or more), with the projection it comes from."""

    period: str
    kind: str  # 'winner', 'handicap', 'total', 'team_total'
    side: str  # see Projection.probability
    line: float | None
    probability: float
    mean: float  # the projected number the line is about (points, total or margin)
    low: float  # 80% range of that number
    high: float
    reasons: list = field(default_factory=list)  # filled by the caller (edges + ratings)


def suggest(projection, confidence=CONFIDENCE):
    """For every market, the boldest line the model still gives `confidence` or more.

    Not value bets: just the lines the numbers back most. A favourite above OBVIOUS
    gets no winner pick (that is the 1.09 kind of bet).
    """
    z, z80 = _z(confidence), 1.2816
    lines = []
    for period in projection.periods():
        def add(kind, side, line, key, sign=1):
            mean, sd = sign * projection.means[key], projection.sds.get(key)  # sign: the away team's margin
            if sd is None:
                return
            p = projection.probability(period, kind, side, line)
            if p is not None and p >= confidence - 1e-9:
                lines.append(Line(period, kind, side, line, p, mean, mean - z80 * sd, mean + z80 * sd))

        for key, kind, teams in (((period, "total"), "total", (None,)),
                                 ((period, "home"), "team_total", ("home",)),
                                 ((period, "away"), "team_total", ("away",))):
            sd = projection.sds.get(key)
            if sd is None:
                continue
            mean = projection.means[key]
            for team in teams:
                prefix = "" if team is None else f"{team}_"
                add(kind, f"{prefix}over", half_point_below(mean - z * sd), key)
                add(kind, f"{prefix}under", half_point_above(mean + z * sd), key)
        key = (period, "margin")
        sd = projection.sds.get(key)
        if sd is None:
            continue
        margin = projection.means[key]
        for side, sign in (("home", 1), ("away", -1)):
            sure = sign * margin - z * sd  # this team's margin is above `sure` with `confidence`
            # "Home -4.5" wins when home wins by 5+; "Away +6.5" when away loses by 6 or less.
            handicap = -half_point_below(sure) if sure > 0.5 else half_point_above(-sure)
            add("handicap", side, handicap, key, sign)
            p_win = projection.probability(period, "winner", side)
            if p_win is not None and confidence <= p_win <= OBVIOUS:
                lines.append(Line(period, "winner", side, None, p_win, sign * margin,
                                  sign * margin - z80 * sd, sign * margin + z80 * sd))
    projection.suggestions = lines
    return lines


# --- Form, venue form and rest, across every league ----------------------------

@dataclass
class FormGame:
    start_time: str
    season: str
    competition: str
    venue: str  # 'home', 'away' or 'neutral'
    opponent_id: int
    margin: float  # the team's own margin
    miss: float | None  # margin minus what the ratings expected (None: no projection then)


@dataclass
class TeamForm:
    """What the adjustments rest on, for the reasons too."""

    recent: list  # FormGame, the last form games (any league, any venue), newest first
    recent_miss: float | None  # their average miss, shrunk toward 0
    venue: str
    venue_games: list  # FormGame this season at this venue (any league)
    venue_miss: float | None
    rest_hours: float | None  # since the team's last game in any league
    adjustment: float  # points added to this team's margin


def _hours(earlier, later):
    try:
        a = datetime.fromisoformat(earlier.replace("Z", "+00:00"))
        b = datetime.fromisoformat(later.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None
    return (b - a).total_seconds() / 3600


class Form:
    """Every team's games in every league, in date order (shared by the leagues' Models)."""

    def __init__(self):
        self.games = {}  # team_id -> [FormGame]

    def add(self, team_id, game):
        self.games.setdefault(team_id, []).append(game)

    def team(self, team_id, venue, season, start_time, settings):
        games = self.games.get(team_id, [])
        with_miss = [g for g in games if g.miss is not None]
        recent = with_miss[-settings.form_games:][::-1]
        recent_miss = sum(g.miss for g in recent) / (len(recent) + FORM_SHRINK) if recent else None
        at_venue = [g for g in with_miss if g.venue == venue and g.season == season][::-1]
        venue_miss = sum(g.miss for g in at_venue) / (len(at_venue) + VENUE_SHRINK) if at_venue else None
        rest = _hours(games[-1].start_time, start_time) if games and start_time else None
        adjustment = (settings.form_weight * (recent_miss or 0) + settings.venue_weight * (venue_miss or 0)
                      - (settings.rest_penalty if rest is not None and rest < settings.short_rest_hours else 0))
        return TeamForm(recent, recent_miss, venue, at_venue, venue_miss, rest, adjustment)


# --- The Four Factors ----------------------------------------------------------

# factor -> what it divides: a team's own box (own), its opponent's (opp), the game's possessions (poss).
FACTORS = ("efg", "fg", "tov", "orb", "fta", "ftp")
SHOOTING = ("efg", "fg", "ftp")


def _factor_parts(own, opp, poss):
    """{factor: (numerator, denominator)} for one team's game: added up over games, then divided."""
    fgm, fga = own["fg2_made"] + own["fg3_made"], own["fg2_attempted"] + own["fg3_attempted"]
    return {"efg": (fgm + 0.5 * own["fg3_made"], fga),  # effective field goal %: a three counts 1.5
            "fg": (fgm, fga),  # plain field goal %: how many shots are missed (rebound chances)
            "tov": (own["turnovers"], poss),  # turnovers per possession
            "orb": (own["offensive_rebounds"], own["offensive_rebounds"] + opp["defensive_rebounds"]),
            "fta": (own["ft_attempted"], fga),  # free throws per shot
            "ftp": (own["ft_made"], own["ft_attempted"])}  # free throw %: the shooter's, the defence barely matters


def factor_points(f):
    """Points per 100 possessions from the factors.

    Points = 2 x eFG x FGA + FT% x FTA, and possessions = FGA - offensive rebounds + turnovers + 0.44 x FTA with
    offensive rebounds = ORB% x missed shots and turnovers = TOV% x possessions, so
    FGA per possession = (1 - TOV%) / (1 - ORB% x (1 - FG%) + 0.44 x FTA per shot).
    """
    shots = (1 - f["tov"]) / (1 - f["orb"] * (1 - f["fg"]) + 0.44 * f["fta"])
    return 100 * (2 * f["efg"] + f["ftp"] * f["fta"]) * shots


def _ratio(parts, prior, k):
    num, den = parts
    return (num + k * prior[0]) / (den + k * prior[1]) if den + k * prior[1] else 0.0


# What one game adds to the league averages: points, possessions, 1 with a home side, its edge per 100 possessions,
# 1 with quarters, their points, 1 with box scores, the points of each period, each factor's numerator and denominator.
LEAGUE_NUMBERS = 7 + len(PERIODS) - 1 + 2 * len(FACTORS)


def _league_numbers(game, parts):
    points = game.home_points + game.away_points
    numbers = [points, game.possessions,
               *((0, 0.0) if game.neutral else (1, 100 * (game.home_points - game.away_points) / game.possessions)),
               *((1, points) if game.periods else (0, 0.0)), 1 if parts else 0]
    numbers += [sum(game.periods[period]) if game.periods else 0.0 for period in PERIODS[1:]]
    for name in FACTORS:
        numbers += [parts[0][name][i] + parts[1][name][i] if parts else 0.0 for i in (0, 1)]
    return numbers


# --- The walk through a league's games ---------------------------------------

class Model:
    """Ratings and past misses, updated game by game in date order."""

    def __init__(self, settings=DEFAULT_SETTINGS, form=None):
        self.settings = settings
        self.form = form if form is not None else Form()  # shared across leagues by walk_all
        self.history = {}  # team_id -> [(season, possessions, points for, points against)]
        self.factor_history = {}  # team_id -> [(season, own factor parts, the opponent's factor parts)]
        self.recent = deque()  # the last league_window // 2 games' numbers (_league_numbers), for the averages
        self.recent_sums = [0.0] * LEAGUE_NUMBERS  # ... and their sums, kept up to date game by game
        self.residuals = {}  # (period, part) -> deque of actual - projected
        self.total_misses = deque(maxlen=TOTAL_CORRECTION_GAMES)  # actual total - total before the correction

    def league(self):
        """The League over the last league_window // 2 games, or None before the first."""
        games = len(self.recent)
        if not games:
            return None
        points, poss, venue, edge, timed, full, boxed, *rest = self.recent_sums
        points, poss = points / (2 * games), poss / games
        rating = 100 * points / poss
        edge = edge / venue if venue else 0
        edge *= venue / (venue + 100)  # shrink toward no edge while there are few games
        shares = {}
        if timed >= 20:
            shares = {period: rest[i] / full for i, period in enumerate(PERIODS[1:])}
        factors = {}
        if boxed:
            sums = rest[len(PERIODS) - 1:]
            factors = {name: (sums[2 * i] / (2 * boxed), sums[2 * i + 1] / (2 * boxed)) for i, name in enumerate(FACTORS)}
        return League(points, poss, rating, edge, shares, games, factors)

    def _add_to_league(self, game, parts):
        numbers = _league_numbers(game, parts)
        self.recent.append(numbers)
        self.recent_sums = [total + new for total, new in zip(self.recent_sums, numbers)]
        if len(self.recent) > self.settings.league_window // 2:
            self.recent_sums = [total - old for total, old in zip(self.recent_sums, self.recent.popleft())]

    def _previous_weight(self, games, season):
        """What an earlier season's game counts, by how many games of `season` are in the team's history."""
        s = self.settings
        if s.previous_season_until is None:
            return s.previous_season_weight
        played = sum(game[0] == season for game in games)
        return s.previous_season_weight * max(0.0, 1 - played / s.previous_season_until)

    def rating(self, team_id, season, league):
        s = self.settings
        previous = self._previous_weight(self.history.get(team_id, []), season)
        weight_sum = poss_w = for_w = against_w = 0.0
        this, earlier = 0, 0
        for age, (game_season, poss, scored, allowed) in enumerate(reversed(self.history.get(team_id, []))):
            same = game_season == season
            this, earlier = this + same, earlier + (not same)
            w = 0.5 ** (age / s.half_life) * (1 if same else previous)
            weight_sum += w
            poss_w += w * poss
            for_w += w * scored
            against_w += w * allowed
        k = s.prior_games
        prior_points, prior_poss = k * league.points, k * league.possessions
        return Rating(team_id, 100 * (for_w + prior_points) / (poss_w + prior_poss),
                      100 * (against_w + prior_points) / (poss_w + prior_poss),
                      (poss_w + prior_poss) / (weight_sum + k), this, earlier)

    def factor_rating(self, team_id, season, league):
        """(offence, defence): each factor this team made and allowed, weighted like rating(), or None."""
        s = self.settings
        games = self.factor_history.get(team_id)
        if not games or not league.factors:
            return None
        previous = self._previous_weight(games, season)
        sums = {side: {name: [0.0, 0.0] for name in FACTORS} for side in ("own", "opp")}
        for age, (game_season, own, opp) in enumerate(reversed(games)):
            w = 0.5 ** (age / s.half_life) * (1 if game_season == season else previous)
            for side, parts in (("own", own), ("opp", opp)):
                for name, (n, d) in parts.items():
                    sums[side][name][0] += w * n
                    sums[side][name][1] += w * d
        result = []
        for side in ("own", "opp"):
            values = {}
            for name in FACTORS:
                k = s.prior_games * (s.shoot_prior if name in SHOOTING else 1)
                if side == "opp" and name in SHOOTING:
                    k *= s.defence_shoot_prior
                values[name] = _ratio(sums[side][name], league.factors[name], k)
            result.append(values)
        return tuple(result)

    def factor_offence(self, attack, defend, league):
        """Points per 100 for `attack`'s factor ratings against `defend`'s, on the league's scale (or None)."""
        if attack is None or defend is None:
            return None
        average = {name: num / den for name, (num, den) in league.factors.items()}
        matchup = {name: attack[0][name] + defend[1][name] - average[name] for name in FACTORS}
        matchup["ftp"] = attack[0]["ftp"]  # free throws: the shooter's
        # Measured against the league's own factors, so the formula's approximations cancel out.
        return factor_points(matchup) - factor_points(average) + league.rating

    def sd(self, key):
        misses = self.residuals.get(key)
        if not misses or len(misses) < MIN_RESIDUALS:
            return None
        mean = sum(misses) / len(misses)
        return math.sqrt(sum((m - mean) ** 2 for m in misses) / (len(misses) - 1))

    def project(self, competition, season, home_id, away_id, neutral=False, start_time=None, spreads=True):
        """The Projection of a game from the games added so far; None before the first one.
        spreads=False leaves out the standard deviations: slow, and a replay only learns from the means."""
        league = self.league()
        if league is None:
            return None
        home, away = self.rating(home_id, season, league), self.rating(away_id, season, league)
        poss = home.possessions * away.possessions / league.possessions
        edge = 0 if neutral else league.home_edge
        home_rate = home.offence + away.defence - league.rating
        away_rate = away.offence + home.defence - league.rating
        wt, wm = self.settings.factor_total_weight, self.settings.factor_margin_weight
        if wt or wm:
            hf, af = (self.factor_rating(home_id, season, league), self.factor_rating(away_id, season, league))
            home_factor, away_factor = self.factor_offence(hf, af, league), self.factor_offence(af, hf, league)
            if home_factor is not None and away_factor is not None:
                total = (1 - wt) * (home_rate + away_rate) + wt * (home_factor + away_factor)
                margin = (1 - wm) * (home_rate - away_rate) + wm * (home_factor - away_factor)
                home_rate, away_rate = (total + margin) / 2, (total - margin) / 2
        home_points = (home_rate + edge / 2) * poss / 100
        away_points = (away_rate - edge / 2) * poss / 100
        base_margin = home_points - away_points
        form = {"home": self.form.team(home_id, "neutral" if neutral else "home", season, start_time, self.settings),
                "away": self.form.team(away_id, "neutral" if neutral else "away", season, start_time, self.settings)}
        shift = (form["home"].adjustment - form["away"].adjustment) / 2  # moves the margin, not the total
        home_points, away_points = home_points + shift, away_points - shift
        total_shift = 0.0
        if self.settings.total_correction and len(self.total_misses) >= MIN_TOTAL_MISSES:
            total_shift = self.settings.total_correction * sum(self.total_misses) / len(self.total_misses)
        home_points, away_points = home_points + total_shift / 2, away_points + total_shift / 2
        means = {}
        for period in ("game", *league.shares):
            share = 1 if period == "game" else league.shares[period]
            h, a = home_points * share, away_points * share
            means.update({(period, "home"): h, (period, "away"): a, (period, "total"): h + a,
                          (period, "margin"): h - a})
        # Team points pool both teams' misses (home and away miss about the same).
        sds = {}
        if spreads:
            kinds = {key: (key[0], "team") if key[1] in ("home", "away") else key for key in means}
            found = {kind: self.sd(kind) for kind in set(kinds.values())}
            sds = {key: found[kind] for key, kind in kinds.items()}
        return Projection(competition, season, home, away, league, neutral, poss, means, sds, self.settings,
                          base_margin, total_shift, form)

    def add(self, game, projection=None):
        """Record a played game; with its projection, the misses too."""
        if projection is not None:
            # Measured before the correction, so the correction never feeds on itself.
            self.total_misses.append(game.home_points + game.away_points
                                     - (projection.means[("game", "total")] - projection.total_shift))
            actual = {"game": (game.home_points, game.away_points), **game.periods}
            for period, (h, a) in actual.items():
                if (period, "total") not in projection.means:
                    continue
                self._miss((period, "team"), h - projection.means[(period, "home")])
                self._miss((period, "team"), a - projection.means[(period, "away")])
                self._miss((period, "total"), h + a - projection.means[(period, "total")])
                self._miss((period, "margin"), h - a - projection.means[(period, "margin")])
        for team, scored, allowed in ((game.home_id, game.home_points, game.away_points),
                                      (game.away_id, game.away_points, game.home_points)):
            self.history.setdefault(team, []).append((game.season, game.possessions, scored, allowed))
        parts = None
        if game.boxes:
            home = _factor_parts(game.boxes[0], game.boxes[1], game.possessions)
            away = _factor_parts(game.boxes[1], game.boxes[0], game.possessions)
            self.factor_history.setdefault(game.home_id, []).append((game.season, home, away))
            self.factor_history.setdefault(game.away_id, []).append((game.season, away, home))
            parts = (home, away)
        self._add_to_league(game, parts)
        # Form: the margin against the ratings alone, so form never feeds on itself.
        miss = None if projection is None else (game.home_points - game.away_points) - projection.base_margin
        competition = projection.competition if projection is not None else ""
        for team, other, venue, sign in ((game.home_id, game.away_id, "home", 1), (game.away_id, game.home_id, "away", -1)):
            self.form.add(team, FormGame(game.start_time, game.season, competition,
                                         "neutral" if game.neutral else venue, other,
                                         sign * (game.home_points - game.away_points),
                                         None if miss is None else sign * miss))

    def _miss(self, key, value):
        self.residuals.setdefault(key, deque(maxlen=RESIDUAL_WINDOW)).append(value)


def walk(competition, games, settings=DEFAULT_SETTINGS, before=None):
    """One league alone: feed its games (oldest first) to a new Model, projecting each just before adding it.

    Yields (model, game, projection made before the game). Stops at the first game
    that starts at or after `before` (ISO time), so the model knows only earlier games.
    """
    for _competition, model, game, projection in walk_all({competition: games}, {competition: settings}, before):
        yield model, game, projection


def walk_all(games_by_competition, settings_by_competition=None, before=None):
    """Every league's games together in date order, each league with its own Model but one shared Form
    (so a EuroCup game on Wednesday counts for Saturday's Greek league game).

    Yields (competition, model, game, projection made before the game).
    """
    settings = settings_by_competition or LEAGUE_SETTINGS
    form = Form()
    models = {c: Model(settings.get(c, DEFAULT_SETTINGS), form) for c in games_by_competition}
    merged = sorted(((g.start_time, c, g.game_id, g) for c, games in games_by_competition.items() for g in games),
                    key=lambda x: x[:3])
    for start, competition, _id, game in merged:
        if before is not None and start >= before:
            break
        model = models[competition]
        projection = model.project(competition, game.season, game.home_id, game.away_id, game.neutral, start)
        yield competition, model, game, projection
        model.add(game, projection)


def load_all_games(competition=None):
    """{league: its games} for every league replayed together with `competition` (default: the European ones)."""
    return {name: load_games(name) for name in league_group(competition)}


def models_before(before=None, settings_by_competition=None, games_by_competition=None):
    """{competition: Model} after every played game that started before `before`, in every European league."""
    games = games_by_competition if games_by_competition is not None else load_all_games()
    return _replay(games, settings_by_competition or LEAGUE_SETTINGS, before)[0]


# A replay of every game takes seconds, too slow for each page view on the public site. The replays
# are kept until the database file changes, and every upcoming game shares one: the key is the last
# played game before tip-off, not the tip-off itself.
# Ten results: every league's games, the players' lines, the team and player replays of two dates, and the
# Projections tab's replay with its record per league (analysis/round_projections). With fewer, one page's
# results would push each other out and be made again on every view.
_cache = Cache(10)
_nba_cache = Cache(10)  # the NBA's own, so the two groups never push each other's out


def cache_for(competition=None):
    return _nba_cache if competition == NBA else _cache


def clear_cache():
    _cache.clear()
    _nba_cache.clear()


def cached_games(competition=None):
    """load_all_games(competition), kept while the database is unchanged."""
    return cache_for(competition).get("games", lambda: load_all_games(competition))


def last_game_before(before, competition=None):
    """The start of the last played game before `before` ("" before the first one), in the league's group."""
    return max((g.start_time for games in cached_games(competition).values() for g in games if g.start_time < before),
               default="")


def cached_replay(before, competition=None):
    """(models_before(before), {game_id: (projected possessions, projected home margin)}) with the league
    settings, reusing a replay while the database is unchanged. competition: any league of the group to replay."""
    last = last_game_before(before, competition)
    # Every game that started at or before `last` and nothing later: the same games as `before`.
    return cache_for(competition).get(("replay", last), lambda: _replay(
        cached_games(competition), LEAGUE_SETTINGS, last + "~" if last else ""))


def cached_models_before(before, competition=None):
    return cached_replay(before, competition)[0]


def _replay(games, settings, before):
    """The same walk as walk_all, keeping the models: (models, {game_id: (possessions, home margin)} as
    projected before each game, which the player model's own replay needs)."""
    form = Form()
    models = {c: Model(settings.get(c, DEFAULT_SETTINGS), form) for c in games}
    merged = sorted(((g.start_time, c, g.game_id, g) for c, gs in games.items() for g in gs), key=lambda x: x[:3])
    expected = {}
    for start, competition, _id, game in merged:
        if before is not None and start >= before:
            break
        model = models[competition]
        projection = model.project(competition, game.season, game.home_id, game.away_id, game.neutral, start,
                                   spreads=False)
        if projection is not None:
            expected[game.game_id] = (projection.possessions, projection.means[("game", "margin")])
        model.add(game, projection)
    return models, expected


def model_before(competition, before=None, settings=DEFAULT_SETTINGS, games=None):
    """One league's Model after its games before `before`. With `games`, that league alone;
    otherwise every league is walked, so form and rest include the other leagues' games."""
    if games is not None:
        return _replay({competition: games}, {competition: settings}, before)[0][competition]
    return _replay(load_all_games(competition), LEAGUE_SETTINGS, before)[0][competition]
