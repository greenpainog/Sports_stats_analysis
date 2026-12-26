"""Who steps up when a player is out: each teammate's numbers with him and without him.

    without_player(team_id, absent_id, season="2026-27", competition="all")

One team, one absent player, one season, seen two ways:

- Games he missed (box scores, every league): the team's games he didn't play, in a league
  where he played for the team that season (as stat_query's without_player: a league he never
  played in for them has no games "without" him). Each teammate's per-game numbers in the
  missed games he played himself, next to the games both played.
- Minutes he sat (play-by-play, so Euroleague and EuroCup only): the games he played, split
  by whether he was on the floor. Each teammate's numbers per 40 minutes of the teammate's own
  time on the floor, with the absent player on the floor and with him on the bench. Games whose
  substitutions don't add up (pbp_checks.problems) are left out.

The first shows who gets his minutes, the second who takes over his role when he sits, and
it has far more data (a player who missed 1 game may have sat 200 minutes). In both, a
teammate's shot share is his field-goal attempts over the team's in the same time: the
plainest answer to "who gets his shots". Small samples are flagged, never hidden: fewer than
SMALL_SAMPLE_GAMES games, or fewer than SMALL_SAMPLE_MINUTES minutes, on either side (with him or
without him: a player who has played 4 games leaves a thin "with him" side).

Never about injuries: a missed game here is only a game he didn't play (load management,
rotation, anything). The real reports are in analysis/injuries.py.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from analysis.lineups import SMALL_SAMPLE_MINUTES
from analysis.pbp_query import ratings
from analysis.stat_query import ALL_LEAGUES, LEAGUE_PAGES, QueryError
from analysis.teams import LEAGUE
from database.db import NBA, get_connection, league_file
from ingestion.play_by_play import EVENT_STATS

# Per teammate: per game (games he missed) or per 40 minutes (minutes he sat).
STATS = ("points", "fg2_made", "fg2_attempted", "fg3_made", "fg3_attempted", "ft_made", "ft_attempted",
         "total_rebounds", "assists", "steals", "blocks", "turnovers")
SHOTS = ("fg2_attempted", "fg3_attempted")
FG_ATTEMPTED = "fg_attempted"  # 2PA + 3PA, added to every line's values
SMALL_SAMPLE_GAMES = 3
PER_MINUTES = 40
PBP_CODES = ("E", "U")  # leagues with play-by-play
# The play-by-play types that count toward STATS, and the team's shots.
PLAY_TYPES = sorted({play_type for stat in STATS for play_type in EVENT_STATS[stat]})
SHOT_TYPES = sorted({play_type for stat in SHOTS for play_type in EVENT_STATS[stat]})


@dataclass
class Line:
    """One player's numbers in one condition (with the absent player, or without him)."""
    games: int
    minutes: float  # per game (games he missed), or in all (minutes he sat)
    values: dict  # per game, or per 40 minutes on the floor; STATS plus fg_attempted
    shot_share: Optional[float]  # % of the team's field-goal attempts in that time


@dataclass
class TeamLine:
    """The team in one condition. Games he missed: record and points per game.
    Minutes he sat: minutes and points per 100 possessions."""
    games: int
    minutes: Optional[float] = None
    wins: Optional[int] = None
    losses: Optional[int] = None
    points_for: Optional[float] = None  # per game (games he missed), or in all (minutes he sat)
    points_against: Optional[float] = None
    off_rating: Optional[float] = None
    def_rating: Optional[float] = None
    net_rating: Optional[float] = None


@dataclass
class Teammate:
    player_id: int
    name: str
    position: Optional[str]
    with_him: Optional[Line]  # None: never played (or never on the floor) with him in these games
    without_him: Line
    small_sample: bool  # either side under SMALL_SAMPLE_GAMES games / SMALL_SAMPLE_MINUTES minutes


@dataclass
class View:
    games: int  # games he missed / games he played that have sound play-by-play
    teammates: list = field(default_factory=list)  # Teammate, most extra shots first
    team_with: Optional[TeamLine] = None
    team_without: Optional[TeamLine] = None
    note: Optional[str] = None  # why the view is empty or partial


@dataclass
class WithoutPlayer:
    team_id: int
    team_name: str
    player_id: int
    player_name: str
    season: str
    competition: str  # 'all' or one league
    seasons: list  # every season he played for the team, newest first
    leagues: list  # the leagues of those games this season (the league filter's choices)
    absent: Optional[Line]  # his own numbers per game in the games he played
    missed: View
    on_floor: View


