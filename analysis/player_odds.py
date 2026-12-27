"""Bookmakers' lines on one game's players, for the Player picks page: the last reading before tip-off.

The lines come from PropLine (ingestion/propline.py) into data/odds/odds.db, on the user's PC only. Opening the
page asks for them (ingestion.propline.refresh); nothing here makes a request.
"""
from dataclasses import dataclass, field

from analysis import odds


@dataclass
class PlayerOdds:
    fetched_at: str | None = None  # ISO UTC; None: no lines yet
    lines: list = field(default_factory=list)  # {player_id, market, bookmaker, line, over_price, under_price}


def player_odds(competition, source_game_id, odds_db=None):
    db = odds.connect(odds_db)
    try:
        last = db.execute("SELECT MAX(fetched_at) FROM player_lines WHERE competition = ? AND source_game_id = ?",
                          (competition, source_game_id)).fetchone()[0]
        rows = db.execute(
            """SELECT player_id, market, bookmaker_name, line, over_price, under_price FROM player_lines
               WHERE competition = ? AND source_game_id = ? AND fetched_at = ? AND player_id IS NOT NULL
               ORDER BY player_id, market, bookmaker""", (competition, source_game_id, last)).fetchall()
    finally:
        db.close()
    names = ("player_id", "market", "bookmaker", "line", "over_price", "under_price")
    return PlayerOdds(last, [dict(zip(names, row)) for row in rows])
