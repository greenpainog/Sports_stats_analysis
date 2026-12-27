"""What a matchup looks like this week, beyond the season ratings: the user's Greek league x-factors.

A Euroleague or EuroCup club in the Greek league (GBL) is often not the team its ratings describe:
- it plays twice a week;
- the GBL rule on Greek players shortens its rotation;
- absences hit harder;
- its stars carry heavy minutes.

So for each team this gives, from games before tip-off only:
- schedule: games in the last 7 and 14 days (every league) and the game just before;
- league form: the record and last margins in this game's league alone, when the team also plays another competition;
- rotation: how many players got 10+ minutes in its last games of this league, the top 7's share of the
  minutes and (in the GBL) the Greek players' share, next to the same in its other competition and the league's
  average;
- workload: its heaviest minutes over the last 14 days, every league;
- absences: the latest injury report (Basketnews, sent with the bookmark), never guessed from missed games.

These are reasons shown next to a line, not weights in the model.
"""

from dataclasses import dataclass, field
from datetime import datetime

from analysis.stat_query import LEAGUE_PAGES
from database.db import NBA, get_connection

LEAGUE_SHORT = {"E": "Euroleague", "U": "EuroCup", "GBL": "GBL", LEAGUE_PAGES[NBA]: "NBA"}
ROTATION_GAMES = 5  # the team's last games of a league
ROTATION_MINUTES = 10  # a player "in the rotation" played this much
TOP = 7
LOAD_DAYS = 14
LOAD_SHOWN = 3
FORM_GAMES = 5
REPORT_DAYS = 10  # older injury reports aren't shown
GREEK = "Greece"


@dataclass
class Rotation:
    games: int
    players: float  # average players with ROTATION_MINUTES+ a game
    top_share: float  # the TOP most-used players' share of the minutes
    greek_share: float | None  # Greek players' share of the minutes (None: nationality unknown for many)


@dataclass
class TeamFactors:
    team_id: int
    name: str
    sentences: list = field(default_factory=list)


def _games(n):
    return f"{n} game" if n == 1 else f"{n} games"


def _days(earlier, later):
    a = datetime.fromisoformat(earlier.replace("Z", "+00:00"))
    b = datetime.fromisoformat(later.replace("Z", "+00:00"))
    return (b - a).total_seconds() / 86400


def _team_games(conn, team_id, before, since):
    """(game_id, start, code, home_id, away_id, home_score, away_score) of played games, newest first."""
    return conn.execute(
        """SELECT g.id, g.start_time, c.source_competition_id, g.home_team_id, g.away_team_id, g.home_score,
                  g.away_score
           FROM games g JOIN seasons s ON s.id = g.season_id JOIN competitions c ON c.id = s.competition_id
           WHERE ? IN (g.home_team_id, g.away_team_id) AND g.home_score IS NOT NULL
             AND g.start_time < ? AND g.start_time >= ?
           ORDER BY g.start_time DESC""", (team_id, before, since)).fetchall()


def _margin(game, team_id):
    _id, _start, _code, home, _away, hs, as_ = game
    return hs - as_ if home == team_id else as_ - hs


def _minutes(conn, game_ids, team_id=None):
    """{game_id: [(player_id, minutes, country)]} for the given games (one team's players, or all)."""
    if not game_ids:
        return {}
    out = {}
    for start in range(0, len(game_ids), 500):
        chunk = game_ids[start:start + 500]
        marks = ",".join("?" * len(chunk))
        rows = conn.execute(
            f"""SELECT gs.game_id, gs.team_id, gs.player_id, gs.stat_value, p.country
                FROM game_stats gs JOIN players p ON p.id = gs.player_id
                WHERE gs.game_id IN ({marks}) AND gs.entity_type = 'player' AND gs.stat_name = 'minutes'
                  AND gs.period = 'match' AND gs.stat_value > 0""", chunk).fetchall()
        for game_id, tid, player_id, minutes, country in rows:
            if team_id is None or tid == team_id:
                out.setdefault((game_id, tid), []).append((player_id, minutes, country))
    return out


