"""One game's player picks: each player's projected line, and the sides of the bookmakers' lines to look at.

    game_player_picks("euroleague", "E2026-165")

Joins analysis/player_projections (the numbers) with each player's season so far (the reasons).
The page checks a bookmaker's own line from the mean and spread given for each market.

The picks are judged at the bookmakers' real lines only (`offers`; player_projections.real_line_pick): no line, no
pick. A player the model sees very differently from a bookmaker in any market gets none either (`far_off`).

Who's missing: for a game not yet played, the players the latest injury report (per Basketnews,
analysis/injuries.py) lists as out, unless the page says otherwise (`out`: "what if he's out").
So does a player listed as questionable or doubtful when bookmakers price at least PRICED_TEAMMATES of his team
but not him. They leave the rows, and the model hands their minutes and output to the teammates who play
(player_projections, point 5); each row keeps what he'd get if everyone played, for comparison.
Every player's report status is shown, and a player listed out or doubtful gets no pick.

The opponent: the model scales each player's output by what the opponent allows players of his
position (player_projections, point 6); each team shows what its opponent allows, and each pick
says how much of it came from the opponent. His own games against this opponent didn't help in the
backtest, so they're only listed as a reason to weigh.

Blowout risk: when the team model expects a lopsided game, a share of each starter's minutes comes off
(player_projections, point 7); each team says so, and each pick it moves says by how much.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone

from analysis.game_preview import _find_game, league_loaded
from analysis.injuries import Injury, team_injuries
from analysis.injury_report import report_name
from analysis.player_projections import (DEFAULT_SETTINGS, MARKET_NAMES, MARKETS, PICK_FROM,
                                         PICK_MARKETS, PICK_MAX_GAP, PICK_MIN_PRICE, REGULAR_MINUTES, SAME_POSITION,
                                         cached_player_lines, game_player_projections, market_value,
                                         real_line_pick, settings_for)

OPPONENT_SMALL_GAMES = 5  # fewer of the opponent's games this season: flagged as a small sample
from analysis.projections import cached_games, cached_models_before
from analysis.stat_query import LEAGUE_PAGES, QueryError
from database.db import NBA, get_connection

PICK_MIN_GAMES = 3  # his games this season (the backtest's rule)
NO_PICK_STATUSES = ("out", "doubtful")  # on the latest injury report
PICKS_PER_PLAYER = 2
PICKS_SHOWN = 12
LAST_GAMES = 5
SMALL_SAMPLE_GAMES = 3
OUT = "out"  # the report's status that counts as missing
UNSURE = ("questionable", "doubtful")  # missing too when bookmakers price his teammates but not him
PRICED_TEAMMATES = 5  # priced players his team needs before a missing line says anything
PRICES_HOURS = 24  # lines read longer ago than this say nothing about who plays
MY_CHANGE = "you"  # the source of an injury the reader added
MOVED = 0.05  # a change smaller than this (minutes, or a market's mean) isn't shown


@dataclass
class MarketLine:
    market: str
    label: str
    mean: float
    low: int | None  # 80% range (10th to 90th percentile)
    high: int | None
    variance: float | None  # the curve's spread, for checking a line (None: not enough past misses yet)
    shrink: float  # a chance is pulled toward 50-50 by this (CHANCE_SHRINK)
    season_average: float | None
    last_games: list  # his latest games first
    versus: list  # his games against this opponent this season, latest first
    everyone_mean: float | None = None  # the projection if nobody was missing (None: no change)
    without_opponent: float | None = None  # the projection without the opponent's defence (None: no change)


@dataclass
class PlayerRow:
    player_id: int
    name: str
    position: str | None
    minutes: float
    games: int  # his games this season before tip-off, every league
    league_games: int
    season_minutes: float | None
    note: str | None
    markets: list  # MarketLine
    injury: str | None = None  # his status on the latest injury report (games not yet played)
    everyone_minutes: float | None = None  # projected minutes if nobody was missing (None: no change)
    blowout_minutes: float | None = None  # the minutes blowout risk takes off (None: none)


@dataclass
class MissingPlayer:
    player_id: int
    name: str
    status: str | None  # on the latest injury report
    minutes: float | None  # his projected minutes, when the model counts him
    handed_out: float | None  # the minutes the model hands to his teammates (absence_minutes x presence x minutes)
    note: str | None  # why nothing moves for him


@dataclass
class Allowed:
    """What the opponent allows one position in one market: change in % next to what players usually get."""

    position: str
    market: str
    label: str
    change: float  # +6.0: 6% more than usual


@dataclass
class Pick:
    player_id: int
    name: str
    side_key: str  # 'home' or 'away'
    market: str
    side: str  # 'over' or 'under'
    line: float
    text: str
    probability: float
    mean: float
    bookmaker: str
    price: float
    book_probability: float  # in the bookmaker's own prices, his margin taken out
    reasons: list = field(default_factory=list)


@dataclass
class FarOff:
    """A player the model sees very differently from a bookmaker (his widest gap): no picks on him."""

    player_id: int
    name: str
    label: str
    line: float
    bookmaker: str
    mean: float


@dataclass
class GamePlayerPicks:
    competition: str
    season: str
    source_game_id: str
    start_time: str
    home_id: int
    away_id: int
    names: dict  # team id -> name
    possessions: float | None
    players: dict  # 'home'/'away' -> [PlayerRow]
    picks: list  # Pick
    method: list
    missing: dict = field(default_factory=dict)  # 'home'/'away' -> [MissingPlayer]
    out_from: str = "report"  # who said who's missing: 'report' (the injury report) or 'page' ("what if")
    # 'home'/'away' -> {"games": the opponent's games this season, "items": [Allowed]}: the defence that side faces
    allows: dict = field(default_factory=dict)
    # 'home'/'away' -> {"margin": the team's expected margin, "share": of each player's minutes above
    # blowout_pivot that comes off} or None: blowout risk
    blowout: dict = field(default_factory=dict)
    far_off: list = field(default_factory=list)  # FarOff, one per player


@dataclass
class _Game:
    start_time: str
    competition: str
    opponent_id: int
    possessions: float
    minutes: float
    values: dict  # market -> value


def _season_games(player_ids, season, before, competition=None):
    """{player_id: [_Game]} this season before `before`, every league played together with
    `competition`, oldest first."""
    games, (lines, _) = cached_games(competition), cached_player_lines(competition)
    wanted = set(player_ids)
    found = {player_id: [] for player_id in wanted}
    for competition, played in games.items():
        for game in played:
            if game.season != season or game.start_time >= before:
                continue
            for line in lines.get(game.game_id, ()):
                if line.player_id in wanted:
                    opponent = game.away_id if line.team_id == game.home_id else game.home_id
                    found[line.player_id].append(_Game(
                        game.start_time, competition, opponent, game.possessions, line.minutes,
                        {market: market_value(market, line.counts) for market in MARKETS}))
    for history in found.values():
        history.sort(key=lambda g: g.start_time)
    return found


def _average(values):
    return sum(values) / len(values) if values else None


def _number(value):
    return f"{value:g}" if float(value).is_integer() else f"{value:.1f}"


def _moved(value, before):
    return None if before is None or abs(value - before) < MOVED else round(before, 2)


def _row(name, projection, history, opponent_id, injury=None, everyone=None):
    """A PlayerRow from his projection and this season's games; `everyone`: his projection if nobody was missing."""
    recent = list(reversed(history[-LAST_GAMES:]))
    versus = [g for g in reversed(history) if g.opponent_id == opponent_id]
    markets = []
    for market in MARKETS:
        average = _average([g.values[market] for g in history])
        spread = projection.range(market)
        variance = projection.variances.get(market)
        markets.append(MarketLine(
            market, MARKET_NAMES[market], round(projection.means[market], 2), spread[0] if spread else None,
            spread[1] if spread else None, None if variance is None else round(variance, 4),
            projection.settings.shrink(market), None if average is None else round(average, 2),
            [g.values[market] for g in recent], [g.values[market] for g in versus],
            _moved(projection.means[market], everyone.means[market] if everyone else None),
            _moved(projection.means[market], projection.opponent["without"][market] if projection.opponent else None)))
    if not history:
        note = "No games this season yet: this leans on earlier seasons and the league average for his position."
    elif len(history) < SMALL_SAMPLE_GAMES:
        note = f"Only {len(history)} game{'s' if len(history) > 1 else ''} this season: a rough guess."
    else:
        note = None
    off = -projection.blowout["minutes"] if projection.blowout else 0.0
    return PlayerRow(projection.player_id, name, projection.position, round(projection.minutes, 1), len(history),
                     projection.league_games, round(_average([g.minutes for g in history]), 1) if history else None,
                     note, markets, injury, _moved(projection.minutes, everyone.minutes if everyone else None),
                     round(off, 1) if off >= MOVED else None)


