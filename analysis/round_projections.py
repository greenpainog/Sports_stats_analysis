"""A league round's projections, best first: who wins, who gets more of each stat, and the overs and unders.

    round_projections("euroleague")                         # the round being played or coming next
    round_projections("euroleague", "regular_season-19")    # a played one, with what came in

Each game is projected from the games before its tip-off only, so a played round shows what the model would have said
that day (without knowing who was missing: the injury report is about now). The scores come from analysis/projections,
the other stats from analysis/team_stat_model.

Two lists, SHOWN picks each:
- matchups: who wins and who gets more rebounds, threes, ..., the surest first;
- over_unders: the total of both teams or one team's number. Every line is the boldest one the model still gives 75%,
  so they are ordered by how far the projection is from the league's average, one per game and stat.
The lines are the model's own, not a bookmaker's. `record` says how each list's picks did in the season's played rounds.

A round is the league's own; the NBA has none, so there it's one night's games (the American date).
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from analysis.game_player_picks import who_is_missing
from analysis.player_projections import game_player_projections
from analysis.projections import (LEAGUE_SETTINGS, OBVIOUS, Form, Model, Settings, cache_for, cached_games,
                                  with_absences)
from analysis.schedule import season_games
from analysis.stat_query import LEAGUE_PAGES
from analysis.team_stat_model import (MOST_FROM, STATS, StatPick, StatProjection, TeamStatModel, load_team_stats, picks,
                                      settings_for, won)
from database.db import NBA, get_connection

SHOWN = 15  # picks per list; the record counts the same ones
PHASES = ("regular_season", "second_round", "play_in", "playoffs", "final_four")
PHASE_NAMES = {"second_round": "Second round", "play_in": "Play-in", "playoffs": "Playoffs", "final_four": "Final Four",
               "cup_final": "NBA Cup final"}
US_DAY = timedelta(hours=8)  # an NBA night ends before 08:00 UTC
STAT_NAMES = {"points": "points", **{stat: name for stat, (name, _) in STATS.items()}}
LISTS = ("matchups", "over_unders")


@dataclass
class RoundPick:
    source_game_id: str
    pick: StatPick  # kind 'win' for the winner (stat 'points')
    text: str
    result: bool | None = None  # did it come in? None: not played yet
    actual: str | None = None  # "38-31", "21": what happened


@dataclass
class RoundGame:
    game: object  # analysis.schedule.ScheduledGame
    home: float | None = None  # projected points
    away: float | None = None
    home_wins: float | None = None  # chance
    stats: dict = field(default_factory=dict)  # stat -> (home, away) projected
    missing: list = field(default_factory=list)  # names of the regulars counted as out


@dataclass
class Round:
    key: str
    title: str
    start: str
    end: str
    games: int
    played: int


@dataclass
class RoundProjections:
    competition: str
    season: str
    rounds: list  # [Round], in order
    round: Round
    games: list  # [RoundGame]
    matchups: list  # [RoundPick]
    over_unders: list
    record: dict  # list -> {"rounds", "picks", "won", "expected"}; the season's played rounds


def round_key(game):
    if game.competition == NBA:
        return (datetime.fromisoformat(game.start_time.replace("Z", "+00:00")) - US_DAY).strftime("%Y-%m-%d")
    return f"{game.phase or 'games'}-{game.round_number or ''}"


def _title(game, key):
    phase = PHASE_NAMES.get(game.phase)
    if game.competition == NBA:
        day = datetime.strptime(key, "%Y-%m-%d")
        name = f"{day:%a}, {day:%b} {day.day}"
    else:
        name = f"Round {game.round_number}" if game.round_number else None
    return " · ".join(part for part in (phase, name) if part) or "Games"


def rounds_of(games):
    """[(Round, its games)] of a season's games, in order."""
    groups = {}
    for game in games:
        groups.setdefault(round_key(game), []).append(game)

    def order(item):
        key, (first, *_) = item
        if first.competition == NBA:
            return (0, 0, key)
        return (PHASES.index(first.phase) if first.phase in PHASES else len(PHASES), first.round_number or 0, key)
    return [(Round(key, _title(found[0], key), found[0].start_time, found[-1].start_time, len(found),
                   sum(g.game_id is not None for g in found)), found) for key, found in sorted(groups.items(), key=order)]


def current_round(rounds):
    """The first round that still has half of its games to come (one put off for later doesn't bring a round back),
    else the last."""
    return next((r for r, games in rounds
                 if 2 * sum(g.status in ("scheduled", "in_progress") for g in games) >= len(games)), rounds[-1][0])


# --- One game's picks ------------------------------------------------------------

