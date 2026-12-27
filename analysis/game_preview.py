"""One game's preview: the two teams side by side, for a game coming up (or played).

The game is found by its league and its league's own id (the scores calendar's
`source_game_id`): first among the played games, else among the fixtures.
Each side is that team's page in this league and season (analysis/teams.py),
cut down to what the preview shows:

- record, home/away record, last 10 games, streak (this league and season, every phase);
- its row in the regular-season table;
- every game it played this season in any league (a club in the Euroleague and the
  Greek league has both), for the History tab and the "last 5";
- per-game stats with league ranks (1 = best), every advanced stat (analysis/advanced.py)
  included, and what opponents did against it, over
  all its games and over its home games and away games only (each ranked among every
  team's games at that venue);
- season leaders: the best per-game points, rebounds, assists and PIR (the NBA: efficiency) among
  players with at least half of the team's games;
- the roster: each player's averages this season and over his loaded games
  against the other team, for any club and league ("career" = 2007-08 on).

Plus the table(s) the two teams are in, every loaded meeting between them, and
each team's injuries from the reports the user pasted (analysis/injuries.py).
The numbers are as of now: for a game already played they include that game.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone

from analysis.injuries import team_injuries
from analysis.players import LOG_STATS, GameLogRow, averages
from analysis.stat_query import LEAGUE_PAGES, QueryError
from analysis.teams import ALL_ADVANCED_STATS, LEAGUE, _team_stats, team_page
from database.db import NBA, get_connection, has_nba

LEADER_STATS = ("points", "total_rebounds", "assists", "pir", "efficiency")  # pir: Europe; efficiency: the NBA
FORM_GAMES = 10  # the "last 10" record


@dataclass
class Leader:
    stat: str
    player_id: int
    name: str
    value: float
    games: int


@dataclass
class SeasonGame:
    """One played game of the team's season, in any league."""
    game_id: int
    start_time: str
    competition: str
    phase: str | None
    round_number: int | None
    venue: str  # 'home', 'away' or 'neutral'
    opponent_id: int
    team_score: int
    opponent_score: int


@dataclass
class PreviewPlayer:
    player_id: int
    name: str
    bio: dict
    averages: object  # analysis.players.Averages: this league and season, for this team
    versus: object  # Averages over his loaded games against the other team, None if none


@dataclass
class PreviewSide:
    team_id: int
    name: str
    wins: int = 0
    losses: int = 0
    home: tuple = (0, 0)  # (wins, losses)
    away: tuple = (0, 0)
    last_10: tuple = (0, 0)  # (wins, losses) over its last 10 games
    streak: str | None = None  # e.g. 'W3'; None before its first game
    standing: object = None  # analysis.standings TeamRow, None before any regular-season game
    season_games: list = field(default_factory=list)  # SeasonGame, every league this season, newest first
    stats: list = field(default_factory=list)  # analysis.teams.StatLine
    venue_stats: dict = field(default_factory=dict)  # 'home' / 'away' -> [StatLine] over those games only
    venue_games: dict = field(default_factory=dict)  # 'home' / 'away' -> games played there (this league)
    leaders: list = field(default_factory=list)  # Leader per LEADER_STATS (when anyone has it)
    players: list = field(default_factory=list)  # PreviewPlayer, most points per game first
    injuries: list = field(default_factory=list)  # analysis.injuries.Injury, from pasted reports, worst first


@dataclass
class Meeting:
    game_id: int
    start_time: str
    competition: str
    season: str
    home_team_id: int
    away_team_id: int
    home_score: int
    away_score: int


@dataclass
class GamePreview:
    competition: str
    season: str
    source_game_id: str
    game_id: int | None  # the played game's id, None while it is a fixture
    status: str  # 'final' (played and loaded) or 'scheduled'
    start_time: str
    time_confirmed: bool
    round_number: int | None
    phase: str | None
    arena: str | None
    home_score: int | None
    away_score: int | None
    home: PreviewSide
    away: PreviewSide
    standings: list = field(default_factory=list)  # analysis.standings Group(s) with either team, no repeats
    team_count: int = 0  # teams in the league's stat ranks
    head_to_head: list = field(default_factory=list)  # Meeting, every league, newest first
    team_names: dict = field(default_factory=dict)  # every team id above -> name


def league_loaded(competition):
    """False only for the NBA where its file isn't there (the public site)."""
    return competition != NBA or has_nba()