def _reasons(row, market_line, history, possessions, opponent_name, missing=(), opponent=None, blowout=None,
             competition=None):
    """The pick's reasons. blowout: {"team": its name, "margin"} when blowout risk moves his minutes."""
    label = market_line.label.lower()
    leagues = "" if competition == NBA else " (every league)"
    elsewhere = "earlier seasons" if competition == NBA else "earlier seasons and other leagues"
    low, high = market_line.low, market_line.high
    reasons = [f"Projection {market_line.mean:.1f} {label} in {row.minutes:.0f} minutes"
               + (f" (80% range {low} to {high})." if low is not None else ".")]
    recent = market_line.last_games
    reasons.append(f"This season {market_line.season_average:.1f} a game in {row.games} games{leagues}; "
                   f"last {len(recent)}, latest first: {', '.join(_number(v) for v in recent)}.")
    last_minutes = _average([g.minutes for g in history[-LAST_GAMES:]])
    reasons.append(f"Minutes: {row.minutes:.1f} projected; {last_minutes:.1f} a game in his last "
                   f"{min(LAST_GAMES, len(history))}, {row.season_minutes:.1f} this season.")
    played = sum(g.minutes for g in history)
    if played > 0 and row.minutes > 0:
        projected = market_line.mean / row.minutes * 36
        season = sum(g.values[market_line.market] for g in history) / played * 36
        if season > 0 and abs(projected / season - 1) >= 0.05:
            reasons.append(f"Per 36 minutes: {projected:.1f} projected, {season:.1f} this season (the model also "
                           f"weighs his {elsewhere}, and the league average for his position).")
    if missing and (row.everyone_minutes is not None or market_line.everyone_mean is not None):
        names = ", ".join(m.name for m in missing)
        minutes = row.everyone_minutes if row.everyone_minutes is not None else row.minutes
        mean = market_line.everyone_mean if market_line.everyone_mean is not None else market_line.mean
        reasons.append(f"Missing: {names}. With {'their' if len(missing) > 1 else 'his'} minutes and output "
                       f"shared out: {row.minutes:.1f} minutes and {market_line.mean:.1f} {label}; "
                       f"{minutes:.1f} and {mean:.1f} if everyone played.")
    before_mean = market_line.mean * (row.minutes + (row.blowout_minutes or 0)) / row.minutes if row.minutes else 0
    if blowout and row.blowout_minutes and round(before_mean, 1) != round(market_line.mean, 1):
        margin = blowout["margin"]
        reasons.append(f"Blowout risk: the team model has {blowout['team']} {'winning' if margin > 0 else 'losing'} "
                       f"by {abs(margin):.1f}, and starters tend to sit the end of lopsided games. So "
                       f"{row.blowout_minutes:.1f} of his minutes come off: {market_line.mean:.1f} {label}, "
                       f"{before_mean:.1f} without it.")
    without = market_line.without_opponent
    change = market_line.mean / without - 1 if opponent and without else 0
    if abs(change) >= 0.01:
        who = f"{row.position.lower()}s" if row.position else "players"
        games = opponent["games"]
        sample = (f" (only {games} game{'s' if games != 1 else ''}: a small sample, so the model keeps it close to "
                  "as usual)" if games < OPPONENT_SMALL_GAMES else "")
        reasons.append(f"{opponent_name}'s defence {'adds' if change > 0 else 'takes'} {abs(change):.0%} "
                       f"{'to' if change > 0 else 'off'} his {label} ({market_line.mean:.1f}; {without:.1f} "
                       f"without it): {who} have got {'more' if change > 0 else 'less'} than usual against it in "
                       f"its {games} games this season{sample}.")
    usual = _average([g.possessions for g in history])
    if possessions is not None and usual is not None and abs(possessions - usual) >= 2:
        pace = "faster" if possessions > usual else "slower"
        reasons.append(f"Pace: {possessions:.1f} possessions expected, {pace} than the {usual:.1f} of his games "
                       f"this season.")
    if market_line.versus:
        reasons.append(f"Against {opponent_name} this season: {', '.join(_number(v) for v in market_line.versus)} "
                       f"(not in the model: on earlier seasons a player's own games against a team added nothing "
                       f"to its record against everyone; weigh it yourself).")
    if row.injury:
        reasons.append(f"On the latest injury report as {row.injury} (per {report_name(competition)}): a line is void if he "
                       f"doesn't play.")
    return reasons


