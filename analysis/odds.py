"""Bookmakers' odds, sent from the user's own browser with the "Odds to GreenStats" bookmark.

Stoiximan and bet365 block scripts, so the app never fetches a bookmaker: the user opens a game's
page in their own browser and clicks the bookmark, which hands the page's text to POST /odds/page.
Every page is saved as it came under data/raw/odds/ (parsed from the saved copy), then matched to
one of our games by the two team names (Greek names are transliterated) and the date.

Odds are for the user alone: they are kept in data/odds/odds.db, a file of their own that the
deploy never uploads, and the API refuses to take odds where it runs on Azure.
"""

import difflib
import json
import re
import sqlite3
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from analysis.projections import CONFIDENCE, PERIOD_NAMES
from analysis.stat_query import COMPETITIONS
from database.aliases import normalize_name
from database.db import get_connection

ROOT = Path(__file__).resolve().parent.parent
ODDS_DB = ROOT / "data" / "odds" / "odds.db"
RAW_DIR = ROOT / "data" / "raw" / "odds"

# Bookmaker -> the hosts its pages come from.
BOOKMAKERS = {
    "stoiximan": ("stoiximan.gr",),
    "superbet": ("superbet.gr",),
    "bet365": ("bet365.gr", "bet365.com"),
}
BOOKMAKER_NAMES = {"stoiximan": "Stoiximan", "superbet": "Superbet", "bet365": "bet365"}
KINDS = ("winner", "handicap", "total", "team_total")
# Prices below this are "the obvious bets" the user skips (Panathinaikos at home to Villeurbanne at 1.09).
MIN_PRICE = 1.15
MATCH_CUTOFF = 0.6  # how alike a bookmaker's team name and ours must be (0-1)
MATCH_WINDOW = timedelta(hours=36)  # around the page's start time

ODDS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS offers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        bookmaker TEXT NOT NULL,
        competition TEXT NOT NULL,
        source_game_id TEXT NOT NULL,
        home_name TEXT NOT NULL,  -- as the bookmaker writes them
        away_name TEXT NOT NULL,
        source_url TEXT NOT NULL,
        raw_file TEXT NOT NULL,  -- the saved page under data/raw/odds/
        fetched_at TEXT NOT NULL,  -- ISO UTC
        UNIQUE (bookmaker, competition, source_game_id)
    );
    CREATE TABLE IF NOT EXISTS prices (
        offer_id INTEGER NOT NULL REFERENCES offers(id) ON DELETE CASCADE,
        period TEXT NOT NULL,  -- 'game', 'first_half', 'q1', ...
        kind TEXT NOT NULL,  -- 'winner', 'handicap', 'total', 'team_total'
        side TEXT NOT NULL,  -- as Projection.probability takes it: 'home', 'over', 'away_under', ...
        line REAL,  -- handicap: added to that side's score; None for 'winner'
        price REAL NOT NULL  -- decimal odds
    );
    -- The picks made at those lines before tip-off (analysis/round_player_picks.py), to see how they do.
    CREATE TABLE IF NOT EXISTS player_picks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        competition TEXT NOT NULL,
        source_game_id TEXT NOT NULL,
        player_id INTEGER NOT NULL,
        player_name TEXT NOT NULL,
        market TEXT NOT NULL,
        side TEXT NOT NULL,  -- 'over' or 'under'
        line REAL NOT NULL,
        bookmaker TEXT NOT NULL,
        price REAL NOT NULL,
        probability REAL NOT NULL,  -- the model's chance
        book_probability REAL NOT NULL,
        mean REAL NOT NULL,
        picked_at TEXT NOT NULL,  -- ISO UTC
        UNIQUE (competition, source_game_id, player_id, market)
    );
    -- Lines on players (ingestion/propline.py). Every reading is kept: past ones can't be fetched again.
    CREATE TABLE IF NOT EXISTS player_lines (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        competition TEXT NOT NULL,
        source_game_id TEXT NOT NULL,
        bookmaker TEXT NOT NULL,
        bookmaker_name TEXT NOT NULL,
        market TEXT NOT NULL,  -- 'points', 'points_rebounds', ... (ingestion.propline.MARKETS)
        player_name TEXT NOT NULL,  -- as the bookmaker writes it
        player_id INTEGER,  -- ours (players.id in the main database); None when the name fits nobody
        line REAL NOT NULL,
        over_price REAL,  -- decimal odds; None when that side isn't offered
        under_price REAL,
        updated_at TEXT,
        fetched_at TEXT NOT NULL,  -- ISO UTC
        UNIQUE (competition, source_game_id, bookmaker, market, player_name, line, fetched_at)
    );
