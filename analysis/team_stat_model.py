"""Team stat projections: how many rebounds, threes, assists, steals... each team should get in a game.

The method, for each stat (method() says it in words):
1. From each team's earlier games only: what it gets per 100 possessions and what it allows. A game counts half as
   much every `half_life` games back; last season's games count half at first and fade out over the team's first
   FADE_GAMES games of this season (the same rule as the scores: analysis/projections); and some games of
   league-average play are mixed in (`own` for what a team gets, `allowed` for what it gives up), so a few games
   can't swing it.
2. Expected = (own + the opponent's allowed - the league average, with the league's home edge) x the possessions the
   score model expects.
3. The chance of a line comes from how far off the model was in the league's last games (a count curve, or a normal
   one when the misses are narrower than a count's). "Who gets more" uses the misses of the difference.

The settings were picked on the seasons before 2026-27 (python -m eval.backtest_team_stats --tune).
Missing players don't move these numbers.
"""
import json
import math
from collections import deque
from dataclasses import dataclass, field

from analysis.player_projections import chance_over
from analysis.projections import cached_games
from database.db import NBA, get_connection

# stat -> (its name, the stored stat)
STATS = {
    "rebounds": ("rebounds", "total_rebounds"),
    "offensive_rebounds": ("offensive rebounds", "offensive_rebounds"),
    "assists": ("assists", "assists"),
    "threes": ("3-pointers made", "fg3_made"),
    "threes_attempted": ("3-point attempts", "fg3_attempted"),
    "twos": ("2-pointers made", "fg2_made"),
    "free_throws": ("free throws made", "ft_made"),
    "steals": ("steals", "steals"),
    "blocks": ("blocks", "blocks"),
    "turnovers": ("turnovers", "turnovers"),
    "fouls": ("fouls", "fouls_committed"),
}
FADE_GAMES = 15
PREVIOUS_SEASON = 0.5
LEAGUE_GAMES = 200  # the games behind the league averages
MISSES = 400  # games of misses kept per league and stat
MIN_MISSES = 60  # needed before a line gets a chance
SIDES = ("home", "away")


@dataclass(frozen=True)
class StatSettings:
    half_life: float
    own: float  # games of league-average play mixed into what a team gets
    allowed: float  # ... and into what it allows


DEFAULT = StatSettings(25, 6, 12)
SETTINGS = {
    "rebounds": StatSettings(50, 24, 12), "offensive_rebounds": StatSettings(12, 12, 24),
    "assists": StatSettings(25, 6, 6), "threes": StatSettings(12, 6, 12), "threes_attempted": StatSettings(12, 3, 6),
    "twos": StatSettings(25, 6, 12), "free_throws": StatSettings(25, 12, 6), "steals": StatSettings(50, 24, 12),
    "blocks": StatSettings(25, 6, 12), "turnovers": StatSettings(50, 12, 24), "fouls": StatSettings(12, 3, 12),
}
NBA_SETTINGS = {
    "rebounds": StatSettings(25, 12, 12), "offensive_rebounds": StatSettings(25, 6, 24),
    "assists": StatSettings(12, 3, 6), "threes": StatSettings(12, 3, 12), "threes_attempted": StatSettings(12, 3, 6),
    "twos": StatSettings(12, 3, 6), "free_throws": StatSettings(12, 12, 12), "steals": StatSettings(25, 12, 12),
    "blocks": StatSettings(12, 12, 12), "turnovers": StatSettings(12, 12, 6), "fouls": StatSettings(12, 6, 12),
}


def settings_for(competition):
    return NBA_SETTINGS if competition == NBA else SETTINGS


def load_team_stats(competition=None):
    """{game_id: {team_id: {stat: value}}} for the games the projections read, every league replayed together."""
    ids = [g.game_id for games in cached_games(competition).values() for g in games]
    names = {stored: stat for stat, (_, stored) in STATS.items()}
    conn = get_connection(competition)
    try:
        rows = conn.execute(
            f"""SELECT game_id, team_id, stat_name, stat_value FROM game_stats
                WHERE entity_type = 'team' AND period = 'match' AND stat_name IN ({','.join('?' * len(names))})
                  AND stat_value IS NOT NULL AND game_id IN (SELECT value FROM json_each(?))""",
            (*names, json.dumps(ids))).fetchall()
    finally:
        conn.close()
    found = {}
    for game_id, team_id, stored, value in rows:
        found.setdefault(game_id, {}).setdefault(team_id, {})[names[stored]] = value
    return found