def _rotation(per_game, greek):
    """Rotation over a list of one team's games, each [(player_id, minutes, country)]."""
    games = [g for g in per_game if g]
    if not games:
        return None
    players = sum(sum(m >= ROTATION_MINUTES for _p, m, _c in g) for g in games) / len(games)
    totals, countries = {}, {}
    for g in games:
        for player_id, minutes, country in g:
            totals[player_id] = totals.get(player_id, 0) + minutes
            countries[player_id] = country
    everyone = sum(totals.values())
    top = sum(sorted(totals.values(), reverse=True)[:TOP])
    known = sum(m for p, m in totals.items() if countries[p])
    greek_share = (sum(m for p, m in totals.items() if countries[p] == GREEK) / everyone
                   if greek and everyone and known >= 0.8 * everyone else None)
    return Rotation(len(games), players, top / everyone if everyone else 0, greek_share)


def _rotation_text(r):
    greek = f", Greek players {r.greek_share:.0%} of the minutes" if r.greek_share is not None else ""
    return f"{r.players:.1f} players with {ROTATION_MINUTES}+ minutes, top {TOP} play {r.top_share:.0%}{greek}"


def _league_rotation(conn, code, season, before):
    """The league's average rotation: each team's last ROTATION_GAMES games of it this season, averaged."""
    rows = conn.execute(
        """SELECT g.id, g.home_team_id, g.away_team_id FROM games g JOIN seasons s ON s.id = g.season_id
           JOIN competitions c ON c.id = s.competition_id
           WHERE c.source_competition_id = ? AND s.name = ? AND g.start_time < ? AND g.home_score IS NOT NULL
           ORDER BY g.start_time DESC""", (code, season, before)).fetchall()
    minutes = _minutes(conn, [r[0] for r in rows])
    by_team = {}
    for game_id, home, away in rows:
        for team in (home, away):
            if len(by_team.setdefault(team, [])) < ROTATION_GAMES and (game_id, team) in minutes:
                by_team[team].append(minutes[(game_id, team)])
    teams = [r for r in (_rotation(games, code == "GBL") for games in by_team.values()) if r]
    if len(teams) < 4:
        return None
    greek = [r.greek_share for r in teams if r.greek_share is not None]
    return Rotation(ROTATION_GAMES, sum(r.players for r in teams) / len(teams),
                    sum(r.top_share for r in teams) / len(teams), sum(greek) / len(greek) if greek else None)


def _names(conn, ids):
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    return dict(conn.execute(f"SELECT id, name FROM teams WHERE id IN ({marks})", sorted(ids)).fetchall())


def _players(conn, ids):
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    return dict(conn.execute(f"SELECT id, name FROM players WHERE id IN ({marks})", sorted(ids)).fetchall())