def _picks(players, projections, histories, possessions, names, opponent, missing, blowout=None, competition=None,
           offers=()):
    """([Pick], [FarOff]). Picks: PICK_FROM or more at a bookmaker's line, at most PICKS_PER_PLAYER per player,
    PICKS_SHOWN in all. offers: the bookmakers' lines (player_odds.PlayerOdds.lines); without any, no picks.
    blowout: 'home'/'away' -> {"team", "margin"} or None."""
    blowout = blowout or {}
    by_market = {}
    for offer in offers:
        by_market.setdefault((offer["player_id"], offer["market"]), []).append(offer)
    candidates, far = [], {}
    for side, rows in players.items():
        for row in rows:
            if row.games < PICK_MIN_GAMES or row.injury in NO_PICK_STATUSES:
                continue
            for m in row.markets:
                if m.market not in PICK_MARKETS:
                    continue
                found = real_line_pick(projections[row.player_id], m.market, by_market.get((row.player_id, m.market), ()))
                if found is None:
                    continue
                if found.matches:
                    candidates.append((found.chance, side, row, m, found))
                elif row.player_id not in far or found.chance - found.book_chance > far[row.player_id][0]:
                    far[row.player_id] = (found.chance - found.book_chance, FarOff(
                        row.player_id, row.name, m.label.lower(), found.line, found.bookmaker, m.mean))
    candidates = [c for c in candidates if c[2].player_id not in far]  # the model misses something about him
    candidates.sort(key=lambda c: (-c[0], c[2].name, c[3].market))
    picks, per_player = [], {}
    for chance, side, row, m, found in candidates:
        if per_player.get(row.player_id, 0) >= PICKS_PER_PLAYER:
            continue
        per_player[row.player_id] = per_player.get(row.player_id, 0) + 1
        text = f"{row.name}: {found.side.title()} {found.line:g} {m.label.lower()}"
        counted = [p for p in missing[side] if p.handed_out]
        picks.append(Pick(row.player_id, row.name, side, m.market, found.side, found.line, text, round(chance, 3),
                          m.mean, found.bookmaker, found.price, round(found.book_chance, 3), _reasons(row, m, histories[row.player_id], possessions,
                                           names[opponent[side]], counted, projections[row.player_id].opponent,
                                           blowout.get(side), competition)))
        if len(picks) == PICKS_SHOWN:
            break
    return picks, [f for _, f in sorted(far.values(), key=lambda x: -x[0])]