def _seasons(conn, team_id, player_id):
    return [name for (name,) in conn.execute(
        """SELECT DISTINCT s.name FROM game_appearances a JOIN games g ON g.id = a.game_id
           JOIN seasons s ON s.id = g.season_id
           WHERE a.player_id = ? AND a.team_id = ? ORDER BY s.name DESC""", (player_id, team_id))]


def _games(conn, team_id, player_id, season):
    """[(game_id, code, home, team_score, opponent_score, he_played)]: the team's played games of the
    season, oldest first, in the leagues where he played for it that season."""
    rows = conn.execute(
        """SELECT g.id, c.source_competition_id, g.home_team_id = ?, g.home_score, g.away_score,
                  EXISTS (SELECT 1 FROM game_appearances a
                          WHERE a.game_id = g.id AND a.player_id = ? AND a.team_id = ?)
           FROM games g JOIN seasons s ON s.id = g.season_id JOIN competitions c ON c.id = s.competition_id
           WHERE s.name = ? AND ? IN (g.home_team_id, g.away_team_id) AND g.home_score IS NOT NULL
             AND EXISTS (SELECT 1 FROM game_appearances r JOIN games rg ON rg.id = r.game_id
                         WHERE r.player_id = ? AND r.team_id = ? AND rg.season_id = g.season_id)
           ORDER BY g.start_time, g.id""",
        (team_id, player_id, team_id, season, team_id, player_id, team_id)).fetchall()
    return [(game_id, code, bool(home), home_score if home else away_score,
             away_score if home else home_score, bool(played))
            for game_id, code, home, home_score, away_score, played in rows]


def _placeholders(values):
    return ", ".join("?" for _ in values)


def _box(conn, team_id, game_ids):
    """{game_id: {player_id: {stat: value}}}: every team player who appeared, his minutes and STATS."""
    lines = defaultdict(dict)
    if not game_ids:
        return lines
    for game_id, player_id in conn.execute(
            f"SELECT game_id, player_id FROM game_appearances WHERE team_id = ? AND game_id IN "
            f"({_placeholders(game_ids)})", [team_id, *game_ids]):
        lines[game_id][player_id] = {stat: 0 for stat in ("minutes", *STATS)}
    stats = ("minutes", *STATS)
    # "+stat_name" keeps SQLite off the stat_name index: looking up these few games by game_id
    # is about 100 times faster than reading every row of these stats in every game.
    for game_id, player_id, stat, value in conn.execute(
            f"""SELECT game_id, player_id, stat_name, stat_value FROM game_stats
                WHERE entity_type = 'player' AND team_id = ? AND period = 'match'
                  AND game_id IN ({_placeholders(game_ids)}) AND +stat_name IN ({_placeholders(stats)})""",
            [team_id, *game_ids, *stats]):
        if player_id in lines[game_id]:
            lines[game_id][player_id][stat] = value or 0
    return lines


def _with_shots(values, shots):
    values[FG_ATTEMPTED] = shots
    return values


def _share(shots, team_shots):
    return round(100 * shots / team_shots, 1) if team_shots else None


def _per_game(lines, team_shots):
    """A Line from one {stat: value} per game and the team's field-goal attempts in those games."""
    count = len(lines)
    totals = {stat: sum(line[stat] for line in lines) for stat in ("minutes", *STATS)}
    shots = sum(totals[stat] for stat in SHOTS)
    values = {stat: round(totals[stat] / count, 1) for stat in STATS}
    return Line(count, round(totals["minutes"] / count, 1), _with_shots(values, round(shots / count, 1)),
                _share(shots, team_shots))


def _team_record(games):
    """TeamLine of [(game_id, code, home, team_score, opponent_score, he_played)]."""
    if not games:
        return None
    count = len(games)
    wins = sum(1 for g in games if g[3] > g[4])
    return TeamLine(games=count, wins=wins, losses=count - wins,
                    points_for=round(sum(g[3] for g in games) / count, 1),
                    points_against=round(sum(g[4] for g in games) / count, 1))


def _change(teammate):
    """Extra shots without him (per game or per 40): the sort key. No line with him counts as 0."""
    before = teammate.with_him.values[FG_ATTEMPTED] if teammate.with_him else 0
    return teammate.without_him.values[FG_ATTEMPTED] - before


def _order(teammate):
    """Most extra shots first; small samples after the rest (as lineups rank), so 2 minutes of
    a deep reserve don't top the list."""
    return teammate.small_sample, -_change(teammate), teammate.name


