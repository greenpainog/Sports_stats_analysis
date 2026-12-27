"""The bookmakers' lines over time, the stats' chance next to each, and how often the favoured side won.

    python -m analysis.market_history      # this season's record, game by game

market_lines (analysis/market_lines.py) holds each game's newest lines only. market_history keeps the
market line of every reading, both sides, with the model's chance at that moment, so a later change to
the model or a new injury report doesn't rewrite what the page said. ingestion/odds_api.py adds to it.

The record: for each finished game, its last reading before tip-off. In each market (winner, handicap,
total) the favoured side is the one the model gave more, as on the Market lines card; "green" ones are
those the model also gave more than the bookmakers did (their margin taken out). A line that lands
exactly on the number is a push: it counts neither as won nor as lost.
"""
from dataclasses import dataclass, field

from analysis.game_preview import _find_game
from analysis.market_lines import KIND_ORDER, Row, consensus
from analysis.stat_query import LEAGUE_PAGES, QueryError
from database.db import get_connection
from database.schema import MARKET_HISTORY_TABLE_SQL


def _projection(competition, source_game_id, fetched_at, replayed):
    """The model's projection as it stood at the reading, or None. A replayed one (an old saved answer)
    sees only games that started before the reading, and nobody missing: the injury report of that
    moment isn't known."""
    from analysis.game_projection import game_projection
    from analysis.projections import cached_models_before

    try:
        if not replayed:  # exactly what the page shows, the injury report counted
            found = game_projection(competition, source_game_id)
            return found and found.projection
        conn = get_connection(competition)
        try:
            game = _find_game(conn, LEAGUE_PAGES[competition], source_game_id)
        finally:
            conn.close()
        return game and cached_models_before(fetched_at, competition)[competition].project(
            competition, game["season"], game["home_id"], game["away_id"], start_time=game["start_time"])
    except QueryError:  # no earlier games to go on
        return None


def add_readings(readings, fetched_at, competition="euroleague", replayed=False):
    """Keep one answer's market lines. readings: {source_game_id: [row, as market_lines.Row's fields]}.
    A reading already kept stays as it is. Returns how many rows were added."""
    rows = []
    for game_id, lines in readings.items():
        projection = _projection(competition, game_id, fetched_at, replayed)
        for price, books in consensus([Row(*line) for line in lines]):
            chance = projection and projection.probability("game", price.kind, price.side, price.line)
            rows.append((competition, game_id, fetched_at, price.kind, price.side, price.line, price.price, books,
                         None if chance is None else round(chance, 3), int(replayed)))
    conn = get_connection(competition)
    try:
        with conn:
            conn.execute(MARKET_HISTORY_TABLE_SQL)
            before = conn.total_changes
            conn.executemany(
                """INSERT OR IGNORE INTO market_history (competition, source_game_id, fetched_at, kind, side, line,
                                                         price, books, probability, replayed)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", rows)
            return conn.total_changes - before
    finally:
        conn.close()


@dataclass
class Tally:
    won: int = 0
    lost: int = 0
    pushed: int = 0
    returned: float = 0.0  # won or lost in all, with 1 staked on each line at its median price

    def add(self, result, price):
        if result > 0:
            self.won += 1
            self.returned += price - 1
        elif result < 0:
            self.lost += 1
            self.returned -= 1
        else:
            self.pushed += 1


@dataclass
class Favoured:
    """One market of one finished game: the side the stats favoured and how it went."""

    source_game_id: str
    start_time: str
    fetched_at: str
    kind: str
    side: str
    line: float | None
    price: float
    probability: float
    fair: float  # the bookmakers' chance, their margin taken out
    result: float  # points the line was won (+) or lost (-) by; 0: a push
    replayed: bool

    @property
    def green(self):
        return self.probability > self.fair


@dataclass
class MarketRecord:
    season: str
    games: int = 0
    replayed: int = 0  # games whose chances were worked out afterwards
    markets: dict = field(default_factory=dict)  # kind -> {"favoured": Tally, "green": Tally}
    lines: list = field(default_factory=list)  # Favoured, by date


def _result(kind, side, line, home, away):
    if kind == "total":
        return home + away - line if side == "over" else line - home - away
    margin = home - away if side == "home" else away - home
    return margin + (line or 0.0)


def market_record(competition, conn=None):
    """The newest season's MarketRecord, or None when no finished game has a reading with the model's chance."""
    own = conn is None
    conn = conn or get_connection(competition)
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'market_history'").fetchone():
            return None
        found = conn.execute(
            """SELECT h.source_game_id, h.fetched_at, h.kind, h.side, h.line, h.price, h.probability, h.replayed,
                      g.start_time, g.home_score, g.away_score, s.name
               FROM market_history h
               JOIN games g ON g.source_game_id = h.source_game_id
               JOIN seasons s ON s.id = g.season_id
               JOIN competitions c ON c.id = s.competition_id AND c.source_competition_id = ?
               WHERE h.competition = ? AND h.probability IS NOT NULL
                 AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL
                 AND h.fetched_at = (SELECT MAX(l.fetched_at) FROM market_history l
                                     WHERE l.competition = h.competition AND l.source_game_id = h.source_game_id
                                       AND l.fetched_at < g.start_time)
               ORDER BY g.start_time, h.source_game_id, h.id""", (LEAGUE_PAGES[competition], competition)).fetchall()
    finally:
        if own:
            conn.close()
    if not found:
        return None
    season = max(r[11] for r in found)
    pairs = {}
    for r in found:
        if r[11] == season:
            pairs.setdefault((r[0], r[2]), []).append(r)
    record = MarketRecord(season)
    for (game_id, kind), sides in pairs.items():
        if len(sides) != 2 or sides[0][6] == sides[1][6]:  # the stats favour neither
            continue
        pick, other = sorted(sides, key=lambda r: -r[6])
        fair = (1 / pick[5]) / (1 / pick[5] + 1 / other[5])
        record.lines.append(Favoured(game_id, pick[8], pick[1], kind, pick[3], pick[4], pick[5], pick[6], fair,
                                     _result(kind, pick[3], pick[4], pick[9], pick[10]), bool(pick[7])))
    if not record.lines:
        return None
    for kind in KIND_ORDER:
        lines = [f for f in record.lines if f.kind == kind]
        if lines:
            record.markets[kind] = {"favoured": Tally(), "green": Tally()}
        for f in lines:
            record.markets[kind]["favoured"].add(f.result, f.price)
            if f.green:
                record.markets[kind]["green"].add(f.result, f.price)
    record.games = len({f.source_game_id for f in record.lines})
    record.replayed = len({f.source_game_id for f in record.lines if f.replayed})
    return record


def main():
    record = market_record("euroleague")
    if record is None:
        print("No finished game with kept odds yet.")
        return
    for f in record.lines:
        result = "push" if f.result == 0 else "won" if f.result > 0 else "lost"
        print(f"{f.source_game_id} {f.start_time[:10]} {f.kind:<8} {f.side:<5} {'' if f.line is None else f.line:>6} "
              f"at {f.price:.2f}  stats {f.probability:.0%} book {f.fair:.0%}{' green' if f.green else '':<6} {result}"
              f"  (read {f.fetched_at})")
    print(f"\n{record.season}: {record.games} games, {record.replayed} worked out afterwards")
    for kind, tallies in record.markets.items():
        print(f"{kind:<9}" + " | ".join(f"{name}: {t.won} of {t.won + t.lost} won, {t.pushed} pushed, "
                                        f"{t.returned:+.2f} for 1 on each" for name, t in tallies.items()))


if __name__ == "__main__":
    main()
