"""Player projections, as suggestions: each player's minutes and stats in a game, and the chance of any line.

The model (the "minutes x output" plan, with absences and the opponent):

1. Minutes: a weighted average of his minutes in his earlier games. A game counts half as much
   every `minutes_half_life` of his games back. Games in another league, an earlier season or for
   another team count less (`other_league_minutes`, `previous_season`, `other_team_minutes`), so a
   Euroleague club's Greek league minutes come mostly from its Greek league games, where the rule
   on Greek players shapes the rotation. `minutes_prior_games` games of the league's average
   minutes are mixed in, so one game can't decide a newcomer's minutes.
2. Output per possession on the floor, for each counted stat (2PM, 2PA, 3PM, 3PA, FTM, FTA,
   rebounds, assists, steals, blocks, turnovers): his weighted totals over his weighted possessions
   on the floor (his share of the team's minutes x the game's possessions). Same idea, with
   `rate_half_life` (output settles more slowly than minutes) and `prior_possessions` of the
   league's average for his position mixed in.
3. Pace: possessions on the floor = minutes / 40 x the game's pace. The pace is the usual pace of
   his games, moved `pace_weight` of the way to the team model's expected possessions for this
   game (analysis/projections.py), so a run-and-gun matchup lifts every counting stat.
   Points = 2 x 2PM + 3 x 3PM + FTM; the combos (points + rebounds + assists and the pairs) are sums.
4. The chance of a line: a negative binomial curve (a count curve that may be wider than the
   Poisson's) with the projection as its mean. Its spread has two parts: the stat's own
   game-to-game noise at that mean, and the uncertainty in his minutes (he may play 18 or 32).
   Both are scaled to the model's own past misses in that league, as the team model's lines are,
   so a chance is only as good as those misses say. Lines with points in them still came in less
   often than the curve said (points come in 2s and 3s, a lumpier count than the curve assumes), so
   each market's chance is pulled toward 50-50 by its CHANCE_SHRINK, fitted on the older seasons.
5. Absences (PlayerModel.project_team): a regular who misses the game (REGULAR_MINUTES or more projected)
   leaves minutes and output behind, weighted by his presence: how often he played in the team's recent
   games in this league this season (decayed like minutes). After weeks out his teammates' recent games
   already show it, so little is left to move. `absence_minutes` of what he leaves goes to the teammates
   who play, more to his position (SAME_POSITION) and to players with room for more minutes (none past
   MAX_MINUTES). `absence_replacement` of that share goes instead to the teammates who come on when he sits:
   from this season's play-by-play for the team (any league, so a Greek league game uses the club's Euroleague
   or EuroCup minutes), how much more of the floor time each teammate has with him on the bench than with
   him on it. Then `absence_rates` of the output his replacements' extra minutes don't cover (his shots,
   rebounds, assists...) is shared out in proportion to what each teammate already does: every teammate's
   output per possession of that stat goes up by the same share, and made shots follow attempts, so
   shooting percentages don't change. Before tip-off the missing are the injury report's "out" (or the
   page's "what if he's out"); in the backtest, the regulars who didn't play, as if the report was right.
6. The opponent (PlayerModel.opponent_factors): for every team, what opposing players got against it next to
   what they usually get (each one's own output per possession before the game x his possessions that game),
   for every counted stat: so a team that faced good shooters isn't blamed for their usual threes. Its
   games fade with `opponent_half_life`, its other league this season counts `opponent_other_league`, and
   `opponent_prior` expected counts of "as usual" are mixed in (a few games say little). Then by position:
   what guards, forwards or centers got against it, with `position_prior` of the team's record against
   everyone mixed in. His output per possession x that factor, `opponent_weight` of it. His own games
   against the opponent (`h2h_weight`) didn't help in the backtest: the page lists them as a reason.
7. Blowout risk (PlayerModel.blowout_share): when the team model expects a lopsided game, starters tend to sit
   the end of it. So a share of each player's minutes above `blowout_pivot` comes off: `blowout_weight` per
   point of the expected margin above `blowout_from`, at most `blowout_cap`; the underdog's share is
   `blowout_underdog` of that. His output per possession stays: fewer minutes, fewer points. Reserves stay as
   they are: raising their minutes did worse (those who get the garbage time are often players the model
   doesn't project at all).

Projections are for a player who plays: bookmakers void a player's line when he doesn't.
The backtest (eval/backtest_player_projections.py) says how they did.
"""
import json
import math
from collections import deque
from dataclasses import dataclass, field

from analysis.projections import cache_for, cached_games, cached_replay, last_game_before, walk_all
from analysis.stat_query import LEAGUE_PAGES
from database.db import NBA, get_connection

# Counted stats: each gets an output per possession on the floor.
COUNTED = ("fg2_made", "fg2_attempted", "fg3_made", "fg3_attempted", "ft_made", "ft_attempted",
           "total_rebounds", "assists", "steals", "blocks", "turnovers")
# Markets built from counted stats ({stat: multiplier}); points from the made shots.
SINGLE = {
    "points": {"fg2_made": 2, "fg3_made": 3, "ft_made": 1},
    "rebounds": {"total_rebounds": 1},
    "assists": {"assists": 1},
    "threes": {"fg3_made": 1},
    "threes_attempted": {"fg3_attempted": 1},
    "twos": {"fg2_made": 1},
    "twos_attempted": {"fg2_attempted": 1},
    "free_throws": {"ft_made": 1},
    "free_throws_attempted": {"ft_attempted": 1},
    "steals": {"steals": 1},
    "blocks": {"blocks": 1},
    "turnovers": {"turnovers": 1},
}
# Combos: sums of single markets.
COMBOS = {
    "pra": ("points", "rebounds", "assists"),
    "points_rebounds": ("points", "rebounds"),
    "points_assists": ("points", "assists"),
    "rebounds_assists": ("rebounds", "assists"),
}
MARKETS = (*SINGLE, *COMBOS)
MARKET_NAMES = {
    "points": "Points", "rebounds": "Rebounds", "assists": "Assists", "threes": "3-pointers made",
    "threes_attempted": "3-point attempts", "twos": "2-pointers made", "twos_attempted": "2-point attempts",
    "free_throws": "Free throws made", "free_throws_attempted": "Free-throw attempts", "steals": "Steals",
    "blocks": "Blocks", "turnovers": "Turnovers", "pra": "Points + rebounds + assists",
    "points_rebounds": "Points + rebounds", "points_assists": "Points + assists",
    "rebounds_assists": "Rebounds + assists",
}
GAME_MINUTES = 40
POSITIONS = ("Guard", "Forward", "Center")
ALLOWS_MARKETS = ("points", "rebounds", "assists", "threes")  # the page's "what the opponent allows"
MISS_WINDOW = 6000  # player-games of misses kept per league and market
MIN_MISSES = 300  # needed before a line gets a chance
MISS_MIN_MINUTES = 10  # only projections of this many minutes or more feed the spread
DISPERSION_LIMITS = (0.3, 10.0)
RANGE = (0.1, 0.9)  # the range shown: 10th to 90th percentile
# A market's chance becomes 0.5 + shrink x (chance - 0.5). Picked by `python -m eval.backtest_player_projections
# --tune` on the seasons before 2026-27 (the lowest log loss of the over at the player's season average).
CHANCE_SHRINK = {
    "points": 0.8, "rebounds": 0.95, "assists": 0.9, "threes": 1.0, "threes_attempted": 1.0, "twos": 1.0,
    "twos_attempted": 0.9, "free_throws": 0.9, "free_throws_attempted": 0.85, "steals": 0.9, "blocks": 0.95,
    "turnovers": 1.0, "pra": 0.85, "points_rebounds": 0.8, "points_assists": 0.8, "rebounds_assists": 1.0,
}

