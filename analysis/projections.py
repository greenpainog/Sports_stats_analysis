"""Game projections, as suggestions: each team's points, the total, the margin and
the winner, with the chance of any line and the stats behind it.

The method (Projection.method says it in words):
1. Ratings from each team's earlier games only (nothing after tip-off): offence =
   points scored per 100 possessions, defence = points allowed per 100, and
   possessions per game. A game counts half as much every `half_life` games back,
   a game from an earlier season `previous_season_weight` as much, and
   `prior_games` games of league-average play are mixed in, so a few games can't
   swing a rating.
2. Expected possessions = home possessions x away possessions / league average.
3. Expected points per 100 = own offence + the opponent's defence - the league
   average, plus half the league's home edge at home (minus half away).
   Points = that x possessions / 100. Halves and quarters (Euroleague, EuroCup):
   the league's share of points in that period.
4. The chance of a line comes from a normal curve around the projection, as wide
   as the model's own misses in the league's earlier games (their standard
   deviation). So a line's probability is only as good as those past misses say.

The app never claims these are certain: they are suggestions, with their reasons
(analysis/edges.py) and the backtest's record (eval/backtest_projections.py).
"""
import math
from collections import deque
from dataclasses import dataclass, field

from analysis.advanced import possessions
from analysis.stat_query import COMPETITIONS, QueryError
from database.db import get_connection

POSSESSION_STATS = ("points", "fg2_attempted", "fg3_attempted", "offensive_rebounds", "turnovers", "ft_attempted")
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
# Team-games used for the league averages (about a season of one league).
LEAGUE_WINDOW = 400


@dataclass(frozen=True)
class Settings:
    """The model's knobs, picked by the backtest on older seasons (see eval/backtest_projections.py)."""

    half_life: float = 12  # games: a game this many games back counts half
    previous_season_weight: float = 0.5
    prior_games: float = 6  # games of league-average play mixed into every rating


DEFAULT_SETTINGS = Settings()
# Picked by `python -m eval.backtest_projections --tune` on the seasons before 2026-27
# (EuroCup had only 2025-26 to pick on).
LEAGUE_SETTINGS = {
    "euroleague": Settings(half_life=25, previous_season_weight=0.25, prior_games=6),
    "eurocup": Settings(half_life=6, previous_season_weight=0.25, prior_games=3),
    "greek_league": Settings(half_life=12, previous_season_weight=0.5, prior_games=3),
}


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


def load_games(competition):
    """Every played game of the league with box scores, oldest first."""
    if competition not in COMPETITIONS:
        raise QueryError(f"competition must be one of {', '.join(COMPETITIONS)}.")
    code = COMPETITIONS[competition]
    conn = get_connection()
    try:
        games = conn.execute(
            """SELECT g.id, s.name, g.start_time, g.home_team_id, g.away_team_id, COALESCE(g.is_neutral_venue, 0),
                      g.home_score, g.away_score
               FROM games g JOIN seasons s ON s.id = g.season_id JOIN competitions c ON c.id = s.competition_id
               WHERE c.source_competition_id = ? AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL
               ORDER BY g.start_time, g.id""", (code,)).fetchall()
        rows = conn.execute(
            f"""SELECT gs.game_id, gs.team_id, gs.stat_name, gs.period, gs.stat_value
                FROM game_stats gs JOIN games g ON g.id = gs.game_id JOIN seasons s ON s.id = g.season_id
                JOIN competitions c ON c.id = s.competition_id
                WHERE c.source_competition_id = ? AND gs.entity_type = 'team'
                  AND ((gs.period = 'match' AND gs.stat_name IN ({','.join('?' * len(POSSESSION_STATS))}))
                       OR (gs.stat_name = 'points' AND gs.period IN ('q1', 'q2', 'q3', 'q4')))""",
            (code, *POSSESSION_STATS)).fetchall()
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
        played.append(Played(game_id, season, start, home_id, away_id, bool(neutral),
                             home_score, away_score, poss, periods))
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
    suggestions: list = field(default_factory=list)  # Line, filled by suggest()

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


# --- The walk through a league's games ---------------------------------------