"""


class OddsError(ValueError):
    """The page or the odds can't be used (the message says why, for the user)."""


@dataclass
class Price:
    period: str
    kind: str
    side: str
    line: float | None
    price: float


@dataclass
class ParsedPage:
    """What a bookmaker reader found on a page."""

    home_name: str
    away_name: str
    start_time: str | None  # ISO UTC, if the page shows it
    prices: list


@dataclass
class Offer:
    bookmaker: str
    competition: str
    source_game_id: str
    home_name: str
    away_name: str
    source_url: str
    raw_file: str
    fetched_at: str
    prices: list = field(default_factory=list)


@dataclass
class PricedLine:
    """One price next to the model's chance of it winning."""

    period: str
    kind: str
    side: str
    line: float | None
    price: float
    text: str  # 'Kolossos Rhodes +7.5'
    probability: float | None  # the model's chance (None: spread not known yet)
    implied: float  # 1 / price: the bookmaker's chance, margin included
    likely: bool  # probability >= CONFIDENCE and the price isn't an obvious one


@dataclass
class PageResult:
    status: str  # 'stored' or 'saved' (kept as raw only: no reader yet, or no odds read)
    message: str
    bookmaker: str
    raw_file: str
    offer: Offer | None = None


# --- Where odds may be kept -----------------------------------------------------

def bookmaker_for(url):
    """'https://www.stoiximan.gr/...' -> 'stoiximan'; OddsError for any other site."""
    host = (urlparse(url or "").hostname or "").lower()
    for bookmaker, hosts in BOOKMAKERS.items():
        if any(host == h or host.endswith("." + h) for h in hosts):
            return bookmaker
    raise OddsError("Open a game's page on Stoiximan, Superbet or bet365 first, then click the bookmark.")


def connect(path=None):
    path = Path(path or ODDS_DB)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(ODDS_SCHEMA)
    return conn


def save_raw(bookmaker, url, text, now=None, raw_dir=None):
    """Keep the page as it came (the first line is its address). Returns the file's path."""
    now = now or datetime.now(timezone.utc)
    folder = Path(raw_dir or RAW_DIR) / bookmaker
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{now.strftime('%Y%m%dT%H%M%S%f')}.txt"
    path.write_text(f"{url}\n{text}", encoding="utf-8")
    return path


# --- Matching a bookmaker's teams to ours ---------------------------------------

# μπ/ντ/γκ sound b/d/g at the start of a word ('Μπάρτσα' -> 'bartsa') and mp/nt/ng inside it ('Ολυμπιακός').
_GREEK_STARTS = [(re.compile(r"\bμπ"), "b"), (re.compile(r"\bντ"), "d"), (re.compile(r"\bγκ"), "g")]
_GREEK_PAIRS = [("ου", "ou"), ("μπ", "mp"), ("ντ", "nt"), ("γκ", "ng"), ("γγ", "ng"), ("αι", "ai"), ("ει", "ei"),
                ("οι", "oi"), ("αυ", "av"), ("ευ", "ev"), ("θ", "th"), ("χ", "ch"), ("ψ", "ps")]
_GREEK_LETTERS = str.maketrans("αβγδεζηικλμνξοπρσςτυφω", "avgdeziiklmnxoprsstyfo")