# Picks (analysis/game_player_picks.py) are judged at the bookmakers' real lines only (real_line_pick): the model
# gives a side PICK_FROM or more, and is within PICK_MAX_GAP of the chance in the bookmaker's own prices. A wider
# gap is nearly always something the model doesn't know (a new role, a teammate out): on 2026-12-27 its widest gaps
# over 12 games were Keaton Wallace 6.6 points against a line of 9.5 and Micah Peavy 3.8 against 7.5.
# season_average_pick is the backtest's stand-in, because no real lines of past games are at hand: the half point
# next to his season average. The page shows none of these. A side there needs the projection to move
# PICK_MIN_MOVE spreads from that average its way (else it's only the curve's shape: "under 1.5 threes" for a 1.04
# shooter) and PICK_FROM or more. On the backtest (--tune seasons 2024-26, test 2026-27) those came in 65.7% and
# 67.2%, where the model said 65.4% and 66.1% (with blowout risk; before it 65.8% and 67.4%, said 65.3% and 66.1%,
# on fewer picks; before the opponent 66.5% and 68.7%, said 64.8% and 65.7%).
PICK_MARKETS = ("points", "rebounds", "assists", "threes", "pra", "points_rebounds", "points_assists",
                "rebounds_assists")
PICK_FROM = 0.60
PICK_MAX_GAP = 0.10  # between the model's chance and the bookmaker's
PICK_MIN_PRICE = 1.30  # a real side paying less is too obvious
PICK_MIN_MOVE = 0.2
PICK_MIN_LINE = 1.5  # an "under 0.5" is too obvious to price
PICK_MIN_MINUTES = 15  # projected

# Absences (point 5 above). Picked on the backtest's older seasons (2024-26), held on 2026-27 (2026-12-13):
# against no absences, the average miss over the season-average baseline went 0.982 -> 0.980 on the older
# seasons and 0.974 -> 0.973 on 2026-27, and the picks with a teammate missing came in more often in every
# league (2026-27: Euroleague 65.9% -> 69.4%, EuroCup 66.0% -> 68.7%, Greek league 67.8% -> 69.3%).
# Handing out all of his minutes, or sharing his shots, rebounds and assists too, made every league worse.
REGULAR_MINUTES = 10  # a missing player counts from this many projected minutes
# The backtest's missing: regulars who played this share of the team's recent games. Lower (0.2-0.6) counted
# the 13th-16th men of a Euroleague roster who sit by turns, whose places are taken by others already projected.
MIN_PRESENCE = 0.8
MAX_MINUTES = 38  # a teammate's absence pushes nobody past this (of 40; in the NBA settings.max_minutes)
SAME_POSITION = 100.0  # his minutes go this many times more to his own position: almost all (tried 1, 2, 4, 8)
MADE_FOLLOWS = {"fg2_made": "fg2_attempted", "fg3_made": "fg3_attempted", "ft_made": "ft_attempted"}


@dataclass(frozen=True)
class PlayerSettings:
    """The model's knobs. The defaults were picked by `python -m eval.backtest_player_projections --tune` on the
    seasons before 2026-27; it changed four of the starting guesses (minutes half-life 8 -> 4, other league's
    minutes 0.3 -> 0.1 and output 0.7 -> 0.4, league-average minutes 1 -> 0.5 games). Pace at 0 or 0.5 did worse."""

    minutes_half_life: float = 4  # his games: a game this many of his games back counts half
    rate_half_life: float = 30
    other_league_minutes: float = 0.1  # a game in another league counts this much for minutes
    other_league_rates: float = 0.4  # ... and for output per possession
    previous_season: float = 0.5  # per season back
    other_team_minutes: float = 0.3  # a game for another team (before a move)
    other_team_rates: float = 0.7
    minutes_prior_games: float = 0.5  # games of the league's average minutes mixed in
    minutes_sd_prior_games: float = 5.0  # games of the league's minutes spread mixed into his own
    prior_possessions: float = 60.0  # possessions of his position's league average output mixed in
    pace_weight: float = 1.0  # 0: his games' usual pace; 1: the team model's pace for this game
    absence_minutes: float = 0.25  # share of a missing regular's minutes handed to the teammates who play
    absence_rates: float = 0.0  # share of the output his replacements don't cover handed to them (worse at 0.25+)
    # Who comes on when he sits (2026-12-18, older seasons, then held on 2026-27): half of his handed-out minutes
    # by that, half by position. With a teammate missing, the average miss over the season-average baseline went
    # 0.9773 -> 0.9765 on the older seasons and 0.9700 -> 0.9688 on 2026-27 (0.25 and 0.75 gained too; 1.0 did
    # worse on the older seasons). Moving teammates' shots, rebounds and assists by how they did in the minutes he
    # sat did worse at every weight and prior tried: with him on the bench they mostly face the other team's bench.
    absence_replacement: float = 0.5
    # The opponent (point 6 of the module's notes). Priors are in expected counts (made threes, rebounds...).
    # Picked on the older seasons (2024-26), held on 2026-27 (2026-12-13): the average miss over the season-average
    # baseline went 0.9802 -> 0.9782 on the older seasons and 0.9727 -> 0.9699 on 2026-27. By position helped a
    # little, mixed in heavily (position_prior 300-500; 20-150, or none, did worse); weight 0.5-0.75 and priors of
    # 20-50 or 300+ did worse; half-life 8 worse, 30 the same; the other league at 0 worse, 1 the same.
    opponent_weight: float = 1.0  # 0: off; 1: the whole of what the opponent allows, after its priors
    opponent_prior: float = 150.0  # expected counts of "as usual" mixed into what a team allows
    position_prior: float = 500.0  # ... of the team's record against everyone mixed into its record by position
    opponent_half_life: float = 15  # the team's games: a game this many back counts half
    opponent_other_league: float = 0.5  # what it allowed in its other league this season counts this much
    # His own games against this opponent this season, after h2h_prior. Worse at h2h_prior 10-30, no change at
    # 100-300: off.
    h2h_weight: float = 0.0
    h2h_prior: float = 100.0  # expected counts of the opponent factor mixed into his games against them
    # Blowout risk (point 7 of the module's notes). Picked on the older seasons, held on 2026-27 (2026-12-13): the
    # average miss over the season-average baseline went 0.9782 -> 0.9767 on the older seasons and 0.9699 -> 0.9691
    # on 2026-27; starters (25+ minutes) in games expected to go 12+ either way were projected 2.4 minutes too many,
    # now 0.3 (0.5 on 2026-27). Weight 0.01 or 0.03, from 0, 3 or 8 points and pivots of 15-21 did worse or no
    # better; a cap of 0.25 and the underdog's share at 0.5-0.75 changed nothing worth keeping.
    blowout_from: float = 5.0  # points of expected margin before anything moves
    blowout_weight: float = 0.02  # share of his minutes above blowout_pivot, per point of margin above blowout_from
    blowout_pivot: float = 18.0  # minutes: the share of his minutes above this comes off
    blowout_cap: float = 0.5
    blowout_underdog: float = 1.0  # the underdog's share, x the favourite's
    game_minutes: float = GAME_MINUTES  # a game without overtime: 40 in Europe
    max_minutes: float = MAX_MINUTES
    # {market: a chance's pull toward 50-50} of this league's own (None: CHANCE_SHRINK).
    chance_shrink: dict | None = field(default=None, hash=False, compare=False)

    def shrink(self, market):
        return (CHANCE_SHRINK if self.chance_shrink is None else self.chance_shrink).get(market, 1.0)