def _find_game(conn, code, source_game_id):
    """The game's facts as a dict, or None. A played game wins over its fixture."""
    played = conn.execute(
        """SELECT g.id, s.name, g.start_time, g.round_number, g.phase, g.home_team_id, g.away_team_id,
                  g.home_score, g.away_score
           FROM games g JOIN seasons s ON s.id = g.season_id JOIN competitions c ON c.id = s.competition_id
           WHERE c.source_competition_id = ? AND g.source_game_id = ?""", (code, source_game_id)).fetchone()
    fixture = conn.execute(
        """SELECT s.name, f.start_time, f.time_confirmed, f.round_number, f.phase, f.home_team_id, f.away_team_id,
                  f.venue
           FROM fixtures f JOIN seasons s ON s.id = f.season_id JOIN competitions c ON c.id = s.competition_id
           WHERE c.source_competition_id = ? AND f.source_game_id = ?""", (code, source_game_id)).fetchone()
    if played:
        game_id, season, start, round_number, phase, home_id, away_id, home_score, away_score = played
        return dict(game_id=game_id, season=season, start_time=start, time_confirmed=True,
                    round_number=round_number, phase=phase, home_id=home_id, away_id=away_id,
                    home_score=home_score, away_score=away_score, arena=fixture[7] if fixture else None)
    if fixture:
        season, start, confirmed, round_number, phase, home_id, away_id, arena = fixture
        return dict(game_id=None, season=season, start_time=start, time_confirmed=bool(confirmed),
                    round_number=round_number, phase=phase, home_id=home_id, away_id=away_id,
                    home_score=None, away_score=None, arena=arena)
    return None


def _versus(conn, player_ids, opponent_id):
    """{player_id: Averages} over each player's loaded games against opponent_id (any club, any league)."""
    if not player_ids:
        return {}
    marks = ", ".join("?" for _ in player_ids)
    rows = conn.execute(
        f"""SELECT a.player_id, g.id, g.start_time, a.team_id, g.home_team_id, g.away_team_id,
                   g.home_score, g.away_score
            FROM game_appearances a JOIN games g ON g.id = a.game_id
            WHERE a.player_id IN ({marks}) AND a.team_id != ? AND ? IN (g.home_team_id, g.away_team_id)
              AND g.home_score IS NOT NULL""", [*player_ids, opponent_id, opponent_id]).fetchall()
    if not rows:
        return {}
    game_ids = sorted({r[1] for r in rows})
    stats = {}
    for start in range(0, len(game_ids), 500):  # SQLite caps the number of ? per statement
        chunk = game_ids[start:start + 500]
        for game_id, player_id, stat, value in conn.execute(
                f"""SELECT game_id, player_id, stat_name, stat_value FROM game_stats
                    WHERE entity_type = 'player' AND period = 'match' AND player_id IN ({marks})
                      AND game_id IN ({', '.join('?' for _ in chunk)})""", [*player_ids, *chunk]):
            stats.setdefault((game_id, player_id), {})[stat] = value
    logs = {}
    for player_id, game_id, start, team_id, home_id, away_id, home_score, away_score in rows:
        home = team_id == home_id
        line = stats.get((game_id, player_id), {})
        logs.setdefault(player_id, []).append(GameLogRow(
            game_id, start, "", "", team_id, opponent_id, "home" if home else "away",
            home_score if home else away_score, away_score if home else home_score, None,
            {stat: line.get(stat) for stat in LOG_STATS}))
    return {player_id: averages(games) for player_id, games in logs.items()}


def _streak(games):
    """'W3' / 'L1' from games oldest first, None without games."""
    if not games:
        return None
    won = [g.team_score > g.opponent_score for g in games]
    count = 0
    for result in reversed(won):
        if result != won[-1]:
            break
        count += 1
    return f"{'W' if won[-1] else 'L'}{count}"


def _leaders(players, team_games):
    """Leader per LEADER_STATS among players with at least half of the team's games (else anyone)."""
    enough = [p for p in players if p.averages.games * 2 >= team_games] or players
    leaders = []
    for stat in LEADER_STATS:
        best = max((p for p in enough if p.averages.per_game.get(stat) is not None),
                   key=lambda p: p.averages.per_game[stat], default=None)
        if best is not None:
            leaders.append(Leader(stat, best.player_id, best.name, best.averages.per_game[stat], best.averages.games))
    return leaders


def _side(page, versus):
    side = PreviewSide(page.team_id, page.name, page.wins, page.losses, page.home, page.away)
    form = page.games[-FORM_GAMES:]
    side.last_10 = (sum(g.team_score > g.opponent_score for g in form),
                    sum(g.team_score < g.opponent_score for g in form))
    side.streak = _streak(page.games)
    side.standing = page.standing
    side.venue_games = {"home": sum(page.home), "away": sum(page.away)}
    side.stats = page.stats
    side.players = [PreviewPlayer(p.player_id, p.name, p.bio, p.averages, versus.get(p.player_id))
                    for p in page.players]
    side.leaders = _leaders(side.players, len(page.games))
    return side