def _method(possessions, competition=None):
    nba, settings = competition == NBA, settings_for(competition)
    pace = (f"scaled to the {possessions:.1f} possessions the team model expects in this game"
            if possessions is not None else "at the usual pace of his games")
    return [
        f"Minutes from his recent games: a game counts half after {settings.minutes_half_life:g} of his games"
        + ("." if nba else ", and games in another league count 10% (rotations differ between leagues)."),
        "Output per possession on the floor (shots, rebounds, assists and the rest) from a longer run of his "
        "games, mixed with the league average for his position.",
        f"Every counting stat is {pace}. Points = 2 x 2-pointers + 3 x 3-pointers + free throws; the combos are "
        "sums.",
        "The chance of each side of a line comes from a count curve fitted to the model's past misses in this "
        "league.",
        f"Picks: only at a line a bookmaker offers now. The model gives that side {PICK_FROM:.0%} or more, and is at "
        f"most {100 * PICK_MAX_GAP:.0f} points above the chance in the bookmaker's own prices (his margin taken out). "
        "A wider gap usually means the bookmaker knows something the model doesn't, so a player with one in any "
        f"market gets no pick. Nor does a price under {PICK_MIN_PRICE:.2f}. Players with "
        f"{PICK_MIN_GAMES}+ games this season and 15+ projected minutes, at most {PICKS_PER_PLAYER} per player.",
        _absences_method(settings, competition),
        "The opponent's defence: what players got against this opponent this season next to what they usually "
        "get (so a team that faced good shooters isn't blamed for their usual threes), for guards, forwards and "
        f"centers. Recent games count more, {'' if nba else 'its games in its other league count half, '}and a few games say "
        "little: it's mixed with \"as usual\" until they add up. On earlier seasons this brought the "
        "projections closer. A player's own games against the opponent added nothing on top, so they're "
        "listed in the reasons but left out of the numbers.",
        _blowout_method(settings, nba),
        "A projection assumes he plays; bookmakers void a line when he doesn't. "
        f"Before tip-off, players the latest injury report (per {report_name(competition)}) lists as out or doubtful "
        f"get no pick. One listed as uncertain counts as out when bookmakers price {PRICED_TEAMMATES}+ of his team "
        "but not him.",
    ]