DEFAULT_SETTINGS = PlayerSettings()
# The NBA's own, picked on 2024-26 as Europe's were (python -m eval.backtest_player_projections --nba): the miss
# against the season-average baseline went from 0.9683 to 0.9665 of it, and on 2026-27 from 0.9816 to 0.9778. Who comes on when he sits (the
# play-by-play) and more of his minutes for his teammates (absence_minutes) took it to 0.9649 and 0.9755.
NBA_SETTINGS = PlayerSettings(
    game_minutes=48, max_minutes=40, minutes_half_life=3, minutes_prior_games=0.25, blowout_weight=0.01,
    absence_minutes=0.35,
    chance_shrink={
        "points": 0.9, "rebounds": 0.95, "assists": 1.0, "threes": 1.0, "threes_attempted": 1.0, "twos": 1.0,
        "twos_attempted": 0.95, "free_throws": 0.9, "free_throws_attempted": 0.85, "steals": 0.95, "blocks": 0.95,
        "turnovers": 1.0, "pra": 0.9, "points_rebounds": 0.9, "points_assists": 0.9, "rebounds_assists": 1.0})


def settings_for(competition):
    return NBA_SETTINGS if competition == NBA else DEFAULT_SETTINGS


@dataclass
class PlayerLine:
    """One player's played game."""

    game_id: int
    team_id: int
    player_id: int
    minutes: float
    counts: dict  # COUNTED -> value
    possessions: float  # his possessions on the floor (estimated)
    game_possessions: float  # the game's possessions (each team)


def season_number(season):
    return int(season[:4])


def market_value(market, counts):
    """A market's number from a {counted stat: value} line."""
    if market in COMBOS:
        return sum(market_value(part, counts) for part in COMBOS[market])
    return sum(m * counts.get(stat, 0) for stat, m in SINGLE[market].items())


def _nb_cdf_terms(mean, variance, up_to):
    """P(X = 0..up_to) for a negative binomial with this mean and variance (Poisson when not wider)."""
    if mean <= 0:
        return [1.0] + [0.0] * up_to
    if variance <= mean * 1.0001:
        p = math.exp(-mean)
        terms = [p]
        for k in range(up_to):
            p *= mean / (k + 1)
            terms.append(p)
        return terms
    r = mean * mean / (variance - mean)
    q = mean / variance  # chance of a "success" per trial
    p = math.exp(r * math.log(q))
    terms = [p]
    for k in range(up_to):
        p *= (k + r) / (k + 1) * (1 - q)
        terms.append(p)
    return terms


def chance_over(mean, variance, line):
    """P(X > line) for a count X with this mean and variance (negative binomial)."""
    if line < 0:
        return 1.0
    below = sum(_nb_cdf_terms(mean, variance, math.floor(line)))
    return min(1.0, max(0.0, 1 - below))


def quantile(mean, variance, share):
    """The smallest count k with P(X <= k) >= share."""
    limit = int(mean + 12 * math.sqrt(max(variance, mean, 1)) + 10)
    total = 0.0
    for k, p in enumerate(_nb_cdf_terms(mean, variance, limit)):
        total += p
        if total >= share:
            return k
    return limit


@dataclass
class PlayerProjection:
    player_id: int
    team_id: int
    competition: str
    season: str
    position: str | None
    minutes: float
    minutes_sd: float | None  # the minutes' spread (calibrated), None before enough misses
    pace: float  # the game's possessions used
    possessions: float  # his expected possessions on the floor
    games: int  # his earlier games this season, every league
    league_games: int  # ... in this league
    means: dict  # market -> projected number
    variances: dict  # market -> variance (None: not enough past misses yet)
    settings: PlayerSettings = DEFAULT_SETTINGS
    # For the spread's fit: per market (conditional variance before scaling, minutes part before scaling).
    parts: dict = field(default_factory=dict)
    # Moved by teammates' absences: {"minutes": minutes added, "factors": {stat: output per possession x},
    # "absent": [player ids]}; None when nobody counted was missing.
    absence: dict | None = None
    own_rates: dict | None = None  # his output per possession before the opponent and absences (COUNTED)
    # The opponent: {"team_id", "factors": {stat: x}, "games": its games seen, "h2h_games": his games against
    # it this season, "without": {market: the projection without the opponent}}; None when off or unknown.
    opponent: dict | None = None
    # Blowout risk: {"margin": his team's expected margin, "share": of his minutes above blowout_pivot, "minutes":
    # the minutes taken off (negative)}; None when nothing comes off (not lopsided, or he plays blowout_pivot or less).
    blowout: dict | None = None

    def chance(self, market, line, side="over", shrink=None):
        """The model's chance that `side` of `line` wins, or None when the spread isn't known yet.
        shrink: {market: pull toward 50-50}, the league's own by default ({} for the curve's own chance)."""
        variance = self.variances.get(market)
        if variance is None:
            return None
        over = chance_over(self.means[market], variance, line)
        over = 0.5 + (self.settings.shrink(market) if shrink is None else shrink.get(market, 1.0)) * (over - 0.5)
        return over if side == "over" else 1 - over

    def range(self, market):
        """(low, high): the 10th and 90th percentiles, or None."""
        variance = self.variances.get(market)
        if variance is None:
            return None
        return tuple(quantile(self.means[market], variance, share) for share in RANGE)


def season_average_pick(projection, market, average, shrink=None):
    """(side, line, chance) when the stats back a side of the line next to his season average, else None.

    The line is the half point next to the average (2.5 for 2.3); an average of exactly n is judged at
    over n + 0.5 and under n - 0.5 (n itself would be a push). The side is the way the projection moved."""
    variance = projection.variances.get(market)
    if variance is None or average is None or projection.minutes < PICK_MIN_MINUTES:
        return None
    move = (projection.means[market] - average) / math.sqrt(max(variance, 1e-9))
    if abs(move) < PICK_MIN_MOVE:
        return None
    whole = abs(average - round(average)) < 1e-9
    if move > 0:
        line = round(average) + 0.5 if whole else math.floor(average) + 0.5
        side = "over"
    else:
        line = round(average) - 0.5 if whole else math.floor(average) + 0.5
        side = "under"
    chance = projection.chance(market, line, side, shrink)
    if line < PICK_MIN_LINE or chance < PICK_FROM:
        return None
    return side, line, chance


def fair_over(over_price, under_price):
    """The over's chance in a bookmaker's two prices, his margin taken out; None without both."""
    if not over_price or not under_price:
        return None
    over, under = 1 / over_price, 1 / under_price
    return over / (over + under)