def transliterate(text):
    """'Κολοσσός Ρόδου' -> 'kolossos rodou' (other scripts pass through)."""
    text = "".join(ch for ch in unicodedata.normalize("NFD", (text or "").lower())
                   if not unicodedata.combining(ch))
    for start, latin in _GREEK_STARTS:
        text = start.sub(latin, text)
    for greek, latin in _GREEK_PAIRS:
        text = text.replace(greek, latin)
    return text.translate(_GREEK_LETTERS)


def _words(text):
    return [w for w in normalize_name(transliterate(text)).split() if len(w) >= 3] or \
        normalize_name(transliterate(text)).split()


def name_score(theirs, names):
    """How alike a bookmaker's team name is to one of ours (any of its names), 0-1."""
    words = _words(theirs)
    best = 0.0
    for name in names:
        ours = _words(name)
        if not words or not ours:
            continue
        per_word = [max(difflib.SequenceMatcher(None, w, o).ratio() for o in ours) for w in words]
        best = max(best, (max(per_word) + sum(per_word) / len(per_word)) / 2)
    return best


def _iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%S")


def _candidates(conn, start_time, now, window):
    """(competition, source_game_id, home_id, away_id, start_time) of games and fixtures near the date."""
    if start_time:
        middle = datetime.fromisoformat(start_time.replace("Z", "+00:00"))
        low, high = middle - window, middle + window
    else:  # the page shows no date: a game from earlier today up to a week ahead
        low, high = now - timedelta(hours=12), now + timedelta(days=8)
    rows = []
    for table in ("fixtures", "games"):
        rows += conn.execute(
            f"""SELECT c.source_competition_id, t.source_game_id, t.home_team_id, t.away_team_id, t.start_time
                FROM {table} t JOIN seasons s ON s.id = t.season_id JOIN competitions c ON c.id = s.competition_id
                WHERE substr(t.start_time, 1, 19) BETWEEN ? AND ?""", (_iso(low), _iso(high))).fetchall()
    return rows


def match_game(home_name, away_name, start_time=None, now=None, conn=None, window=MATCH_WINDOW):
    """The game a bookmaker's page is about: (competition code, source_game_id, home_id, away_id, swapped).

    swapped: the bookmaker lists the teams the other way round (then its 'home' prices are our away team's).
    window: how far from start_time our game may start (in the NBA two teams can meet again the next day).
    OddsError when no game near the date has both teams, or two games fit equally well.
    """
    own = conn is None
    conn = conn or get_connection()
    try:
        candidates = _candidates(conn, start_time, now or datetime.now(timezone.utc), window)
        team_ids = {t for c in candidates for t in c[2:4]}
        names = {}
        if team_ids:
            marks = ",".join("?" * len(team_ids))
            for team_id, name in conn.execute(f"SELECT id, name FROM teams WHERE id IN ({marks})", sorted(team_ids)):
                names.setdefault(team_id, []).append(name)
            for team_id, alias in conn.execute(
                    f"SELECT team_id, alias FROM team_aliases WHERE team_id IN ({marks})", sorted(team_ids)):
                names.setdefault(team_id, []).append(alias)
    finally:
        if own:
            conn.close()
    scored = []
    seen = set()
    for code, game_id, home_id, away_id, _start in candidates:
        if (code, game_id) in seen:  # a played game is in both tables
            continue
        seen.add((code, game_id))
        straight = min(name_score(home_name, names.get(home_id, [])), name_score(away_name, names.get(away_id, [])))
        swapped = min(name_score(home_name, names.get(away_id, [])), name_score(away_name, names.get(home_id, [])))
        scored.append((max(straight, swapped), swapped > straight, code, game_id, home_id, away_id))
    scored = sorted((s for s in scored if s[0] >= MATCH_CUTOFF), key=lambda s: -s[0])
    if not scored:
        raise OddsError(f"No game of ours near that date between teams like {home_name} and {away_name}.")
    if len(scored) > 1 and scored[1][0] >= scored[0][0] - 0.02:
        raise OddsError(f"{home_name} - {away_name} fits more than one of our games; not stored.")
    score, swapped, code, game_id, home_id, away_id = scored[0]
    return code, game_id, home_id, away_id, swapped