def _season_games(conn, team_id, season):
    """[SeasonGame]: the team's played games of the season in every league, newest first."""
    rows = conn.execute(
        """SELECT g.id, g.start_time, c.source_competition_id, g.phase, g.round_number, g.home_team_id,
                  g.away_team_id, g.home_score, g.away_score, g.is_neutral_venue
           FROM games g JOIN seasons s ON s.id = g.season_id JOIN competitions c ON c.id = s.competition_id
           WHERE s.name = ? AND ? IN (g.home_team_id, g.away_team_id) AND g.home_score IS NOT NULL
           ORDER BY g.start_time DESC, g.id DESC""", (season, team_id)).fetchall()
    games = []
    for game_id, start, code, phase, round_number, home_id, away_id, home_score, away_score, neutral in rows:
        home = team_id == home_id
        games.append(SeasonGame(
            game_id, start, LEAGUE.get(code, code), phase, round_number,
            "neutral" if neutral else ("home" if home else "away"), away_id if home else home_id,
            home_score if home else away_score, away_score if home else home_score))
    return games


def _meetings(conn, team_a, team_b):
    rows = conn.execute(
        """SELECT g.id, g.start_time, c.source_competition_id, s.name, g.home_team_id, g.away_team_id,
                  g.home_score, g.away_score
           FROM games g JOIN seasons s ON s.id = g.season_id JOIN competitions c ON c.id = s.competition_id
           WHERE ((g.home_team_id = ? AND g.away_team_id = ?) OR (g.home_team_id = ? AND g.away_team_id = ?))
             AND g.home_score IS NOT NULL
           ORDER BY g.start_time DESC, g.id DESC""", (team_a, team_b, team_b, team_a)).fetchall()
    return [Meeting(game_id, start, LEAGUE.get(code, code), season, home_id, away_id, home_score, away_score)
            for game_id, start, code, season, home_id, away_id, home_score, away_score in rows]


def game_preview(competition, source_game_id, now=None):
    """The GamePreview, or None when the league has no game with that id.

    competition: 'euroleague', 'eurocup', 'greek_league' or 'nba' (its averages and ranks: the regular season's).
    source_game_id: the league's own id, as the scores calendar gives it.
    now: ISO UTC time (tests), for ages; the current time by default.
    """
    if competition not in LEAGUE_PAGES:
        raise QueryError(f"competition must be one of {', '.join(LEAGUE_PAGES)}.")
    if not league_loaded(competition):
        return None
    now = now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = get_connection(competition)
    try:
        game = _find_game(conn, LEAGUE_PAGES[competition], source_game_id)
    finally:
        conn.close()
    if game is None:
        return None
    home_id, away_id, season = game["home_id"], game["away_id"], game["season"]
    pages = {tid: team_page(tid, competition, season, now) for tid in (home_id, away_id)}

    conn = get_connection(competition)
    try:
        versus = {tid: _versus(conn, [p.player_id for p in pages[tid].players], other)
                  for tid, other in ((home_id, away_id), (away_id, home_id))}
        meetings = _meetings(conn, home_id, away_id)
        season_games = {tid: _season_games(conn, tid, season) for tid in (home_id, away_id)}
        opponents = {g.opponent_id for games in season_games.values() for g in games}
        injuries = {tid: team_injuries(conn, tid) for tid in (home_id, away_id)}
        wanted = sorted({home_id, away_id, *opponents})
        names = dict(conn.execute(f"SELECT id, name FROM teams WHERE id IN ({', '.join('?' for _ in wanted)})",
                                  wanted).fetchall())
    finally:
        conn.close()

    preview = GamePreview(
        competition, season, source_game_id, game["game_id"], "final" if game["game_id"] else "scheduled",
        game["start_time"], game["time_confirmed"], game["round_number"], game["phase"], game["arena"],
        game["home_score"], game["away_score"], _side(pages[home_id], versus[home_id]),
        _side(pages[away_id], versus[away_id]), head_to_head=meetings)
    for page in pages.values():
        names.update(page.team_names)
        if page.standings is not None and all(g.name != page.standings.name for g in preview.standings):
            preview.standings.append(page.standings)
        preview.team_count = max(preview.team_count, page.team_count)
    preview.home.injuries, preview.away.injuries = injuries[home_id], injuries[away_id]
    for side in (preview.home, preview.away):
        side.season_games = season_games[side.team_id]
        side.stats = _team_stats(side.team_id, competition, season, None, ALL_ADVANCED_STATS)[1]
        side.venue_stats = {venue: _team_stats(side.team_id, competition, season, venue, ALL_ADVANCED_STATS)[1]
                            for venue in ("home", "away")}
    preview.team_names = names
    return preview