def team_factors(conn, team_id, code, season, season_start, before, league_rotation=None, added=(),
                 removed=(), injuries=None):
    """The sentences for one team before a game of league `code` starting at `before`.
    added, removed: the reader's own changes to the injury report (player ids); injuries: {player_id: Injury}."""
    name = _names(conn, {team_id}).get(team_id, "?")
    games = _team_games(conn, team_id, before, season_start)
    result = TeamFactors(team_id, name)
    if not games:
        return result
    say = result.sentences.append
    leagues = "" if code == LEAGUE_PAGES[NBA] else " (every league)"
    others = _names(conn, {g[3] if g[4] == team_id else g[4] for g in games})

    # Schedule.
    last = games[0]
    rest = _days(last[1], before)
    week = sum(_days(g[1], before) <= 7 for g in games)
    fortnight = sum(_days(g[1], before) <= 14 for g in games)
    opponent = others.get(last[3] if last[4] == team_id else last[4], "?")
    margin = _margin(last, team_id)
    where = "vs" if last[3] == team_id else "at"
    say(f"{name}: {_games(week)} in the last 7 days and {fortnight} in the last 14{leagues}; last played "
        f"{rest:.1f} days before, {'W' if margin > 0 else 'L'} {margin:+d} {where} {opponent} "
        f"({LEAGUE_SHORT.get(last[2], last[2])}).".replace(" (NBA)", ""))

    # Form in this league alone, for teams in two competitions.
    codes = {g[2] for g in games}
    here = [g for g in games if g[2] == code]
    if len(codes) > 1 and here:
        wins = sum(_margin(g, team_id) > 0 for g in here)
        shown = "; ".join(f"{'W' if _margin(g, team_id) > 0 else 'L'} {_margin(g, team_id):+d} "
                          f"{'vs' if g[3] == team_id else 'at'} {others.get(g[3] if g[4] == team_id else g[4], '?')}"
                          for g in here[:FORM_GAMES])
        say(f"{name} in the {LEAGUE_SHORT.get(code, code)} alone this season: {wins}-{len(here) - wins}; last "
            f"{min(FORM_GAMES, len(here))}: {shown}.")

    # Rotation in this league, next to its other competition and the league's average.
    minutes = _minutes(conn, [g[0] for g in games], team_id)
    per_game = lambda gs: [minutes.get((g[0], team_id), []) for g in gs]  # noqa: E731
    here_rotation = _rotation(per_game(here[:ROTATION_GAMES]), code == "GBL")
    if here_rotation:
        parts = [f"last {here_rotation.games} {LEAGUE_SHORT.get(code, code)} games: {_rotation_text(here_rotation)}"]
        elsewhere = [g for g in games if g[2] != code][:ROTATION_GAMES]
        other = _rotation(per_game(elsewhere), code == "GBL")
        if other and len(elsewhere) >= 3:
            other_league = LEAGUE_SHORT.get(elsewhere[0][2], elsewhere[0][2])
            parts.append(f"last {other.games} {other_league} games: {_rotation_text(other)}")
        if league_rotation:
            parts.append(f"{LEAGUE_SHORT.get(code, code)} average: {_rotation_text(league_rotation)}")
        say(f"{name} rotation - " + "; ".join(parts) + ".")

    # Workload over the last 14 days, every league.
    recent = [g for g in games if _days(g[1], before) <= LOAD_DAYS]
    load = {}
    for g in recent:
        for player_id, m, _country in minutes.get((g[0], team_id), []):
            total, count = load.get(player_id, (0.0, 0))
            load[player_id] = (total + m, count + 1)
    heaviest = sorted(load.items(), key=lambda kv: -kv[1][0])[:LOAD_SHOWN]
    if heaviest:
        names = _players(conn, {p for p, _ in heaviest})
        say(f"{name} heaviest minutes, last {LOAD_DAYS} days{leagues}: " + "; ".join(
            f"{names.get(p, '?')} {total:.0f} min in {count} games" for p, (total, count) in heaviest) + ".")

    # Absences, from the latest report (never inferred from missed games).
    rows = conn.execute(
        """SELECT p.name, i.status, i.reported_at, i.source, i.player_id FROM injuries i JOIN players p ON p.id = i.player_id
           WHERE i.team_id = ? AND i.status != 'available' ORDER BY i.status, p.name""", (team_id,)).fetchall()
    rows = [r for r in rows if _days(r[2], before) <= REPORT_DAYS and r[4] not in added and r[4] not in removed]
    if rows:
        say(f"{name} on the injury report ({rows[0][3].capitalize()}, {rows[0][2][:10]}): "
            + ", ".join(f"{player} ({status})" for player, status, _at, _src, _id in rows) + ".")
    mine = sorted(injuries[i].name for i in added if injuries[i].team_id == team_id)
    if mine:
        say(f"{name}, marked out by you: " + ", ".join(mine) + ".")
    return result


def game_factors(code, season, home_id, away_id, before, added=(), removed=(), injuries=None):
    """{'home': TeamFactors, 'away': TeamFactors} for a game of league `code` starting at `before`."""
    conn = get_connection(NBA if code == LEAGUE_PAGES[NBA] else None)
    try:
        season_start = conn.execute(
            """SELECT MIN(g.start_time) FROM games g JOIN seasons s ON s.id = g.season_id
               WHERE s.name = ?""", (season,)).fetchone()[0] or before
        # A team's season starts with its first game of any league that season (the Euroleague can start first).
        league_rotation = _league_rotation(conn, code, season, before)
        return {side: team_factors(conn, tid, code, season, season_start, before, league_rotation, added, removed,
                                   injuries)
                for side, tid in (("home", home_id), ("away", away_id))}
    finally:
        conn.close()