@dataclass
class LinePick:
    """A side of a bookmaker's real line that the model backs."""

    side: str  # 'over' or 'under'
    line: float
    chance: float  # the model's
    book_chance: float  # in the bookmaker's own prices, his margin taken out
    bookmaker: str
    price: float

    @property
    def matches(self):
        """False: too far from the bookmaker to be trusted."""
        return self.chance - self.book_chance <= PICK_MAX_GAP + 1e-9


def real_line_pick(projection, market, offers):
    """The LinePick the model backs most among the bookmakers' lines ({bookmaker, line, over_price, under_price}),
    or None. If it is far from any bookmaker who prices this market, that one is returned: check `matches`."""
    if projection.variances.get(market) is None or projection.minutes < PICK_MIN_MINUTES:
        return None
    backed = []
    for offer in offers:
        fair = fair_over(offer["over_price"], offer["under_price"])
        if fair is None or float(offer["line"]).is_integer():  # one side only, or a line that can push
            continue
        for side, book in (("over", fair), ("under", 1 - fair)):
            chance = projection.chance(market, offer["line"], side)
            if chance >= PICK_FROM:
                backed.append(LinePick(side, offer["line"], chance, book, offer["bookmaker"], offer[f"{side}_price"]))
    far = [p for p in backed if not p.matches]
    if far:
        return max(far, key=lambda p: p.chance - p.book_chance)
    return max((p for p in backed if p.price >= PICK_MIN_PRICE), key=lambda p: (p.chance, p.price), default=None)


@dataclass
class Absence:
    """A missing regular, as the model counts him."""

    player_id: int
    presence: float  # share of the team's recent games here he played (decayed like minutes)
    minutes: float  # his projected minutes
    missing: float  # presence x minutes: what his teammates' recent games don't already show
    points: float = 0.0  # his projected points if he played (the team model's absences use it)


@dataclass
class _Base:
    """A player's projection before teammates' absences: minutes, their variance, pace and output per possession."""

    player_id: int
    team_id: int
    competition: str
    season: str
    position: str | None
    minutes: float
    minutes_var: float
    pace: float
    rates: dict  # COUNTED -> per possession on the floor, the opponent's factors applied
    own_rates: dict = None  # ... before the opponent
    opponent: dict = None  # {"team_id", "factors", "games", "h2h_games"} or None


class _Misses:
    """The last MISS_WINDOW misses of one kind, with running totals of each part (adding thousands of
    misses again for every projection would take minutes per walk)."""

    def __init__(self, size):
        self.items = deque()
        self.size = size
        self.totals = None

    def __len__(self):
        return len(self.items)

    def append(self, item):
        if self.totals is None:
            self.totals = [0.0] * len(item)
        self.items.append(item)
        for i, value in enumerate(item):
            self.totals[i] += value
        if len(self.items) > self.size:
            for i, value in enumerate(self.items.popleft()):
                self.totals[i] -= value


class _History:
    """One player's games, as decayed sums per (league, season, team) bucket."""

    def __init__(self):
        self.count = 0  # games added
        self.buckets = {}  # (competition, season, team_id) -> [last index, minutes sums, rate sums]