def _missed_view(conn, team_id, absent_id, games, people):
    """View of the games he missed, from the box scores."""
    missed = [g for g in games if not g[5]]
    view = View(games=len(missed), team_with=_team_record([g for g in games if g[5]]),
                team_without=_team_record(missed))
    if not missed:
        view.note = "He hasn't missed a game in these leagues this season."
        return view
    box = _box(conn, team_id, [g[0] for g in games])
    team_shots = {game_id: sum(line[stat] for line in players.values() for stat in SHOTS)
                  for game_id, players in box.items()}
    split = defaultdict(lambda: {True: [], False: []})  # player: {he_played: [game ids]}
    for game_id, *_, he_played in games:
        for player_id in box.get(game_id, {}):
            if player_id != absent_id:
                split[player_id][he_played].append(game_id)
    for player_id, parts in split.items():
        if not parts[False]:
            continue  # didn't play in any game he missed
        lines = {played: _per_game([box[g][player_id] for g in ids], sum(team_shots[g] for g in ids))
                 if ids else None for played, ids in parts.items()}
        name, position = people[player_id]
        small = any(line is not None and line.games < SMALL_SAMPLE_GAMES for line in lines.values())
        view.teammates.append(Teammate(player_id, name, position, lines[True], lines[False], small_sample=small))
    view.teammates.sort(key=_order)
    return view


def _usable(conn, game_ids):
    """The games with play-by-play whose substitutions add up."""
    if not game_ids:
        return []
    sound = {g for (g,) in conn.execute(
        f"SELECT game_id FROM pbp_checks WHERE problems IS NULL AND game_id IN ({_placeholders(game_ids)})",
        game_ids)}
    return [g for g in game_ids if g in sound]


class _Time:
    """One player's on-floor time in one condition, added up stint by stint."""

    def __init__(self):
        self.seconds = 0
        self.team_shots = 0
        self.games = set()
        self.counts = {stat: 0 for stat in STATS}

    def line(self):
        minutes = self.seconds / 60
        if minutes <= 0:
            return None
        shots = sum(self.counts[stat] for stat in SHOTS)
        values = {stat: round(PER_MINUTES * self.counts[stat] / minutes, 1) for stat in STATS}
        return Line(len(self.games), round(minutes, 1),
                    _with_shots(values, round(PER_MINUTES * shots / minutes, 1)), _share(shots, self.team_shots))


def _team_time(stints):
    """TeamLine of [(game_id, seconds, points_for, points_against, possessions)]."""
    if not stints:
        return None
    scored, allowed = sum(s[2] for s in stints), sum(s[3] for s in stints)
    rated = {k: None if v is None else round(v, 1)
             for k, v in ratings(scored, allowed, sum(s[4] for s in stints)).items()}
    return TeamLine(games=len({s[0] for s in stints}), minutes=round(sum(s[1] for s in stints) / 60, 1),
                    points_for=scored, points_against=allowed, **rated)