class Model:
    """Ratings and past misses, updated game by game in date order."""

    def __init__(self, settings=DEFAULT_SETTINGS):
        self.settings = settings
        self.history = {}  # team_id -> [(season, possessions, points for, points against)]
        self.recent = deque(maxlen=LEAGUE_WINDOW // 2)  # Played, for the league averages
        self.residuals = {}  # (period, part) -> deque of actual - projected

    def league(self):
        games = [g for g in self.recent]
        if not games:
            return None
        points = sum(g.home_points + g.away_points for g in games) / (2 * len(games))
        poss = sum(g.possessions for g in games) / len(games)
        rating = 100 * points / poss
        venue = [g for g in games if not g.neutral]
        edge = sum(100 * (g.home_points - g.away_points) / g.possessions for g in venue) / len(venue) if venue else 0
        edge *= len(venue) / (len(venue) + 100)  # shrink toward no edge while there are few games
        with_periods = [g for g in games if g.periods]
        shares = {}
        if len(with_periods) >= 20:
            full = sum(g.home_points + g.away_points for g in with_periods)
            for period in PERIODS[1:]:
                shares[period] = sum(sum(g.periods[period]) for g in with_periods) / full
        return League(points, poss, rating, edge, shares, len(games))

    def rating(self, team_id, season, league):
        s = self.settings
        weight_sum = poss_w = for_w = against_w = 0.0
        this, earlier = 0, 0
        for age, (game_season, poss, scored, allowed) in enumerate(reversed(self.history.get(team_id, []))):
            same = game_season == season
            this, earlier = this + same, earlier + (not same)
            w = 0.5 ** (age / s.half_life) * (1 if same else s.previous_season_weight)
            weight_sum += w
            poss_w += w * poss
            for_w += w * scored
            against_w += w * allowed
        k = s.prior_games
        prior_points, prior_poss = k * league.points, k * league.possessions
        return Rating(team_id, 100 * (for_w + prior_points) / (poss_w + prior_poss),
                      100 * (against_w + prior_points) / (poss_w + prior_poss),
                      (poss_w + prior_poss) / (weight_sum + k), this, earlier)

    def sd(self, key):
        misses = self.residuals.get(key)
        if not misses or len(misses) < MIN_RESIDUALS:
            return None
        mean = sum(misses) / len(misses)
        return math.sqrt(sum((m - mean) ** 2 for m in misses) / (len(misses) - 1))

    def project(self, competition, season, home_id, away_id, neutral=False):
        league = self.league()
        if league is None:
            return None
        home, away = self.rating(home_id, season, league), self.rating(away_id, season, league)
        poss = home.possessions * away.possessions / league.possessions
        edge = 0 if neutral else league.home_edge
        home_points = (home.offence + away.defence - league.rating + edge / 2) * poss / 100
        away_points = (away.offence + home.defence - league.rating - edge / 2) * poss / 100
        means = {}
        for period in ("game", *league.shares):
            share = 1 if period == "game" else league.shares[period]
            h, a = home_points * share, away_points * share
            means.update({(period, "home"): h, (period, "away"): a, (period, "total"): h + a,
                          (period, "margin"): h - a})
        # Team points pool both teams' misses (home and away miss about the same).
        sds = {key: self.sd((key[0], "team") if key[1] in ("home", "away") else key) for key in means}
        return Projection(competition, season, home, away, league, neutral, poss, means, sds, self.settings)

    def add(self, game, projection=None):
        """Record a played game; with its projection, the misses too."""
        if projection is not None:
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
        self.recent.append(game)

    def _miss(self, key, value):
        self.residuals.setdefault(key, deque(maxlen=RESIDUAL_WINDOW)).append(value)


def walk(competition, games, settings=DEFAULT_SETTINGS, before=None):
    """Feed games (oldest first) to a new Model, projecting each one just before adding it.

    Yields (model, game, projection made before the game). Stops at the first game
    that starts at or after `before` (ISO time), so the model knows only earlier games.
    """
    model = Model(settings)
    for game in games:
        if before is not None and game.start_time >= before:
            break
        projection = model.project(competition, game.season, game.home_id, game.away_id, game.neutral)
        yield model, game, projection
        model.add(game, projection)


def model_before(competition, before=None, settings=DEFAULT_SETTINGS, games=None):
    """The Model after every played game of the league that started before `before` (all of them by default)."""
    model = Model(settings)
    for game in games if games is not None else load_games(competition):
        if before is not None and game.start_time >= before:
            break
        model.add(game, model.project(competition, game.season, game.home_id, game.away_id, game.neutral))
    return model