@dataclass
class StatProjection:
    """One stat of one game."""

    stat: str
    home: float
    away: float
    usual: float  # a team's league average, for comparison
    team_spread: float | None  # variance of a team's number / the number (None: too few past misses)
    total_spread: float | None
    margin_sd: float | None
    normal: bool = False  # a normal curve whatever the spread (points, as in analysis/projections)

    def mean(self, who):
        return self.home + self.away if who == "total" else getattr(self, who)

    def variance(self, who):
        spread = self.total_spread if who == "total" else self.team_spread
        return None if spread is None else max(spread * self.mean(who), 1e-9)

    def over(self, who, line):
        """P(more than `line`) for 'home', 'away' or 'total'; None when the spread isn't known yet."""
        variance = self.variance(who)
        if variance is None:
            return None
        mean = self.mean(who)
        if variance > mean and not self.normal:
            return chance_over(mean, variance, line)
        return 1 - _below(line, mean, math.sqrt(variance))

    def most(self):
        """(P(home gets more), P(level), P(away gets more)), or None."""
        if self.margin_sd is None:
            return None
        margin = self.home - self.away
        away, home = _below(-0.5, margin, self.margin_sd), 1 - _below(0.5, margin, self.margin_sd)
        return home, 1 - home - away, away


def _below(line, mean, sd):
    return 0.5 * (1 + math.erf((line - mean) / (sd * math.sqrt(2))))


class _Team:
    """One team's weighted sums for one stat: possessions, what it got, what it allowed; this season and before."""

    __slots__ = ("season", "games", "now", "before")

    def __init__(self):
        self.season, self.games, self.now, self.before = None, 0, [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]

    def add(self, season, decay, possessions, got, allowed):
        if season != self.season:
            self.before = [a + b for a, b in zip(self.before, self.now)]
            self.season, self.games, self.now = season, 0, [0.0, 0.0, 0.0]
        self.now = [decay * a + b for a, b in zip(self.now, (possessions, got, allowed))]
        self.before = [decay * a for a in self.before]
        self.games += 1

    def sums(self, season):
        played = self.games if season == self.season else 0
        weight = PREVIOUS_SEASON * max(0.0, 1 - played / FADE_GAMES)
        if season == self.season:
            return [a + weight * b for a, b in zip(self.now, self.before)]
        return [weight * (a + b) for a, b in zip(self.now, self.before)]


@dataclass
class _League:
    recent: deque = field(default_factory=lambda: deque(maxlen=LEAGUE_GAMES))  # (possessions, home, away)
    misses: dict = field(default_factory=lambda: {k: deque(maxlen=MISSES) for k in ("team", "total", "margin")})


class TeamStatModel:
    """Every team's ratings and the past misses, updated game by game in date order. Each
    league keeps its own ratings, averages and misses, as the score model does."""

    def __init__(self, settings=None):
        self.settings = settings or {}
        self.teams = {}  # (stat, competition, team_id) -> _Team
        self.leagues = {}  # (stat, competition) -> _League

    def project(self, competition, season, home_id, away_id, possessions, stats=STATS, spreads=True):
        """{stat: StatProjection} from the games added so far."""
        found = {}
        for stat in stats:
            league = self.leagues.get((stat, competition))
            if league is None or not league.recent or possessions is None:
                continue
            s = self.settings.get(stat, DEFAULT)
            games = len(league.recent)
            poss = sum(r[0] for r in league.recent)
            home_got, away_got = sum(r[1] for r in league.recent), sum(r[2] for r in league.recent)
            rate = (home_got + away_got) / (2 * poss)
            edge = (home_got - away_got) / poss * games / (games + 100)
            pace = poss / games
            rates = {}
            for side, team_id in (("home", home_id), ("away", away_id)):
                team = self.teams.get((stat, competition, team_id))
                p, got, allowed = team.sums(season) if team else (0.0, 0.0, 0.0)
                rates[side] = ((got + s.own * pace * rate) / (p + s.own * pace),
                               (allowed + s.allowed * pace * rate) / (p + s.allowed * pace))
            home = max(0.1, (rates["home"][0] + rates["away"][1] - rate + edge / 2) * possessions)
            away = max(0.1, (rates["away"][0] + rates["home"][1] - rate - edge / 2) * possessions)
            found[stat] = StatProjection(stat, home, away, rate * pace, *(
                self._spreads(league) if spreads else (None, None, None)))
        return found

    @staticmethod
    def _spreads(league):
        if len(league.misses["total"]) < MIN_MISSES:
            return None, None, None
        mean = {k: sum(v) / len(v) for k, v in league.misses.items()}
        return mean["team"], mean["total"], max(math.sqrt(mean["margin"]), 0.1)

    def add(self, competition, season, home_id, away_id, possessions, home, away, projections=None):
        """A played game: home, away are {stat: value}."""
        for stat in STATS:
            if stat not in home or stat not in away:
                continue
            h, a = home[stat], away[stat]
            league = self.leagues.setdefault((stat, competition), _League())
            p = (projections or {}).get(stat)
            if p is not None:
                league.misses["team"].append(((h - p.home) ** 2 / p.home + (a - p.away) ** 2 / p.away) / 2)
                league.misses["total"].append((h + a - p.home - p.away) ** 2 / (p.home + p.away))
                league.misses["margin"].append((h - a - p.home + p.away) ** 2)
            league.recent.append((possessions, h, a))
            decay = 0.5 ** (1 / self.settings.get(stat, DEFAULT).half_life)
            for team_id, got, allowed in ((home_id, h, a), (away_id, a, h)):
                self.teams.setdefault((stat, competition, team_id), _Team()).add(season, decay, possessions, got, allowed)