def points_projection(projection):
    """The score model's numbers as a StatProjection, so points are picked like any other stat."""
    home, away = projection.means[("game", "home")], projection.means[("game", "away")]
    team, total, margin = (projection.sds.get(("game", part)) for part in ("home", "total", "margin"))
    return StatProjection("points", home, away, projection.league.points,
                          None if team is None else team ** 2 / ((home + away) / 2),
                          None if total is None else total ** 2 / (home + away), margin, normal=True)


def game_picks(points, stats):
    """[StatPick] of one game: the winner (unless too obvious), who gets more of each stat, and the overs and unders."""
    found = [p for projection in (points, *stats.values()) for p in picks(projection)]
    kept = []
    for p in found:
        if p.stat == "points" and p.kind == "most":
            if p.probability > OBVIOUS:
                continue
            p.kind = "win"
        kept.append(p)
    return kept


def pick_text(pick, home, away):
    name, team = STAT_NAMES[pick.stat], {"home": home, "away": away}.get(pick.who)
    if pick.kind == "win":
        return f"{team} to win"
    if pick.kind == "most":
        return f"{team}: more {name} than {away if pick.who == 'home' else home}"
    return f"{team or 'Both teams'} {pick.kind} {pick.line:g} {name}"


def best(picks_by_game, stat=None):
    """{list: [(source_game_id, StatPick)]}, SHOWN of each; stat: that one alone. picks_by_game: {game: [StatPick]}."""
    if stat:
        picks_by_game = {g: [p for p in found if p.stat == stat] for g, found in picks_by_game.items()}
    matchups = [(g, p) for g, found in picks_by_game.items() for p in found if p.kind in ("win", "most")]
    matchups.sort(key=lambda x: (-x[1].probability, x[0], x[1].stat))
    leading = {}
    for g, found in picks_by_game.items():
        for p in found:
            if p.kind in ("over", "under"):
                key = (g, p.stat)
                if key not in leading or p.stands_out > leading[key].stands_out:
                    leading[key] = p
    over_unders = sorted(((g, p) for (g, _), p in leading.items()), key=lambda x: (-x[1].stands_out, x[0], x[1].stat))
    return {"matchups": matchups[:SHOWN], "over_unders": over_unders[:SHOWN]}


def _actual(pick, home, away):
    h, a = home.get(pick.stat), away.get(pick.stat)
    if h is None or a is None:
        return None
    if pick.kind in ("win", "most"):
        return f"{h:g}-{a:g}"
    return f"{ {'total': h + a, 'home': h, 'away': a}[pick.who]:g}"


def _result(pick, home, away):
    if pick.kind == "win":
        return home["points"] > away["points"] if pick.who == "home" else away["points"] > home["points"]
    return won(pick, home, away)


# --- The season's played games ---------------------------------------------------

@dataclass
class _Replay:
    models: dict  # league -> Model, after every played game
    stats: TeamStatModel
    played: dict  # game id -> (points StatProjection, home's chance, {stat: StatProjection}, home real, away real)


def _replay(competition):
    """Every game of the league's group in date order; the newest season's keep their projection and result."""
    games, values = cached_games(competition), load_team_stats(competition)
    form, played = Form(), {}
    models = {c: Model(LEAGUE_SETTINGS.get(c, Settings()), form) for c in games}
    stat_model = TeamStatModel(settings_for(competition))
    newest = max((g.season for found in games.values() for g in found), default=None)
    merged = sorted(((g.start_time, c, g.game_id, g) for c, found in games.items() for g in found), key=lambda x: x[:3])
    for start, league, game_id, game in merged:
        keep = game.season == newest
        projection = models[league].project(league, game.season, game.home_id, game.away_id, game.neutral, start,
                                            spreads=keep)
        home, away = (values.get(game_id, {}).get(team, {}) for team in (game.home_id, game.away_id))
        found = {} if projection is None else stat_model.project(
            league, game.season, game.home_id, game.away_id, projection.possessions, spreads=keep)
        if keep and projection is not None:
            played[game_id] = (points_projection(projection), projection.probability("game", "winner", "home"), found,
                               {**home, "points": game.home_points}, {**away, "points": game.away_points})
        models[league].add(game, projection)
        stat_model.add(league, game.season, game.home_id, game.away_id, game.possessions, home, away, found)
    return _Replay(models, stat_model, played)


def _cached_replay(competition):
    return cache_for(competition).get("round_replay", lambda: _replay(competition))


def _records(rounds, replay):
    """{stat (None: every stat together): {list: {"rounds", "picks", "won", "expected"}}}: the picks each played
    round's lists would have shown."""
    records = {stat: {name: {"rounds": 0, "picks": 0, "won": 0, "expected": 0.0} for name in LISTS}
               for stat in (None, *STAT_NAMES)}
    for _round, games in rounds:
        known = {g.source_game_id: replay.played[g.game_id] for g in games if g.game_id in replay.played}
        every = {g: game_picks(points, stats) for g, (points, _, stats, _, _) in known.items()}
        for stat, record in records.items():
            for name, found in best(every, stat).items():
                r = record[name]
                r["rounds"] += bool(found)
                for g, p in found:
                    r["picks"] += 1
                    r["won"] += bool(_result(p, *known[g][3:]))
                    r["expected"] += p.probability
    for record in records.values():
        for r in record.values():
            r["expected"] = round(r["expected"] / r["picks"], 3) if r["picks"] else None
    return records