# --- Storing and reading odds ---------------------------------------------------

_SWAP_SIDE = {"home": "away", "away": "home", "home_over": "away_over", "home_under": "away_under",
              "away_over": "home_over", "away_under": "home_under"}


def _check_price(p):
    if p.kind not in KINDS:
        raise OddsError(f"Unknown market {p.kind}.")
    if p.period not in PERIOD_NAMES:
        raise OddsError(f"Unknown period {p.period}.")
    if not 1.0 < p.price < 1000:
        raise OddsError(f"Odds {p.price} look wrong.")


def store_offer(bookmaker, source_url, raw_file, page, now=None, conn=None, odds_db=None):
    """Match a read page to our game and keep its prices (replacing that bookmaker's older ones). Returns the Offer."""
    if not page.prices:
        raise OddsError("No odds were read from the page.")
    for p in page.prices:
        _check_price(p)
    now = now or datetime.now(timezone.utc)
    code, game_id, _home_id, _away_id, swapped = match_game(page.home_name, page.away_name, page.start_time,
                                                            now, conn)
    competition = {c: name for name, c in COMPETITIONS.items()}.get(code, code)
    home_name, away_name = (page.away_name, page.home_name) if swapped else (page.home_name, page.away_name)
    prices = [Price(p.period, p.kind, _SWAP_SIDE.get(p.side, p.side) if swapped else p.side, p.line, p.price)
              for p in page.prices]
    offer = Offer(bookmaker, competition, game_id, home_name, away_name, source_url, str(raw_file),
                  now.strftime("%Y-%m-%dT%H:%M:%SZ"), prices)
    db = connect(odds_db)
    try:
        with db:
            db.execute("DELETE FROM offers WHERE bookmaker = ? AND competition = ? AND source_game_id = ?",
                       (bookmaker, competition, game_id))
            offer_id = db.execute(
                """INSERT INTO offers (bookmaker, competition, source_game_id, home_name, away_name, source_url,
                                       raw_file, fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (bookmaker, competition, game_id, home_name, away_name, source_url, offer.raw_file,
                 offer.fetched_at)).lastrowid
            db.executemany("INSERT INTO prices (offer_id, period, kind, side, line, price) VALUES (?, ?, ?, ?, ?, ?)",
                           [(offer_id, p.period, p.kind, p.side, p.line, p.price) for p in prices])
    finally:
        db.close()
    return offer


def offers_for(competition, source_game_id, odds_db=None):
    """Every bookmaker's stored odds for a game ([] when none, or when this PC keeps no odds)."""
    path = Path(odds_db or ODDS_DB)
    if not path.exists():
        return []
    db = connect(path)
    try:
        offers = []
        for row in db.execute(
                """SELECT id, bookmaker, competition, source_game_id, home_name, away_name, source_url, raw_file,
                          fetched_at FROM offers WHERE competition = ? AND source_game_id = ? ORDER BY bookmaker""",
                (competition, source_game_id)).fetchall():
            prices = [Price(*r) for r in db.execute(
                "SELECT period, kind, side, line, price FROM prices WHERE offer_id = ? ORDER BY rowid", (row[0],))]
            offers.append(Offer(*row[1:], prices=prices))
        return offers
    finally:
        db.close()


# --- Reading pages ----------------------------------------------------------------

# Stoiximan's market type codes -> (period, kind, team for a team total). Read from a saved
# Olympiacos - PAOK page (2026-12-12). Codes not listed (3-way result, half/full time, margin bands,
# overtime, player props, ...) are skipped.
STOIXIMAN_MARKETS = {
    "H2HT": ("game", "winner", None),  # Νικητής (overtime included)
    "FHOT": ("game", "handicap", None),  # Χάντικαπ
    "FTPO": ("game", "total", None),  # Πόντοι
    "OUHO": ("game", "team_total", "home"),  # Πόντοι <home team>
    "OUAO": ("game", "team_total", "away"),
    "1DNB": ("first_half", "winner", None),  # 1ο Ημίχρονο - Νικητής
    "FAHT": ("first_half", "handicap", None),
    "OUH1": ("first_half", "total", None),
    "FH1H": ("first_half", "team_total", "home"),
    "FH1A": ("first_half", "team_total", "away"),
    "T1DN": ("q1", "winner", None),  # 1η Περίοδος - Νικητής
    "FT1H": ("q1", "handicap", None),
    "FP1O": ("q1", "total", None),
}
_OVER = ("over", "πάνω")
_UNDER = ("under", "κάτω")


def _stoiximan_event(text):
    """The page's event data: from the bookmark ('{"stoiximan_event": ...}') or a saved page's HTML."""
    text = (text or "").lstrip()
    try:
        if text.startswith("{"):
            data = json.loads(text)
            return data.get("stoiximan_event") if isinstance(data, dict) else None
        marker = text.find('window["initial_state"]')
        if marker < 0:
            return None
        start = text.index("=", marker) + 1
        state, _end = json.JSONDecoder().raw_decode(text[start:].lstrip())
        return state["data"]["event"]
    except (ValueError, KeyError, TypeError):
        return None


def _selections(market):
    yield from market.get("selections") or []
    for row in (market.get("tableLayout") or {}).get("rows") or []:
        for group in row.get("groupSelections") or []:
            yield from group.get("selections") or []


def _team_side(selection, teams):
    """'home'/'away' for a selection named after a team ('ΠΑΟΚ +5.5'), else None."""
    team_id = str(selection.get("teamId") or "")
    for side, (pid, name) in teams.items():
        if team_id and team_id == pid:
            return side
    name = (selection.get("name") or "").strip()
    # The longer name first, in case one team's name starts with the other's.
    for side, (_pid, team) in sorted(teams.items(), key=lambda t: -len(t[1][1])):
        if name == team or name.startswith(team + " "):
            return side
    return None


def read_stoiximan(text):
    """A Stoiximan game page -> ParsedPage, or None when it isn't one."""
    event = _stoiximan_event(text)
    if not event or len(event.get("participants") or []) != 2:
        return None
    home, away = event["participants"]
    teams = {"home": (str(home.get("id")), home["name"]), "away": (str(away.get("id")), away["name"])}
    start = event.get("startTime")
    start_time = (datetime.fromtimestamp(start / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                  if isinstance(start, (int, float)) else None)
    markets = list(event.get("markets") or []) + list((event.get("sixPackLayout") or {}).get("columns") or [])
    prices, seen = [], set()
    for market in markets:
        known = STOIXIMAN_MARKETS.get(market.get("type"))
        if known is None:
            continue
        period, kind, team = known
        for sel in _selections(market):
            price, line = sel.get("price"), sel.get("handicap")
            if not isinstance(price, (int, float)) or price <= 1:
                continue
            name = (sel.get("name") or "").strip().lower()
            if kind in ("winner", "handicap"):
                side = _team_side(sel, teams)
                if side is None:
                    continue
                line = None if kind == "winner" else float(line)
                if (period, kind, side, line) not in seen:  # the top box repeats the main lines
                    seen.add((period, kind, side, line))
                    prices.append(Price(period, kind, side, line, float(price)))
            else:
                direction = "over" if name.startswith(_OVER) else "under" if name.startswith(_UNDER) else None
                if direction is None or line is None:
                    continue
                side = direction if kind == "total" else f"{team}_{direction}"
                if (period, kind, side, float(line)) not in seen:
                    seen.add((period, kind, side, float(line)))
                    prices.append(Price(period, kind, side, float(line), float(price)))
    return ParsedPage(home["name"], away["name"], start_time, prices)


# bookmaker -> function(text) -> ParsedPage. A reader is written from a saved page of that bookmaker.
READERS = {"stoiximan": read_stoiximan}


def store_page(url, text, now=None, raw_dir=None, odds_db=None, conn=None):
    """A page the bookmark sent: save it raw, then read and store its odds if this bookmaker has a reader."""
    bookmaker = bookmaker_for(url)
    if not (text or "").strip():
        raise OddsError("The page was empty.")
    raw = save_raw(bookmaker, url, text, now, raw_dir)
    reader = READERS.get(bookmaker)
    name = BOOKMAKER_NAMES[bookmaker]
    if reader is None:
        return PageResult("saved", f"Saved the {name} page. GreenStats can't read {name}'s odds yet: "
                                   "this saved copy is what the reader will be built from.", bookmaker, str(raw))
    page = reader(text)
    if page is None or not page.prices:
        return PageResult("saved", f"Saved the {name} page, but no odds were read from it. Open one game's "
                                   "page (not a list of games) and try again.", bookmaker, str(raw))
    offer = store_offer(bookmaker, url, raw, page, now, conn, odds_db)
    return PageResult("stored", f"{len(offer.prices)} {name} odds stored for {offer.home_name} - "
                                f"{offer.away_name}.", bookmaker, str(raw), offer)


# --- Prices next to the projection ------------------------------------------------

def line_text(price, names):
    """'Kolossos Rhodes +7.5', 'Over 158.5', 'Aris Thessaloniki over 80.5', 'Kolossos Rhodes to win'."""
    period = PERIOD_NAMES.get(price.period) or ""
    prefix = f"{period}: " if period else ""
    if price.kind == "winner":
        return f"{prefix}{names[price.side]} to win"
    if price.kind == "handicap":
        return f"{prefix}{names[price.side]} {price.line:+g}"
    if price.kind == "total":
        return f"{prefix}{price.side.capitalize()} {price.line:g}"
    team, direction = price.side.split("_")
    return f"{prefix}{names[team]} {direction} {price.line:g}"


def price_lines(projection, names, prices, confidence=CONFIDENCE):
    """Each price with the model's chance, most likely first. names: {'home': ..., 'away': ...}."""
    lines = []
    for p in prices:
        probability = projection.probability(p.period, p.kind, p.side, p.line)
        if probability is not None:
            probability = round(probability, 3)
        likely = probability is not None and probability >= confidence and p.price >= MIN_PRICE
        lines.append(PricedLine(p.period, p.kind, p.side, p.line, p.price, line_text(p, names), probability,
                                round(1 / p.price, 3), likely))
    return sorted(lines, key=lambda line: -(line.probability or 0))



# --- Saved pages (Ctrl+S) ----------------------------------------------------------

def page_url(html):
    """A saved page's own address (from its schema.org data or canonical link), or None."""
    for pattern in (r'"@type":"SportsEvent".*?"url":"(https://[^"]+)"', r'<link rel="canonical" href="(https://[^"]+)"'):
        found = re.search(pattern, html, re.S)
        if found:
            return found.group(1)
    return None


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description="Store the odds of bookmaker pages saved with Ctrl+S.")
    parser.add_argument("pages", nargs="+", help="saved .html files")
    args = parser.parse_args(argv)
    for path in args.pages:
        html = Path(path).read_text(encoding="utf-8", errors="replace")
        url = page_url(html)
        if url is None:
            print(f"{path}: no page address found in it; not a saved bookmaker page?")
            continue
        try:
            result = store_page(url, html)
        except OddsError as exc:
            print(f"{path}: {exc}")
            continue
        where = f" -> {result.offer.competition} {result.offer.source_game_id}" if result.offer else ""
        print(f"{path}: {result.message}{where}")


if __name__ == "__main__":
    main()