def _blowout_method(settings=DEFAULT_SETTINGS, nba=False):
    if settings.blowout_weight <= 0:
        return "Not in the model: blowout risk (starters sitting out the end of a lopsided game)."
    return (f"Blowout risk: when the team model expects either side to win by more than {settings.blowout_from:g}, "
            f"starters tend to sit the end of the game. So a share of each player's minutes above "
            f"{settings.blowout_pivot:g} comes off: {settings.blowout_weight:.0%} for each point of the margin "
            f"above {settings.blowout_from:g}, at most {settings.blowout_cap:.0%}; his output per minute stays. "
            "The margin is the team model's from the two teams' ratings, before who's missing."
            + (" The NBA's own numbers, picked on its 2024-26 games." if nba else " On the backtest, "
            "starters (25+ minutes) in games expected to go 12+ either way had been projected 2.4 minutes too "
            "many; now 0.3 (2024-26), 0.5 on 2026-27's 32. The bench stays as it is: giving it more minutes made "
            "its projections worse (garbage time often goes to players without a projection)."))


def _absences_method(settings=DEFAULT_SETTINGS, competition=None):
    nba = competition == NBA
    share = settings.absence_minutes
    who = (f"before tip-off, the players the latest injury report (per {report_name(competition)}) lists as out, or "
           "the ones you mark out")
    text = (f"Who's missing: {who}. A missing regular ({REGULAR_MINUTES}+ projected minutes) leaves ")
    if share <= 0:
        return text + "nothing to hand out: on earlier seasons, handing out his minutes made the projections worse."
    position = ("almost all to his own position" if SAME_POSITION >= 50
                else f"{SAME_POSITION:g} times as much to his own position")
    text += f"{share:.0%} of his minutes to the teammates who play, {position} and to those with room for minutes."
    replaced = settings.absence_replacement
    if replaced > 0 and not nba:
        text += (f" {replaced:.0%} of that goes instead to the teammates who come on when he sits, from this "
                 "season's play-by-play (Greek league games use the club's Euroleague or EuroCup minutes; without "
                 "play-by-play it all goes by position).")
    text += (" Only that much: on earlier seasons the player who "
             "comes in for him is usually already on the roster with minutes of his own, and handing out more "
             "made the projections worse. The fewer games he has played lately, the less moves: his teammates' "
             "recent games already show it.")
    if settings.absence_rates <= 0:
        text += (" His shots, rebounds and assists aren't shared out on top (that made the projections worse "
                 "too): the extra minutes bring their own.")
    else:
        text += (f" {settings.absence_rates:.0%} of the shots, rebounds and assists those extra minutes don't cover "
                 "is shared among his teammates too.")
    return text