class PlayerModel:
    """Every player's history, updated game by game in date order."""

    def __init__(self, settings=DEFAULT_SETTINGS):
        self.settings = settings
        self.minutes_decay = 0.5 ** (1 / settings.minutes_half_life)
        self.rate_decay = 0.5 ** (1 / settings.rate_half_life)
        self.players = {}  # player_id -> _History
        self.positions = {}  # player_id -> position
        self.league_rates = {}  # (competition, position) -> [possessions, *COUNTED totals]
        self.league_minutes = {}  # competition -> [games, minutes, minutes squared]
        self.season_games = {}  # (player_id, season) -> {competition: games}
        self.minute_misses = {}  # competition -> _Misses of (squared miss, unscaled variance)
        self._spreads = {}  # competition -> _spread()'s answer until the next game with misses is added
        self.misses = {}  # (competition, market) -> _Misses of (squared miss, minutes part, base variance)
        self.team_games = {}  # (team_id, competition, season) -> [decayed games, {player_id: decayed games played}]
        self.last_team = {}  # player_id -> the team of his latest game
        self.opponent_decay = 0.5 ** (1 / settings.opponent_half_life)
        # What opposing players did against a team, next to what they usually do (their own output per possession
        # x their possessions): (team_id, season) -> {competition: [decayed games, {position or None: [*actual,
        # *expected]}, games]}
        self.allowed = {}
        self.h2h = {}  # (player_id, opponent_id, season) -> [games, *actual, *expected]
        # Floor time from the play-by-play (who comes on when a player sits): (team_id, season, player_id) ->
        # [team seconds with him on the floor, with him off, {teammate: [his seconds with him on, with him off]}]
        self.floor = {}

    # --- spreads, from the model's own misses ---

    def _minutes_scale(self, competition):
        misses = self.minute_misses.get(competition)
        if not misses or len(misses) < MIN_MISSES:
            return None
        squared, variance = misses.totals
        return squared / max(variance, 1e-9)

    def _dispersion(self, competition, market, minutes_scale):
        misses = self.misses.get((competition, market))
        if not misses or len(misses) < MIN_MISSES or minutes_scale is None:
            return None
        squared, minutes, base = misses.totals
        if base <= 0:
            return None
        low, high = DISPERSION_LIMITS
        return min(high, max(low, (squared - minutes_scale * minutes) / base))

    def _spread(self, competition):
        """(minutes scale, {market: dispersion}): the same for every player until a game is added."""
        if competition not in self._spreads:
            scale = self._minutes_scale(competition)
            dispersions = {market: self._dispersion(competition, market, scale) for market in SINGLE}
            for market, pieces in COMBOS.items():
                ready = all(dispersions[p] is not None for p in pieces)
                dispersions[market] = self._dispersion(competition, market, scale) if ready else None
            self._spreads[competition] = scale, dispersions
        return self._spreads[competition]

    # --- projecting ---

    def _league_minutes(self, competition):
        games, total, squares = self.league_minutes.get(competition, (0, 0.0, 0.0))
        if not games:
            return 20.0, 64.0
        mean = total / games
        return mean, max(squares / games - mean * mean, 1.0)

    def _league_rate(self, competition, position):
        totals = self.league_rates.get((competition, position)) or self.league_rates.get((competition, None))
        if not totals or totals[0] <= 0:
            return None
        return {stat: totals[i + 1] / totals[0] for i, stat in enumerate(COUNTED)}

    def project(self, player_id, team_id, competition, season, expected_possessions=None, opponent_id=None):
        """His PlayerProjection for a game of `competition` in `season` for `team_id`, or None without
        anything to go on (no earlier game anywhere and no league average yet). Nobody missing: see project_team."""
        base = self._base(player_id, team_id, competition, season, expected_possessions, opponent_id)
        return None if base is None else self._finish(base)

    def presence(self, team_id, competition, season, player_id):
        """The share of the team's recent games in this league and season he played (decayed like minutes)."""
        entry = self.team_games.get((team_id, competition, season))
        if not entry or entry[0] <= 0:
            return 0.0
        return entry[1].get(player_id, 0.0) / entry[0]

    def missing_regulars(self, team_id, competition, season, playing):
        """The team's players with MIN_PRESENCE or more who aren't in `playing` (everyone in the game): the
        backtest's stand-in for the injury report (project_team then keeps those with REGULAR_MINUTES). A
        player whose latest game was for another team has moved on, not missed the game, as on the page."""
        entry = self.team_games.get((team_id, competition, season))
        if not entry or entry[0] <= 0:
            return []
        playing = set(playing)
        return [player_id for player_id, played in entry[1].items()
                if player_id not in playing and played / entry[0] >= MIN_PRESENCE
                and self.last_team.get(player_id) == team_id]

    def blowout_share(self, expected_margin):
        """The share of each player's minutes above blowout_pivot that comes off (point 7 of the module's notes),
        from his team's expected margin (negative: the underdog); 0 when it isn't expected to be lopsided."""
        s = self.settings
        if expected_margin is None or s.blowout_weight <= 0:
            return 0.0
        share = min(s.blowout_cap, s.blowout_weight * max(0.0, abs(expected_margin) - s.blowout_from))
        return share * (s.blowout_underdog if expected_margin < 0 else 1.0)

    def project_team(self, team_id, competition, season, player_ids, absent_ids=(), expected_possessions=None,
                     opponent_id=None, expected_margin=None, learning=False):
        """({player_id: PlayerProjection}, [Absence]): `player_ids` playing for the team against `opponent_id`
        while `absent_ids` miss the game, with the team expected to win by `expected_margin` (negative: to lose;
        points 5 to 7 of the module's notes). Players with nothing to go on are left out.
        learning: only what add() learns from (see _finish), for a replay."""
        s = self.settings
        bases = {}
        for player_id in player_ids:
            base = self._base(player_id, team_id, competition, season, expected_possessions, opponent_id)
            if base is not None:
                bases[player_id] = base
        absences = []
        for player_id in absent_ids:
            presence = self.presence(team_id, competition, season, player_id)
            gone = self._base(player_id, team_id, competition, season, expected_possessions) if presence > 0 else None
            if gone is not None and gone.minutes >= REGULAR_MINUTES:
                on_floor = gone.minutes / s.game_minutes * gone.pace
                points = market_value("points", {stat: gone.rates[stat] * on_floor for stat in COUNTED})
                absences.append((Absence(player_id, presence, gone.minutes, presence * gone.minutes, points), gone))
        share = self.blowout_share(expected_margin)
        if (not absences and share <= 0) or not bases:
            return {player_id: self._finish(b, learning=learning) for player_id, b in bases.items()}, [a for a, _ in absences]

        minutes = {player_id: b.minutes for player_id, b in bases.items()}
        for absence, gone in absences:
            weights = {player_id: (SAME_POSITION if b.position and b.position == gone.position else 1.0)
                       * b.minutes * max(0.0, s.max_minutes - minutes[player_id]) for player_id, b in bases.items()}
            total = sum(weights.values())
            if total <= 0:
                continue
            shares = {player_id: weight / total for player_id, weight in weights.items()}
            replacing = self.replacements(team_id, season, absence.player_id,
                                          [p for p in bases if minutes[p] < s.max_minutes])
            if replacing and s.absence_replacement > 0:
                shares = {p: (1 - s.absence_replacement) * part + s.absence_replacement * replacing.get(p, 0.0)
                          for p, part in shares.items()}
            for player_id, part in shares.items():
                added = s.absence_minutes * absence.missing * part
                minutes[player_id] += min(added, max(0.0, s.max_minutes - minutes[player_id]))

        factors = {stat: 1.0 for stat in COUNTED}
        for stat in (COUNTED if absences else ()):
            if stat in MADE_FOLLOWS:
                continue
            left = sum(a.presence * g.rates[stat] * g.minutes / s.game_minutes * g.pace for a, g in absences)
            covered = sum((minutes[p] - b.minutes) / s.game_minutes * b.pace * b.rates[stat] for p, b in bases.items())
            volume = sum(minutes[p] / s.game_minutes * b.pace * b.rates[stat] for p, b in bases.items())
            gap = s.absence_rates * max(0.0, left - covered)
            factors[stat] = 1 + gap / volume if volume > 0 else 1.0
        for made, attempted in MADE_FOLLOWS.items():
            factors[made] = factors[attempted]
        absent = [a.player_id for a, _ in absences]
        projections = {}
        for player_id, b in bases.items():
            rates = {stat: b.rates[stat] * factors[stat] for stat in COUNTED}
            moved = {"minutes": minutes[player_id] - b.minutes, "factors": factors, "absent": absent} if absences else None
            blowout = None
            if share > 0 and minutes[player_id] > s.blowout_pivot:
                change = -share * (minutes[player_id] - s.blowout_pivot)
                blowout = {"margin": expected_margin, "share": share, "minutes": change}
                minutes[player_id] += change
            projections[player_id] = self._finish(b, minutes[player_id], rates, moved, blowout, learning)
        return projections, [a for a, _ in absences]

    def _base(self, player_id, team_id, competition, season, expected_possessions=None, opponent_id=None):
        """His _Base, or None without anything to go on."""
        s = self.settings
        history = self.players.get(player_id)
        league_mean, league_var = self._league_minutes(competition)
        position = self.positions.get(player_id)
        prior = self._league_rate(competition, position)
        if prior is None and history is None:
            return None
        target = season_number(season)
        w = wm = wm2 = 0.0  # minutes: weights, weighted minutes, weighted squares
        poss = mins = pace_sum = 0.0
        counts = [0.0] * len(COUNTED)
        if history is not None:
            for (code, game_season, team), (last, minute_sums, rate_sums) in history.buckets.items():
                gap = target - season_number(game_season)
                if gap < 0:
                    continue
                season_w = s.previous_season ** gap
                same_league, same_team = code == competition, team == team_id
                f_m = season_w * (1 if same_league else s.other_league_minutes) * \
                    (1 if same_team else s.other_team_minutes) * self.minutes_decay ** (history.count - last)
                f_r = season_w * (1 if same_league else s.other_league_rates) * \
                    (1 if same_team else s.other_team_rates) * self.rate_decay ** (history.count - last)
                w += f_m * minute_sums[0]
                wm += f_m * minute_sums[1]
                wm2 += f_m * minute_sums[2]
                poss += f_r * rate_sums[0]
                mins += f_r * rate_sums[1]
                pace_sum += f_r * rate_sums[2]
                for i in range(len(COUNTED)):
                    counts[i] += f_r * rate_sums[3 + i]
        k = s.minutes_prior_games
        minutes = (wm + k * league_mean) / (w + k)
        own_var = (wm2 / w - (wm / w) ** 2) if w > 0 else league_var
        minutes_var = (w * max(own_var, 0.0) + s.minutes_sd_prior_games * league_var) / (w + s.minutes_sd_prior_games)
        usual_pace = pace_sum / mins if mins > 0 else None
        pace = usual_pace if usual_pace is not None else expected_possessions
        if pace is None:
            return None
        if expected_possessions is not None:
            pace += s.pace_weight * (expected_possessions - pace)
        rates = {}
        for i, stat in enumerate(COUNTED):
            prior_rate = prior[stat] if prior else 0.0
            prior_poss = s.prior_possessions if prior else 0.0
            rates[stat] = (counts[i] + prior_poss * prior_rate) / (poss + prior_poss) if poss + prior_poss > 0 else 0.0
        opponent = self.opponent_factors(opponent_id, competition, season, position, player_id)
        adjusted = rates if opponent is None else {stat: rates[stat] * opponent["factors"][stat] for stat in COUNTED}
        return _Base(player_id, team_id, competition, season, position, minutes, minutes_var, pace, adjusted, rates,
                     opponent)

    def opponent_factors(self, opponent_id, competition, season, position, player_id=None):
        """{"team_id", "factors": {stat: x}, "games", "h2h_games"}: how much more (x > 1) or less of each counted stat
        (games: the opponent's games this season, every league)
        players of his position get against this opponent this season than they usually do (point 6 of the
        module's notes), then his own games against it; None when off or the opponent is unknown."""
        s = self.settings
        if opponent_id is None or s.opponent_weight <= 0:
            return None
        n = len(COUNTED)
        everyone, by_position, games = [0.0] * (2 * n), [0.0] * (2 * n), 0
        for code, (_decayed, buckets, played) in self.allowed.get((opponent_id, season), {}).items():
            w = 1.0 if code == competition else s.opponent_other_league
            games += played
            pairs = [(everyone, buckets.get(None))]
            if position is not None:
                pairs.append((by_position, buckets.get(position)))
            for target, totals in pairs:
                for i, value in enumerate(totals or ()):
                    target[i] += w * value
        h2h = self.h2h.get((player_id, opponent_id, season)) if s.h2h_weight > 0 else None
        factors = {}
        for i, stat in enumerate(COUNTED):
            overall = (everyone[i] + s.opponent_prior) / (everyone[n + i] + s.opponent_prior)
            ratio = overall if position is None else \
                (by_position[i] + s.position_prior * overall) / (by_position[n + i] + s.position_prior)
            factor = 1 + s.opponent_weight * (ratio - 1)
            if h2h is not None:
                own = (h2h[1 + i] + s.h2h_prior * factor) / (h2h[1 + n + i] + s.h2h_prior)
                factor += s.h2h_weight * (own - factor)
            factors[stat] = min(2.0, max(0.5, factor))
        return {"team_id": opponent_id, "factors": factors, "games": games,
                "h2h_games": int(self.h2h.get((player_id, opponent_id, season), [0])[0])}

    def _finish(self, start, minutes=None, rates=None, absence=None, blowout=None, learning=False):
        """The PlayerProjection from a _Base, with the minutes and output per possession absences (and blowout risk)
        moved, if any. learning: leave out what add() doesn't use (the variances and the projection without the
        opponent), as replaying thousands of games does."""
        s = self.settings
        competition, minutes_var = start.competition, start.minutes_var
        minutes = start.minutes if minutes is None else minutes
        rates = start.rates if rates is None else rates
        on_floor = minutes / s.game_minutes * start.pace
        counted = {stat: rates[stat] * on_floor for stat in COUNTED}

        minutes_scale, dispersions = self._spread(competition)
        means, variances, parts = {}, {}, {}
        for market in SINGLE:
            mean = market_value(market, counted)
            base = sum(m * m * counted[stat] for stat, m in SINGLE[market].items())
            means[market], parts[market] = mean, (base, (mean / minutes) ** 2 * minutes_var if minutes > 0 else 0.0)
        for market, pieces in COMBOS.items():
            mean = sum(means[p] for p in pieces)
            ready = all(dispersions[p] is not None for p in pieces)
            base = sum(dispersions[p] * parts[p][0] for p in pieces) if ready else None
            means[market] = mean
            parts[market] = (base, (mean / minutes) ** 2 * minutes_var if minutes > 0 else 0.0)
        for market in (() if learning else MARKETS):
            base, minutes_part = parts[market]
            d = dispersions[market]
            variances[market] = None if d is None or base is None else d * base + minutes_scale * minutes_part

        opponent = None
        if start.opponent is not None and not learning:
            factors = start.opponent["factors"]
            plain = {stat: counted[stat] / factors[stat] for stat in COUNTED}
            opponent = {**start.opponent, "without": {market: market_value(market, plain) for market in MARKETS}}
        played = self.season_games.get((start.player_id, start.season), {})
        return PlayerProjection(
            start.player_id, start.team_id, competition, start.season, start.position, minutes,
            None if minutes_scale is None else math.sqrt(minutes_scale * minutes_var), start.pace, on_floor,
            sum(played.values()), played.get(competition, 0), means, variances, s,
            {"minutes_var": minutes_var, **{m: parts[m] for m in MARKETS}}, absence,
            start.own_rates or start.rates, opponent, blowout)

    # --- learning from a played game ---

    def add(self, line, competition, season, projection=None):
        """Record his game; with the projection made before it, the misses too."""
        if projection is not None and projection.minutes >= MISS_MIN_MINUTES:
            self.minute_misses.setdefault(competition, _Misses(MISS_WINDOW)).append(
                ((line.minutes - projection.minutes) ** 2, projection.parts["minutes_var"]))
            self._spreads.pop(competition, None)
            actual = {market: market_value(market, line.counts) for market in SINGLE}
            actual.update({market: sum(actual[p] for p in pieces) for market, pieces in COMBOS.items()})
            for market in MARKETS:
                base, minutes_part = projection.parts[market]
                if base is None:
                    continue
                miss = actual[market] - projection.means[market]
                self.misses.setdefault((competition, market), _Misses(MISS_WINDOW)).append(
                    (miss * miss, minutes_part, base))

        history = self.players.setdefault(line.player_id, _History())
        history.count += 1
        key = (competition, season, line.team_id)
        bucket = history.buckets.get(key)
        if bucket is None:
            bucket = history.buckets[key] = [history.count, [0.0, 0.0, 0.0], [0.0] * (3 + len(COUNTED))]
        else:
            age = history.count - bucket[0]
            bucket[1] = [v * self.minutes_decay ** age for v in bucket[1]]
            bucket[2] = [v * self.rate_decay ** age for v in bucket[2]]
            bucket[0] = history.count
        minute_sums, rate_sums = bucket[1], bucket[2]
        minute_sums[0] += 1
        minute_sums[1] += line.minutes
        minute_sums[2] += line.minutes * line.minutes
        rate_sums[0] += line.possessions
        rate_sums[1] += line.minutes
        rate_sums[2] += line.minutes * line.game_possessions
        for i, stat in enumerate(COUNTED):
            rate_sums[3 + i] += line.counts.get(stat, 0)

        position = self.positions.get(line.player_id)
        for key in {(competition, position), (competition, None)}:
            totals = self.league_rates.setdefault(key, [0.0] * (1 + len(COUNTED)))
            totals[0] += line.possessions
            for i, stat in enumerate(COUNTED):
                totals[1 + i] += line.counts.get(stat, 0)
        league = self.league_minutes.setdefault(competition, [0, 0.0, 0.0])
        league[0] += 1
        league[1] += line.minutes
        league[2] += line.minutes * line.minutes
        played = self.season_games.setdefault((line.player_id, season), {})
        played[competition] = played.get(competition, 0) + 1
        self.last_team[line.player_id] = line.team_id

    def allowed_markets(self, opponent_id, competition, season, markets):
        """({position: {market: x}}, games): how much more (x > 1) or less players of each position get of these
        markets against the opponent than they usually do (at the league's average output for the position);
        None when the opponent is off."""
        allowed, games = {}, 0
        for position in POSITIONS:
            found = self.opponent_factors(opponent_id, competition, season, position)
            usual = self._league_rate(competition, position)
            if found is None or usual is None:
                return None
            games = found["games"]
            against = {stat: usual[stat] * found["factors"][stat] for stat in COUNTED}
            allowed[position] = {market: market_value(market, against) / market_value(market, usual)
                                 for market in markets if market_value(market, usual) > 0}
        return allowed, games

    def add_opponent_game(self, team_id, competition, season, lines):
        """Record what the opposing players did against `team_id` and what they usually do: `lines` is
        [(PlayerLine, his own output per possession before this game, before the opponent)]."""
        n = len(COUNTED)
        entry = self.allowed.setdefault((team_id, season), {}).setdefault(competition, [0.0, {}, 0])
        decay = self.opponent_decay
        entry[0] = entry[0] * decay + 1
        entry[2] += 1
        for totals in entry[1].values():
            for i in range(2 * n):
                totals[i] *= decay
        for line, rates in lines:
            for key in {self.positions.get(line.player_id), None}:
                totals = entry[1].setdefault(key, [0.0] * (2 * n))
                for i, stat in enumerate(COUNTED):
                    totals[i] += line.counts.get(stat, 0)
                    totals[n + i] += rates[stat] * line.possessions
            h2h = self.h2h.setdefault((line.player_id, team_id, season), [0] + [0.0] * (2 * n))
            h2h[0] += 1
            for i, stat in enumerate(COUNTED):
                h2h[1 + i] += line.counts.get(stat, 0)
                h2h[1 + n + i] += rates[stat] * line.possessions

    def add_team_game(self, team_id, competition, season, player_ids):
        """Record who played for the team in a game (for presence: who counts as missing later)."""
        entry = self.team_games.setdefault((team_id, competition, season), [0.0, {}])
        decay = self.minutes_decay
        entry[0] = entry[0] * decay + 1
        played = entry[1]
        for player_id in played:
            played[player_id] *= decay
        for player_id in player_ids:
            played[player_id] = played.get(player_id, 0.0) + 1

    def add_floor_time(self, team_id, season, stints):
        """Record a game's stints for the team: [(seconds, the players on the floor)] (play-by-play only)."""
        everyone = set().union(*(members for _, members in stints)) if stints else set()
        for seconds, members in stints:
            for player_id in everyone:
                entry = self.floor.setdefault((team_id, season, player_id), [0.0, 0.0, {}])
                on = player_id in members
                entry[0 if on else 1] += seconds
                for teammate in members:
                    if teammate != player_id:
                        entry[2].setdefault(teammate, [0.0, 0.0])[0 if on else 1] += seconds

    def replacements(self, team_id, season, absent_id, candidates):
        """{teammate: share} of who comes on when `absent_id` sits, among `candidates`: each one's share of the
        floor time with him on the bench minus his share with him on the floor (none below 0), adding up to 1;
        {} without play-by-play of both this season."""
        entry = self.floor.get((team_id, season, absent_id))
        if not entry or entry[0] <= 0 or entry[1] <= 0:
            return {}
        on, off, teammates = entry
        lift = {}
        for player_id in candidates:
            with_him, without_him = teammates.get(player_id, (0.0, 0.0))
            gain = without_him / off - with_him / on
            if gain > 0:
                lift[player_id] = gain
        total = sum(lift.values())
        return {player_id: gain / total for player_id, gain in lift.items()} if total > 0 else {}