def walk(games, values, expected, settings_by_competition=None, before=None, spreads=True):
    """Every league's games in date order: each is projected just before it is added.
    expected: {game_id: (possessions, margin)} from the score model's own replay.
    Yields (competition, model, game, {stat: StatProjection}, the teams' real {stat: value})."""
    model = None
    merged = sorted(((g.start_time, c, g.game_id, g) for c, gs in games.items() for g in gs), key=lambda x: x[:3])
    for start, competition, game_id, game in merged:
        if before is not None and start >= before:
            break
        if model is None:
            model = TeamStatModel(settings_by_competition if settings_by_competition is not None
                                  else settings_for(competition))
        real = values.get(game_id, {})
        home, away = real.get(game.home_id), real.get(game.away_id)
        if not home or not away:
            continue
        possessions = expected.get(game_id, (None,))[0]
        found = model.project(competition, game.season, game.home_id, game.away_id, possessions, spreads=spreads)
        yield competition, model, game, found, (home, away)
        model.add(competition, game.season, game.home_id, game.away_id, game.possessions, home, away, found)


# --- The picks -----------------------------------------------------------------

CONFIDENCE = 0.75  # an over/under line is the boldest one the model still gives this much
MOST_FROM = 0.60  # "who gets more" needs this much
WHOS = ("total", *SIDES)


@dataclass
class StatPick:
    stat: str
    kind: str  # 'over', 'under' or 'most'
    who: str  # 'total' (both teams), 'home' or 'away'
    line: float | None  # None for 'most'
    probability: float
    mean: float  # the projected number (for 'most': by how many more)
    usual: float | None  # the league's average of the same number (None for 'most')
    stands_out: float  # over/unders: how far the projection is from the usual, in spreads
    level: float | None = None  # 'most': the chance that they finish level (it doesn't win)


def picks(projection):
    """[StatPick] of one stat: an over or an under (the side the projection leans to from the league's average) for
    the total and for each team, and who gets more of it when the model is sure enough."""
    found = []
    for who in WHOS:
        variance = projection.variance(who)
        if variance is None:
            return []
        mean, usual, sd = projection.mean(who), projection.usual * (2 if who == "total" else 1), math.sqrt(variance)
        over = mean >= usual
        line = math.floor(mean) + 0.5  # step outwards until the model is sure enough
        while True:
            chance = projection.over(who, line) if over else 1 - projection.over(who, line)
            if chance >= CONFIDENCE or line < 1:
                break
            line += -1 if over else 1
        if line >= 1 and chance >= CONFIDENCE:
            found.append(StatPick(projection.stat, "over" if over else "under", who, line, chance, mean, usual,
                                  abs(mean - usual) / sd))
    home, level, away = projection.most()
    who, chance = ("home", home) if home >= away else ("away", away)
    if chance >= MOST_FROM:
        found.append(StatPick(projection.stat, "most", who, None, chance, abs(projection.home - projection.away), None,
                              0.0, level))
    return found


def won(pick, home, away):
    """Did it win? home, away: {stat: value} as played; None when the stat is missing."""
    if pick.stat not in home or pick.stat not in away:
        return None
    h, a = home[pick.stat], away[pick.stat]
    if pick.kind == "most":
        return h > a if pick.who == "home" else a > h
    value = {"total": h + a, "home": h, "away": a}[pick.who]
    return value > pick.line if pick.kind == "over" else value < pick.line