def _missing(team, statuses, injuries, team_id, absent, settings=DEFAULT_SETTINGS):
    """[MissingPlayer] of one team: its roster's missing, most minutes handed out first, then anyone the report
    lists as out who hasn't played for the team this season."""
    rows = []
    for player_id, name, absence in team.missing:
        note = None if absence else (f"Under {REGULAR_MINUTES} projected minutes, or no games here lately: "
                                     "nobody's numbers move for him.")
        rows.append(MissingPlayer(player_id, name, statuses.get(player_id),
                                  round(absence.minutes, 1) if absence else None,
                                  round(settings.absence_minutes * absence.missing, 1) if absence else None,
                                  note))
    rows.sort(key=lambda m: (-(m.handed_out or 0), m.name))
    listed = {m.player_id for m in rows}
    for player_id, injury in sorted(injuries.items(), key=lambda item: item[1].name):
        if injury.team_id == team_id and player_id in absent and player_id not in listed:
            rows.append(MissingPlayer(player_id, injury.name, injury.status, None, None,
                                      "No games for them this season: nothing to hand out."))
    return rows


def _allows(team):
    """{"games", "items": [Allowed]} from a TeamProjection's opponent record, or None when there's none."""
    if team.allows is None:
        return None
    by_position, games = team.allows
    items = [Allowed(position, market, MARKET_NAMES[market], round(100 * (x - 1), 1))
             for position, markets in by_position.items() for market, x in markets.items()]
    return {"games": games, "items": items}


def unpriced_players(conn, game, injuries, odds):
    """The ids of the players the report is unsure about (UNSURE) and no bookmaker has a line on, though they price
    at least PRICED_TEAMMATES of his team. odds: player_odds.PlayerOdds, or None (the public site)."""
    if odds is None or not odds.fetched_at or not odds.lines:
        return set()
    read = datetime.fromisoformat(odds.fetched_at.replace("Z", "+00:00"))
    if (datetime.now(timezone.utc) - read).total_seconds() > PRICES_HOURS * 3600:
        return set()
    priced = {line["player_id"] for line in odds.lines}
    marks = ",".join("?" * len(priced))
    teams = dict(conn.execute(
        f"""SELECT team_id, COUNT(DISTINCT player_id) FROM game_appearances
            WHERE team_id IN (?, ?) AND player_id IN ({marks}) GROUP BY team_id""",
        (game["home_id"], game["away_id"], *priced)).fetchall())
    return {player_id for player_id, i in injuries.items() if i.status in UNSURE and player_id not in priced
            and teams.get(i.team_id, 0) >= PRICED_TEAMMATES}


def with_my_changes(conn, game, injuries, added, removed):
    """The report's {player_id: Injury} with a reader's own changes: `removed` players come off it, `added` ones are
    out, on whichever of the game's two teams they played for last (someone with no game for either is ignored)."""
    changed = {player_id: i for player_id, i in injuries.items() if player_id not in set(removed) - set(added)}
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for player_id in added:
        row = conn.execute(
            """SELECT p.name, a.team_id FROM game_appearances a JOIN games g ON g.id = a.game_id
               JOIN players p ON p.id = a.player_id WHERE a.player_id = ? AND a.team_id IN (?, ?)
               ORDER BY g.start_time DESC LIMIT 1""", (player_id, game["home_id"], game["away_id"])).fetchone()
        if row:
            changed[player_id] = Injury(player_id, row[0], row[1], OUT, "", now, MY_CHANGE)
    return changed