# --- data ---------------------------------------------------------------------

def _connection(games_by_competition):
    return get_connection(NBA if NBA in games_by_competition else None)


def _position(name):
    """'Point Guard' -> 'Guard' (the NBA's list has both kinds); as it is otherwise."""
    return next((p for p in POSITIONS if name and name.endswith(p)), name)


def load_player_lines(games_by_competition):
    """{game_id: [PlayerLine]} for the played games given ({competition: [Played]}), and {player_id: position}."""
    possessions = {g.game_id: g.possessions for games in games_by_competition.values() for g in games}
    stats = ("minutes", *COUNTED)
    conn = _connection(games_by_competition)
    try:
        rows = conn.execute(
            f"""SELECT game_id, team_id, player_id, stat_name, stat_value FROM game_stats
                WHERE entity_type = 'player' AND period = 'match' AND stat_name IN ({','.join('?' * len(stats))})
                  AND game_id IN (SELECT value FROM json_each(?))""",
            (*stats, json.dumps(list(possessions)))).fetchall()
        positions = {player_id: _position(name) for player_id, name in conn.execute("SELECT id, position FROM players")}
    finally:
        conn.close()
    raw = {}
    for game_id, team_id, player_id, stat, value in rows:
        if game_id in possessions:
            raw.setdefault((game_id, team_id, player_id), {})[stat] = value or 0
    full = 5 * (settings_for(NBA) if NBA in games_by_competition else DEFAULT_SETTINGS).game_minutes
    team_minutes = {}
    for (game_id, team_id, _), values in raw.items():
        team_minutes[(game_id, team_id)] = team_minutes.get((game_id, team_id), 0) + values.get("minutes", 0)
    lines = {}
    for (game_id, team_id, player_id), values in raw.items():
        minutes = values.get("minutes", 0)
        if minutes <= 0:
            continue
        total = team_minutes[(game_id, team_id)]
        share = minutes / (total if total >= 0.75 * full else full) * 5
        lines.setdefault(game_id, []).append(PlayerLine(
            game_id, team_id, player_id, minutes, {stat: values.get(stat, 0) for stat in COUNTED},
            share * possessions[game_id], possessions[game_id]))
    for game_lines in lines.values():
        game_lines.sort(key=lambda line: (line.team_id, line.player_id))
    return lines, positions