# --- The round -------------------------------------------------------------------

def _coming(competition, season, game, replay, added, removed, odds_for):
    """(points StatProjection, home's chance, {stat: StatProjection}, [names missing]) of a game not played yet."""
    projection = replay.models[competition].project(competition, season, game.home_team_id, game.away_team_id,
                                                    start_time=game.start_time)
    if projection is None:
        return None
    stats = replay.stats.project(competition, season, game.home_team_id, game.away_team_id, projection.possessions)
    row = dict(game_id=None, home_id=game.home_team_id, away_id=game.away_team_id)
    conn = get_connection(competition)
    try:
        _, absent, _ = who_is_missing(conn, row, None, added, removed, odds_for(competition, game.source_game_id))
    finally:
        conn.close()
    names = []
    if absent:
        sides = game_player_projections(competition, season, game.home_team_id, game.away_team_id, game.start_time,
                                        projection.possessions, absent=absent)
        counted = {side: [(name, a) for _, name, a in sides[side].missing if a] for side in ("home", "away")}
        projection = with_absences(projection, *([a for _, a in counted[side]] for side in ("home", "away")))
        names = [name for side in ("home", "away") for name, _ in counted[side]]
    return points_projection(projection), projection.probability("game", "winner", "home"), stats, names


def league_rounds(competition):
    """(season, [(Round, games)]) of the league's newest season; (None, []) without games."""
    season, games = season_games(competition)
    return season, rounds_of(games) if games else []


def round_projections(competition, key=None, added=(), removed=(), odds_for=lambda competition, game_id: None,
                      stat=None):
    """The RoundProjections of one round (default: the current one), or None when there's no such round.
    added, removed: the reader's own changes to the injury report. odds_for(league, game id): the bookmakers'
    player lines (PlayerOdds or None), which say who counts as missing among the uncertain. stat: one of STAT_NAMES,
    for the picks on it alone."""
    if competition not in LEAGUE_PAGES or (stat and stat not in STAT_NAMES):
        return None
    season, rounds = league_rounds(competition)
    if not rounds:
        return None
    key = key or current_round(rounds).key
    chosen = next((r for r in rounds if r[0].key == key), None)
    if chosen is None:
        return None
    replay = _cached_replay(competition)
    shown, found, results = [], {}, {}
    for game in chosen[1]:
        entry = RoundGame(game)
        shown.append(entry)
        if game.game_id:
            known = replay.played.get(game.game_id)
            if known is None:
                continue
            points, home_wins, stats, *real = known
            results[game.source_game_id] = real
        else:
            known = _coming(competition, season, game, replay, added, removed, odds_for)
            if known is None:
                continue
            points, home_wins, stats, entry.missing = known
        entry.home, entry.away, entry.home_wins = points.home, points.away, home_wins
        entry.stats = {stat: (p.home, p.away) for stat, p in stats.items()}
        found[game.source_game_id] = game_picks(points, stats)
    names = {g.source_game_id: (g.home_team, g.away_team) for g in chosen[1]}
    lists = {}
    for name, listed in best(found, stat).items():
        lists[name] = [RoundPick(g, p, pick_text(p, *names[g]),
                                 _result(p, *results[g]) if g in results else None,
                                 _actual(p, *results[g]) if g in results else None) for g, p in listed]
    record = cache_for(competition).get(("round_record", competition), lambda: _records(rounds, replay))[stat or None]
    return RoundProjections(competition, season, [r for r, _ in rounds], chosen[0], shown, lists["matchups"],
                            lists["over_unders"], record)


def method():
    return [
        "Each game is projected from the games before it only. The scores come from the same model as the game's own "
        "Projections page; the other stats from what each team gets per 100 possessions and what its opponent allows, "
        "at the pace expected in the game. Recent games count more, and last season's fade out over a team's first 15.",
        f"Who gets more: listed from {MOST_FROM:.0%}. Finishing level doesn't count as a win. A winner above "
        f"{OBVIOUS:.0%} is left out as too obvious.",
        "Overs and unders: the line is the model's own, the boldest one it still gives 75%. It is not a bookmaker's. "
        "A bookmaker's line is usually closer to the projection, where the chance is nearer 50%, so compare it with the "
        "projection before you trust a pick.",
        "Overs and unders are ordered by how far the projection is from an average game in the league, one for each "
        "game and stat.",
        "Missing players move the points and the winner, not the other stats. A played game was projected without "
        "knowing who was missing.",
    ]