def who_is_missing(conn, game, out=None, added=(), removed=(), odds=None):
    """(injuries, absent, out_from) for a game (game_preview._find_game's row): the latest injury report's players
    of both teams, {player_id: Injury} (none for a game already played: the report is about now); the ids of the
    players missing the game; and who said so, 'report' (its "out", and unpriced_players) or 'page' (`out`, "what
    if he's out"). added, removed: the reader's own changes to the report (with_my_changes)."""
    injuries = {} if game["game_id"] else {
        i.player_id: i for tid in (game["home_id"], game["away_id"]) for i in team_injuries(conn, tid)}
    if (added or removed) and not game["game_id"]:
        injuries = with_my_changes(conn, game, injuries, added, removed)
    if out is None:
        listed = {player_id for player_id, i in injuries.items() if i.status == OUT}
        return injuries, listed | unpriced_players(conn, game, injuries, odds), "report"
    return injuries, set(out), "page"


def game_player_picks(competition, source_game_id, out=None, added=(), removed=(), odds=None):
    """The GamePlayerPicks, or None when the league has no game with that id.
    out: the ids of the players missing the game (the page's "what if he's out"); None: those the latest
    injury report lists as out (nobody for a game already played).
    added, removed: the reader's own changes to that report, as player ids.
    odds: the bookmakers' lines (player_odds.PlayerOdds) the picks are judged at; without them there are none.
    Raises QueryError when nothing earlier is known to project from."""
    if competition not in LEAGUE_PAGES:
        raise QueryError(f"competition must be one of {', '.join(LEAGUE_PAGES)}.")
    if not league_loaded(competition):
        return None
    conn = get_connection(competition)
    try:
        game = _find_game(conn, LEAGUE_PAGES[competition], source_game_id)
        if game is None:
            return None
        names = dict(conn.execute("SELECT id, name FROM teams WHERE id IN (?, ?)",
                                  (game["home_id"], game["away_id"])).fetchall())
        injuries, absent, out_from = who_is_missing(conn, game, out, added, removed, odds)
    finally:
        conn.close()
    home_id, away_id, season, start = game["home_id"], game["away_id"], game["season"], game["start_time"]
    team = cached_models_before(start, competition)[competition].project(competition, season, home_id, away_id,
                                                                         start_time=start)
    possessions = team.possessions if team is not None else None
    margin = team.means[("game", "margin")] if team is not None else None
    statuses = {player_id: injury.status for player_id, injury in injuries.items()}
    sides = game_player_projections(competition, season, home_id, away_id, start, possessions, absent=absent,
                                    expected_margin=margin)
    if not sides["home"].players and not sides["away"].players:
        raise QueryError("No earlier games for either roster to project from.")
    ids = {"home": home_id, "away": away_id}
    opponent = {"home": away_id, "away": home_id}
    histories = _season_games([p.player_id for t in sides.values() for _, p in t.players], season, start,
                              competition)
    players = {side: [_row(name, p, histories[p.player_id], opponent[side], statuses.get(p.player_id),
                           t.everyone.get(p.player_id)) for name, p in t.players] for side, t in sides.items()}
    missing = {side: _missing(t, statuses, injuries, ids[side], absent, settings_for(competition)) for side, t in sides.items()}
    projections = {p.player_id: p for t in sides.values() for _, p in t.players}
    blowout = {side: None if t.blowout is None else {"team": names.get(ids[side]), **t.blowout}
               for side, t in sides.items()}
    picks, far_off = _picks(players, projections, histories, possessions, names, opponent, missing, blowout,
                            competition, odds.lines if odds else ())
    return GamePlayerPicks(competition, season, source_game_id, start, home_id, away_id,
                           {ids["home"]: names.get(home_id, "Home"), ids["away"]: names.get(away_id, "Away")},
                           None if possessions is None else round(possessions, 1), players,
                           picks, _method(possessions, competition), missing, out_from,
                           {side: _allows(t) for side, t in sides.items()},
                           {side: None if b is None else {"margin": round(b["margin"], 1), "share": round(b["share"], 3)}
                            for side, b in blowout.items()}, far_off)