def load_floor_time(games_by_competition):
    """{(game_id, team_id): [(seconds, frozenset of the players on the floor)]}: the stints of the played games
    given whose play-by-play substitutions add up (pbp_checks), for who comes on when a player sits."""
    wanted = {g.game_id for games in games_by_competition.values() for g in games}
    games = json.dumps(sorted(wanted))
    conn = _connection(games_by_competition)
    try:
        sound = {g for (g,) in conn.execute("SELECT game_id FROM pbp_checks WHERE problems IS NULL")} & wanted
        stints = {stint_id: (game_id, team_id, seconds, set()) for stint_id, game_id, team_id, seconds in conn.execute(
            """SELECT id, game_id, team_id, end_elapsed - start_elapsed FROM stints
               WHERE game_id IN (SELECT value FROM json_each(?))""", (games,)) if game_id in sound and seconds > 0}
        for stint_id, player_id in conn.execute(
                """SELECT stint_id, player_id FROM stint_players
                   WHERE stint_id IN (SELECT id FROM stints WHERE game_id IN (SELECT value FROM json_each(?)))""", (games,)):
            if stint_id in stints:
                stints[stint_id][3].add(player_id)
    finally:
        conn.close()
    floor = {}
    for game_id, team_id, seconds, members in stints.values():
        floor.setdefault((game_id, team_id), []).append((seconds, frozenset(members)))
    return floor


