"""A round's player picks at the bookmakers' real lines, best first, and how earlier ones did.

A coming game's picks are its Player picks (analysis/game_player_picks), judged at the last lines read. They are saved
in the odds file (data/odds/odds.db, table player_picks) each time they are made, so the last ones before tip-off stay
and can be scored once the game is played: nothing is worked out again with what is known later. Like the lines, they
never leave the user's PC.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone

from analysis import odds
from analysis.game_player_picks import game_player_picks
from analysis.player_odds import player_odds
from analysis.player_projections import COUNTED, MARKET_NAMES, market_value
from analysis.round_projections import current_round, league_rounds
from analysis.stat_query import QueryError
from database.db import get_connection

COLUMNS = ("source_game_id", "player_id", "player_name", "market", "side", "line", "bookmaker", "price", "probability",
           "book_probability", "mean")


@dataclass
class PlayerPick:
    source_game_id: str
    player_id: int
    name: str
    market: str
    side: str
    line: float
    bookmaker: str
    price: float
    probability: float
    book_probability: float
    mean: float
    result: str | None = None  # 'won', 'lost' or 'void' (he didn't play); None: not known yet
    actual: float | None = None

    @property
    def text(self):
        return f"{self.name} {self.side} {self.line:g} {MARKET_NAMES[self.market].lower()}"


@dataclass
class RoundPlayerPicks:
    picks: list  # [PlayerPick], the surest first
    priced: int  # the round's games with bookmakers' lines, or picks saved before tip-off
    left_out: int  # players without a pick because the model is far from a bookmaker
    record: dict = field(default_factory=dict)  # every scored pick of the league: picks, won, void, expected, returned


def _save(competition, source_game_id, picks, now=None):
    """Replace the game's saved picks with these."""
    now = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db = odds.connect()
    try:
        with db:
            db.execute("DELETE FROM player_picks WHERE competition = ? AND source_game_id = ?",
                       (competition, source_game_id))
            db.executemany(
                f"""INSERT INTO player_picks (competition, picked_at, {', '.join(COLUMNS)})
                    VALUES ({', '.join('?' * (len(COLUMNS) + 2))})""",
                [(competition, now, p.source_game_id, p.player_id, p.name, p.market, p.side, p.line, p.bookmaker,
                  p.price, p.probability, p.book_probability, p.mean) for p in picks])
    finally:
        db.close()


def _saved(competition):
    """{source_game_id: [PlayerPick]}, every saved pick of the league."""
    db = odds.connect()
    try:
        rows = db.execute(f"SELECT {', '.join(COLUMNS)} FROM player_picks WHERE competition = ?", (competition,)).fetchall()
    finally:
        db.close()
    found = {}
    for row in rows:
        found.setdefault(row[0], []).append(PlayerPick(*row))
    return found


def _score(competition, picks_by_game, game_ids):
    """Fill in result and actual for the picks of played games. game_ids: {source_game_id: our game id}."""
    conn = get_connection(competition)
    try:
        for source_game_id, picks in picks_by_game.items():
            game_id = game_ids.get(source_game_id)
            if game_id is None:
                continue
            for pick in picks:
                counts = dict(conn.execute(
                    f"""SELECT stat_name, COALESCE(stat_value, 0) FROM game_stats
                        WHERE game_id = ? AND player_id = ? AND entity_type = 'player' AND period = 'match'
                          AND stat_name IN ('minutes', {','.join('?' * len(COUNTED))})""",
                    (game_id, pick.player_id, *COUNTED)).fetchall())
                if not counts.pop("minutes", 0):
                    pick.result = "void"
                    continue
                pick.actual = market_value(pick.market, counts)
                over = pick.actual > pick.line
                pick.result = "won" if over == (pick.side == "over") else "lost"
    finally:
        conn.close()


def _record(picks):
    scored = [p for p in picks if p.result in ("won", "lost")]
    return {"picks": len(scored), "won": sum(p.result == "won" for p in scored),
            "void": sum(p.result == "void" for p in picks),
            "expected": round(sum(p.probability for p in scored) / len(scored), 3) if scored else None,
            "book_expected": round(sum(p.book_probability for p in scored) / len(scored), 3) if scored else None,
            "returned": round(sum(p.price for p in scored if p.result == "won"), 2)}


def round_player_picks(competition, key=None, added=(), removed=(), now=None):
    """The RoundPlayerPicks of one round (default: the current one), or None when there's no such round.
    Coming games: picked at the last saved lines, and saved. Games under way or played: the picks saved before."""
    now = now or datetime.now(timezone.utc)
    _season, rounds = league_rounds(competition)
    if not rounds:
        return None
    key = key or current_round(rounds).key
    games = next((games for r, games in rounds if r.key == key), None)
    if games is None:
        return None
    saved = _saved(competition)
    _score(competition, saved, {g.source_game_id: g.game_id for _, played in rounds for g in played})
    picks, priced, left_out = [], 0, 0
    for game in games:
        if game.game_id or game.start_time <= now.strftime("%Y-%m-%dT%H:%M:%SZ"):
            found = saved.get(game.source_game_id, [])
            priced += bool(found)
            picks += found
            continue
        lines = player_odds(competition, game.source_game_id)
        if not lines.lines:
            continue
        try:
            made = game_player_picks(competition, game.source_game_id, None, added, removed, lines)
        except QueryError:  # nobody to project yet
            continue
        priced += 1
        left_out += len(made.far_off)
        found = [PlayerPick(game.source_game_id, p.player_id, p.name, p.market, p.side, p.line, p.bookmaker, p.price,
                            p.probability, p.book_probability, p.mean) for p in made.picks]
        _save(competition, game.source_game_id, found, now)
        picks += found
    picks.sort(key=lambda p: (-p.probability, p.name, p.market))
    return RoundPlayerPicks(picks, priced, left_out, _record([p for found in saved.values() for p in found]))


def save_coming(competition):
    """Make and save the current round's picks (the evening odds job, after the lines). How many there are."""
    found = round_player_picks(competition)
    return len(found.picks) if found else 0
