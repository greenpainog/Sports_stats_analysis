"""Bookmakers' game lines from The Odds API, read back for a game's projection.

ingestion/odds_api.py fetches them into the market_lines table of the main database. Unlike the
bookmark's odds (analysis/odds.py, kept on the user's PC), these may be shown on the public site:
The Odds API's terms allow displaying its data in a website.

About 30 bookmakers price a Euroleague game, so the page shows one market line per market:
- winner: the median price of each team across the bookmakers;
- handicap and total: the line the most bookmakers offer (a tie goes to the one priced closest to
  even), with the median price of each side at that line.
"""

from dataclasses import dataclass, field
from statistics import median

from analysis.odds import Price
from database.db import get_connection

SOURCE = "The Odds API"
KIND_ORDER = {"winner": 0, "handicap": 1, "total": 2}


@dataclass
class Row:
    bookmaker: str  # the API's key: 'betsson'
    bookmaker_name: str  # 'Betsson'
    kind: str
    side: str
    line: float | None
    price: float
    updated_at: str | None


@dataclass
class MarketLines:
    fetched_at: str
    updated_at: str | None  # the newest change at any bookmaker
    books: int  # how many bookmakers priced the game
    consensus: list  # [(Price, books at that line)]
    bookmakers: list = field(default_factory=list)  # [(name, [Price])], by name


def _median(values):
    return round(median(values), 2)


def _sides(kind):
    return ("over", "under") if kind == "total" else ("home", "away")


def consensus(rows):
    """[(Price, books)]: both sides of every market at the market line."""
    return [c for kind in KIND_ORDER for c in _consensus(rows, kind)]


def _consensus(rows, kind):
    """[(Price, books)] for one market: both sides at the market line, or [] when no bookmaker has both."""
    first, second = _sides(kind)
    by_book = {}
    for r in rows:
        if r.kind == kind:
            by_book.setdefault(r.bookmaker, {})[r.side] = r
    pairs = [(b[first], b[second]) for b in by_book.values() if first in b and second in b]
    if kind == "winner":
        groups = {None: pairs}
    else:
        groups = {}
        for one, other in pairs:
            groups.setdefault(one.line, []).append((one, other))
    if not groups or not pairs:
        return []

    def rank(item):
        line, group = item
        return (-len(group), abs(_median([a.price for a, _ in group]) - _median([b.price for _, b in group])),
                line if line is not None else 0)

    line, group = min(groups.items(), key=rank)
    other_line = -line if kind == "handicap" else line
    return [(Price("game", kind, first, line, _median([a.price for a, _ in group])), len(group)),
            (Price("game", kind, second, other_line, _median([b.price for _, b in group])), len(group))]


def market_lines_for(competition, source_game_id, conn=None):
    """The game's market lines, or None when none were fetched (or this database has no such table)."""
    own = conn is None
    conn = conn or get_connection(competition)
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'market_lines'").fetchone():
            return None
        found = conn.execute(
            """SELECT bookmaker, bookmaker_name, kind, side, line, price, updated_at, fetched_at FROM market_lines
               WHERE competition = ? AND source_game_id = ? ORDER BY bookmaker_name, kind, side""",
            (competition, source_game_id)).fetchall()
    finally:
        if own:
            conn.close()
    if not found:
        return None
    rows = [Row(*r[:7]) for r in found]
    bookmakers = {}
    for r in rows:
        bookmakers.setdefault(r.bookmaker_name, []).append(Price("game", r.kind, r.side, r.line, r.price))
    for prices in bookmakers.values():
        prices.sort(key=lambda p: (KIND_ORDER.get(p.kind, 9), p.side))
    updated = [r.updated_at for r in rows if r.updated_at]
    return MarketLines(max(r[7] for r in found), max(updated) if updated else None, len(bookmakers), consensus(rows),
                       sorted(bookmakers.items()))