def _on_floor_view(conn, team_id, absent_id, games, people, competition):
    """View of the minutes he sat in the games he played, from the play-by-play."""
    played = [g[0] for g in games if g[5] and g[1] in PBP_CODES]
    usable = _usable(conn, played)
    view = View(games=len(usable))
    if competition == "greek_league" or (games and not any(g[1] in PBP_CODES for g in games)):
        league = "NBA" if league_file(team_id) == NBA else "Greek league"
        view.note = f"The {league} has no play-by-play{' here' if league == 'NBA' else ''}, so who was on the floor isn't known."
        return view
    if len(usable) < len(played):
        view.note = (f"{len(played) - len(usable)} of his {len(played)} games left out: no play-by-play, or "
                     "its substitutions don't add up.")
    if not usable:
        return view
    marks = _placeholders(usable)
    stints = conn.execute(
        f"""SELECT id, game_id, end_elapsed - start_elapsed, points_for, points_against,
                   (COALESCE(own_possessions, 0) + COALESCE(opponent_possessions, 0)) / 2.0
            FROM stints WHERE team_id = ? AND game_id IN ({marks})""", [team_id, *usable]).fetchall()
    members = defaultdict(set)
    for stint_id, player_id in conn.execute(
            f"""SELECT sp.stint_id, sp.player_id FROM stint_players sp JOIN stints s ON s.id = sp.stint_id
                WHERE s.team_id = ? AND s.game_id IN ({marks})""", [team_id, *usable]):
        members[stint_id].add(player_id)
    events = conn.execute(
        f"""SELECT CASE WHEN g.home_team_id = ? THEN e.home_stint_id ELSE e.away_stint_id END,
                   e.player_id, e.play_type
            FROM pbp_events e JOIN games g ON g.id = e.game_id
            WHERE e.team_id = ? AND e.game_id IN ({marks}) AND e.play_type IN ({_placeholders(PLAY_TYPES)})""",
        [team_id, team_id, *usable, *PLAY_TYPES]).fetchall()

    stint_shots = defaultdict(int)
    for stint_id, _, play_type in events:
        if play_type in SHOT_TYPES:
            stint_shots[stint_id] += 1
    on = {stint_id: absent_id in members[stint_id] for stint_id, *_ in stints}
    time = defaultdict(lambda: {True: _Time(), False: _Time()})  # player: {absent player on the floor: _Time}
    for stint_id, game_id, seconds, *_ in stints:
        for player_id in members[stint_id] - {absent_id}:
            part = time[player_id][on[stint_id]]
            part.seconds += seconds
            part.team_shots += stint_shots[stint_id]
            part.games.add(game_id)
    for stint_id, player_id, play_type in events:
        if stint_id in on and player_id in members[stint_id] and player_id != absent_id:
            counts = time[player_id][on[stint_id]].counts
            for stat in STATS:
                counts[stat] += EVENT_STATS[stat].get(play_type, 0)

    for player_id, parts in time.items():
        without = parts[False].line()
        if without is None:
            continue
        name, position = people[player_id]
        lines = (parts[True].line(), without)
        small = any(line is not None and line.minutes < SMALL_SAMPLE_MINUTES for line in lines)
        view.teammates.append(Teammate(player_id, name, position, *lines, small_sample=small))
    view.teammates.sort(key=_order)
    view.team_with = _team_time([s[1:] for s in stints if on[s[0]]])
    view.team_without = _team_time([s[1:] for s in stints if not on[s[0]]])
    return view


def without_player(team_id, absent_id, season=None, competition=ALL_LEAGUES):
    """The WithoutPlayer, or None when there is no such team or player.

    season: a season he played for the team; by default the latest. competition: 'all' (default)
    or one league. Raises QueryError when he never played for the team, or not that season.
    """
    if competition != ALL_LEAGUES and competition not in LEAGUE_PAGES:
        raise QueryError(f"competition must be one of {', '.join(LEAGUE_PAGES)} or {ALL_LEAGUES}.")
    conn = get_connection(league_file(team_id))
    try:
        team = conn.execute("SELECT name FROM teams WHERE id = ?", (team_id,)).fetchone()
        player = conn.execute("SELECT name FROM players WHERE id = ?", (absent_id,)).fetchone()
        if team is None or player is None:
            return None
        team_name, player_name = team[0], player[0]
        seasons = _seasons(conn, team_id, absent_id)
        if not seasons:
            raise QueryError(f"{player_name} hasn't played for {team_name} in the loaded seasons.")
        season = season or seasons[0]
        if season not in seasons:
            raise QueryError(f"{player_name} didn't play for {team_name} in {season} "
                             f"(he did in {', '.join(seasons)}).")
        every = _games(conn, team_id, absent_id, season)
        leagues = [LEAGUE.get(code, code) for code in dict.fromkeys(g[1] for g in every)]
        games = every if competition == ALL_LEAGUES else [g for g in every if g[1] == LEAGUE_PAGES[competition]]
        people = {player_id: (name, position) for player_id, name, position in conn.execute(
            """SELECT DISTINCT p.id, p.name, p.position FROM players p JOIN game_appearances a ON a.player_id = p.id
               JOIN games g ON g.id = a.game_id JOIN seasons s ON s.id = g.season_id
               WHERE a.team_id = ? AND s.name = ?""", (team_id, season))}

        his_games = [g[0] for g in games if g[5]]
        box = _box(conn, team_id, his_games)
        team_shots = sum(line[stat] for g in his_games for line in box[g].values() for stat in SHOTS)
        absent = _per_game([box[g][absent_id] for g in his_games], team_shots) if his_games else None

        return WithoutPlayer(
            team_id, team_name, absent_id, player_name, season, competition, seasons, leagues, absent,
            _missed_view(conn, team_id, absent_id, games, people),
            _on_floor_view(conn, team_id, absent_id, games, people, competition))
    finally:
        conn.close()