def walk_players(games_by_competition, lines, positions, settings=None, before=None,
                 team_settings=None, expected=None, model=None, absences=None, floor=None, learning=False):
    """Every league's games in date order: each player who played is projected just before his game is added.

    Yields (competition, game, line, projection). Each team's regulars who didn't play count as missing
    (as if the injury report was right). `expected`: {game_id: (the team model's expected possessions, the
    home team's expected margin)}; when given, the team walk is skipped (the backtest reuses it across
    settings), and when empty it is filled. `model`: a PlayerModel to fill (a new one by default), to keep after the walk. `absences`: a
    dict to fill with {(game_id, team_id): [Absence]}, the missing as the model counted them (the team
    model's backtest uses it). `floor`: load_floor_time's stints (loaded when not given).
    `learning`: the projections hold only what the model learns from (see PlayerModel._finish).
    """
    if model is None:
        model = PlayerModel(settings or settings_for(NBA if NBA in games_by_competition else None))
    floor = load_floor_time(games_by_competition) if floor is None else floor
    model.positions = positions
    fill = expected is None or not expected
    expected = {} if expected is None else expected
    team_walk = walk_all(games_by_competition, team_settings, before) if fill else _plain_walk(games_by_competition, before)
    for competition, _team_model, game, team_projection in team_walk:
        if team_projection is not None:
            expected[game.game_id] = (team_projection.possessions, team_projection.means[("game", "margin")])
        pace, margin = expected.get(game.game_id, (None, None))
        teams = {}
        for line in lines.get(game.game_id, []):
            teams.setdefault(line.team_id, []).append(line)
        everyone = [line.player_id for team_lines in teams.values() for line in team_lines]
        other = {game.home_id: game.away_id, game.away_id: game.home_id}
        projected = []
        for team_id, team_lines in teams.items():
            playing = [line.player_id for line in team_lines]
            absent = model.missing_regulars(team_id, competition, game.season, everyone)
            own_margin = None if margin is None else (margin if team_id == game.home_id else -margin)
            projections, found = model.project_team(team_id, competition, game.season, playing, absent, pace,
                                                    other.get(team_id), own_margin, learning)
            if absences is not None:
                absences[(game.game_id, team_id)] = found
            projected += [(line, projections.get(line.player_id)) for line in team_lines]
        for line, projection in projected:
            yield competition, game, line, projection
        for line, projection in projected:
            model.add(line, competition, game.season, projection)
        for team_id, team_lines in teams.items():
            model.add_team_game(team_id, competition, game.season, [line.player_id for line in team_lines])
            if (game.game_id, team_id) in floor:
                model.add_floor_time(team_id, game.season, floor[(game.game_id, team_id)])
            if team_id in other:
                model.add_opponent_game(other[team_id], competition, game.season,
                                        [(line, projection.own_rates) for line, projection in projected
                                         if line.team_id == team_id and projection is not None])


def _plain_walk(games_by_competition, before):
    merged = sorted(((g.start_time, c, g.game_id, g) for c, games in games_by_competition.items() for g in games),
                    key=lambda x: x[:3])
    for start, competition, _id, game in merged:
        if before is not None and start >= before:
            break
        yield competition, None, game, None


def cached_player_lines(competition=None):
    """load_player_lines() of the games of the league's group, kept while the database is unchanged."""
    return cache_for(competition).get("player_lines", lambda: load_player_lines(cached_games(competition)))


def player_model_before(before, settings=None, competition=None):
    """The PlayerModel after every played game that started before `before` (ISO time), cached while the
    database is unchanged (as analysis/projections.cached_models_before)."""
    settings = settings or settings_for(competition)
    last = last_game_before(before, competition)

    def make():
        games, (lines, positions) = cached_games(competition), cached_player_lines(competition)
        floor = load_floor_time(games)  # not kept: big, and only this replay reads it
        expected = cached_replay(before, competition)[1]  # the team model's own replay: not walked a second time
        model = PlayerModel(settings)
        for _ in walk_players(games, lines, positions, settings, before=last + "~" if last else "", model=model,
                              floor=floor, expected=expected, learning=True):
            pass
        return model

    return cache_for(competition).get(("player_model", last, settings), make)


def roster(conn, team_id, season, before):
    """[(player_id, name)]: who played for the team this season (any league) before `before`, and whose
    latest game was for this team (a player who moved on is left out). Most minutes first."""
    rows = conn.execute(
        """SELECT a.player_id, p.name, SUM(COALESCE(
                  (SELECT gs.stat_value FROM game_stats gs WHERE gs.game_id = a.game_id AND gs.player_id = a.player_id
                   AND gs.entity_type = 'player' AND gs.stat_name = 'minutes' AND gs.period = 'match'), 0)) AS minutes
           FROM game_appearances a JOIN games g ON g.id = a.game_id JOIN seasons s ON s.id = g.season_id
           JOIN players p ON p.id = a.player_id
           WHERE a.team_id = ? AND s.name = ? AND g.start_time < ?
             AND NOT EXISTS (SELECT 1 FROM game_appearances la JOIN games lg ON lg.id = la.game_id
                             WHERE la.player_id = a.player_id AND la.team_id <> ?
                               AND lg.start_time > g.start_time AND lg.start_time < ?)
           GROUP BY a.player_id ORDER BY minutes DESC""",
        (team_id, season, before, team_id, before)).fetchall()
    return [(player_id, name) for player_id, name, _ in rows]


@dataclass
class TeamProjection:
    """One team's players before tip-off."""

    players: list  # [(name, PlayerProjection)] for those who play, absences applied, most minutes first
    everyone: dict  # player_id -> PlayerProjection as if nobody was missing (the page's comparison)
    missing: list  # [(player_id, name, Absence or None)]: on the roster and missing; None: the model moves nothing
    allows: tuple | None = None  # the opponent's ({position: {market: x}}, games): PlayerModel.allowed_markets
    # Blowout risk: {"margin": the team's expected margin, "share": PlayerModel.blowout_share}; None when the game
    # isn't expected to be lopsided enough for anything to move.
    blowout: dict | None = None


def game_player_projections(competition, season, home_id, away_id, start_time, expected_possessions,
                            settings=None, absent=(), expected_margin=None):
    """{'home': TeamProjection, 'away': TeamProjection}: both rosters before tip-off. absent: the player ids
    missing the game (the injury report's "out", or the page's choice); each counts for his own team.
    expected_margin: the home team's, by the team model (blowout risk)."""
    if competition not in LEAGUE_PAGES:
        raise ValueError(f"unknown competition {competition}")
    model = player_model_before(start_time, settings, competition)
    absent = set(absent)
    conn = get_connection(competition)
    try:
        sides = {}
        for side, team_id in (("home", home_id), ("away", away_id)):
            names = dict(roster(conn, team_id, season, start_time))
            playing = [player_id for player_id in names if player_id not in absent]
            gone = [player_id for player_id in names if player_id in absent]
            opponent_id = away_id if side == "home" else home_id
            margin = None if expected_margin is None else (expected_margin if side == "home" else -expected_margin)
            projections, absences = model.project_team(team_id, competition, season, playing, gone,
                                                       expected_possessions, opponent_id, margin)
            everyone = projections if not absences else model.project_team(
                team_id, competition, season, playing, (), expected_possessions, opponent_id, margin)[0]
            counted = {a.player_id: a for a in absences}
            players = sorted(((names[p], projection) for p, projection in projections.items()),
                             key=lambda item: -item[1].minutes)
            share = model.blowout_share(margin)
            sides[side] = TeamProjection(players, everyone, [(p, names[p], counted.get(p)) for p in gone],
                                         model.allowed_markets(opponent_id, competition, season, ALLOWS_MARKETS),
                                         {"margin": margin, "share": share} if share > 0 else None)
    finally:
        conn.close()
    return sides
