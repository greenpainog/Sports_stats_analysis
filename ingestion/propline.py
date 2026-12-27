"""Fetch bookmakers' lines on Euroleague and NBA players from PropLine, and keep every reading.

PropLine (prop-line.com) is an odds service with a free plan: 1,000 requests a day, current prices
only (past prices are on its paid plans). So a line that isn't saved before tip-off is lost, and
this module keeps every reading. Its terms (2026-12-23) allow keeping records and showing single
prices in an app, not reselling or republishing the data in bulk.

One call per league: every coming game's over/under player lines at Stoiximan and Superbet Romania
(DraftKings has only "15+ points" lines for the Euroleague). The answer is saved as it came under
data/raw/propline/, then read from the saved copy: each game is matched to ours by the two team
names and the start time (analysis.odds.match_game), each player by his name among the two teams'
players. A name that fits nobody is kept without a player and logged. A game under way is skipped.

The lines are for the user alone: they go to the player_lines table of data/odds/odds.db, the file
the deploy never uploads (analysis/odds.py). The Player picks page on this PC shows them, never the
public site. Opening it asks for new ones (refresh), at most once in REFRESH_MINUTES per league, since one
answer has every game: that's how the NBA's are fetched.

The key is PROPLINE_API_KEY in .env (any capitalisation of the name). It is never logged. The
17:00 and 21:00 runs of ingestion.odds_api fetch the Euroleague's too, so its games are all on record.

    python -m ingestion.propline            # fetch and store (--league nba for the NBA)
    python -m ingestion.propline --file data/raw/propline/<saved>.json   # store a saved answer again
"""
import argparse
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from analysis import odds
from analysis.odds import MATCH_WINDOW, OddsError, match_game
from analysis.stat_query import LEAGUE_PAGES
from database.aliases import NAME_SUFFIXES, normalize_name
from database.db import NBA, PROJECT_ROOT, get_connection
from ingestion.odds_api import MATCH_WINDOWS, answer_time, api_key

log = logging.getLogger(__name__)

API_URL = "https://api.prop-line.com/v1/sports/{sport}/odds"
SPORTS = {"euroleague": "basketball_euroleague", NBA: "basketball_nba"}
BOOKMAKERS = ("stoiximan", "superbet_ro")
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "propline"
KEY_NAME = "PROPLINE_API_KEY"
ATTEMPTS = 6  # connecting to the API fails now and then on this PC
RETRY_WAIT = 10  # seconds
REFRESH_MINUTES = 15  # a page opened again sooner shows the saved lines
FAILED_MINUTES = 2  # after a failed request, before a page asks again

_lock = threading.Lock()
_failed_at = {}  # league -> when its last request failed

# PropLine's market -> ours (as analysis.player_projections names a sum of stats).
MARKETS = {
    "player_points": "points",
    "player_rebounds": "rebounds",
    "player_assists": "assists",
    "player_threes": "threes",
    "player_points_rebounds": "points_rebounds",
    "player_points_assists": "points_assists",
    "player_rebounds_assists": "rebounds_assists",
    "player_points_rebounds_assists": "pra",
    "player_steals": "steals",
    "player_blocks": "blocks",
    "player_blocks_steals": "blocks_steals",
    "player_turnovers": "turnovers",
    "player_offensive_rebounds": "offensive_rebounds",
    "player_defensive_rebounds": "defensive_rebounds",
    "player_free_throws_made": "free_throws",
    "player_free_throws_attempted": "free_throws_attempted",
    "player_twos_made": "twos",
    "player_twos_attempted": "twos_attempted",
    "player_threes_attempted": "threes_attempted",
    "player_field_goals_attempted": "field_goals_attempted",
}

# Bookmakers' first names that our data writes another way (both normalized).
OTHER_NAMES = {"aleksandar vezenkov": "sasha vezenkov", "aleksander balcerowski": "olek balcerowski"}
ROSTER_DAYS = 330  # who played for a team this long before the game may be on its roster


@dataclass
class StoreResult:
    games: int = 0  # games the answer had
    started: int = 0  # already under way: skipped
    stored: list = field(default_factory=list)  # source_game_ids
    skipped: list = field(default_factory=list)  # "Home - Away: why"
    lines: int = 0  # new rows
    unmatched: list = field(default_factory=list)  # "Player (Home - Away)"


def request(url, key, params=None, client=None, attempts=ATTEMPTS, wait=time.sleep, timeout=30):
    """One answered GET (the connection is tried `attempts` times); RuntimeError unless it's a 200."""
    import httpx

    get = client.get if client else httpx.get
    for attempt in range(1, attempts + 1):
        try:
            response = get(url, params=params, headers={"X-API-Key": key}, timeout=timeout)
            break
        except (httpx.ConnectError, httpx.ConnectTimeout):
            if attempt == attempts:
                raise
            wait(RETRY_WAIT)
    if response.status_code != 200:
        raise RuntimeError(f"PropLine answered {response.status_code}")
    return response


def fetch(key, competition="euroleague", now=None, raw_dir=None, **options):
    """Ask the API once and save its answer as it came. Returns (saved file, requests left today or None)."""
    raw_dir = raw_dir or RAW_DIR
    params = {"markets": ",".join(MARKETS), "bookmakers": ",".join(BOOKMAKERS)}
    response = request(API_URL.format(sport=SPORTS[competition]), key, params, **options)
    now = now or datetime.now(timezone.utc)
    path = Path(raw_dir) / f"{competition}_players_{now.strftime('%Y%m%dT%H%M%SZ')}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(response.text, encoding="utf-8")
    return path, response.headers.get("ratelimit-remaining")


def decimal_price(american):
    """-118 -> 1.85, 125 -> 2.25; None when it isn't a price."""
    if isinstance(american, bool) or not isinstance(american, (int, float)) or abs(american) < 100:
        return None
    return round(1 + (american / 100 if american > 0 else 100 / -american), 2)


def _name_words(name):
    words = [w for w in normalize_name(name).split() if w not in NAME_SUFFIXES]
    return OTHER_NAMES.get(" ".join(words), " ".join(words)).split()


def match_player(name, roster):
    """The one player of the roster [(id, name)] a bookmaker's name fits, or None.

    First the same words in any order, then one name inside the other (or two words shared), then the
    same surname and first initial ('Scott' and 'Scottie Wilbekin'). Two who fit equally: nobody.
    """
    theirs = _name_words(name)
    if len(theirs) < 2:
        return None
    ours = [(player_id, _name_words(full)) for player_id, full in roster]
    rules = (
        lambda words: set(words) == set(theirs),
        lambda words: len(set(words) & set(theirs)) >= 2,
        lambda words: words[-1] == theirs[-1] and words[0][0] == theirs[0][0],
    )
    for rule in rules:
        found = {player_id for player_id, words in ours if words and rule(words)}
        if found:
            return found.pop() if len(found) == 1 else None
    return None


def _roster(conn, team_ids, start_time):
    """[(player id, name)] of the players registered with either team or who played for it lately."""
    since = (datetime.fromisoformat(start_time.replace("Z", "+00:00")) - timedelta(days=ROSTER_DAYS)).isoformat()
    marks = ",".join("?" * len(team_ids))
    return conn.execute(
        f"""SELECT id, name FROM players WHERE club_team_id IN ({marks})
            UNION
            SELECT p.id, p.name FROM games g JOIN game_appearances a ON a.game_id = g.id
                                             JOIN players p ON p.id = a.player_id
            WHERE (g.home_team_id IN ({marks}) OR g.away_team_id IN ({marks})) AND g.start_time >= ?
              AND a.team_id IN ({marks})""", (*team_ids, *team_ids, *team_ids, since[:19], *team_ids)).fetchall()


def _lines(event):
    """(bookmaker, name, market, player, line, over price, under price, updated_at) of each full-game over/under."""
    rows = []
    for book in event.get("bookmakers", []):
        for market in book.get("markets", []):
            kind = MARKETS.get(market.get("key"))
            if kind is None or market.get("line_type") != "main" or market.get("period"):
                continue
            sides = {}
            for outcome in market.get("outcomes", []):
                price, point = decimal_price(outcome.get("price")), outcome.get("point")
                if price and point is not None and outcome.get("description") and outcome.get("name") in ("Over", "Under"):
                    sides.setdefault((outcome["description"], float(point)), {})[outcome["name"]] = price
            for (player, line), prices in sides.items():
                rows.append((book["key"], book.get("title") or book["key"], kind, player, line, prices.get("Over"),
                             prices.get("Under"), market.get("last_update")))
    return rows


def store(events, fetched_at, competition="euroleague", conn=None, odds_db=None):
    """Match each game and player and add the lines as one reading. Returns a StoreResult."""
    own = conn is None
    conn = conn or get_connection(competition)
    db = odds.connect(odds_db)
    result = StoreResult(games=len(events))
    try:
        with db:
            for event in events:
                label = f"{event.get('home_team')} - {event.get('away_team')}"
                start = event.get("commence_time") or ""
                if start <= fetched_at:  # both ISO UTC 'Z'
                    result.started += 1
                    continue
                lines = _lines(event)
                if not lines:
                    result.skipped.append(f"{label}: no player lines yet")
                    continue
                try:
                    code, game_id, home, away, _swapped = match_game(event["home_team"], event["away_team"], start, conn=conn,
                                                                     window=MATCH_WINDOWS.get(competition, MATCH_WINDOW))
                except OddsError as error:
                    result.skipped.append(f"{label}: {error}")
                    continue
                if code != LEAGUE_PAGES[competition]:
                    result.skipped.append(f"{label}: matched a {code} game, not {LEAGUE_PAGES[competition]}")
                    continue
                roster = _roster(conn, (home, away), start)
                players = {name: match_player(name, roster) for name in {line[3] for line in lines}}
                result.unmatched += [f"{name} ({label})" for name in sorted(players) if players[name] is None]
                before = db.total_changes
                db.executemany(
                    """INSERT OR IGNORE INTO player_lines (competition, source_game_id, bookmaker, bookmaker_name,
                                                           market, player_name, player_id, line, over_price,
                                                           under_price, updated_at, fetched_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    [(competition, game_id, *line[:4], players[line[3]], *line[4:], fetched_at) for line in lines])
                result.stored.append(game_id)
                result.lines += db.total_changes - before
    finally:
        db.close()
        if own:
            conn.close()
    return result


def store_file(path, competition="euroleague", conn=None, odds_db=None):
    """Store a saved answer."""
    return store(json.loads(Path(path).read_text(encoding="utf-8")), answer_time(path), competition, conn, odds_db)


def last_answer(competition, raw_dir=None):
    """When the league's lines were last asked for (ISO UTC), from the saved answers; None before any."""
    saved = Path(raw_dir or RAW_DIR).glob(f"{competition}_players_*.json")
    return max((answer_time(path) for path in saved), default=None)


def refresh(competition, now=None):
    """Fetch a league's lines if the last ones are older than REFRESH_MINUTES. Returns 'fetched', 'fresh',
    'no key' or 'failed'; never raises: a page is waiting."""
    now = now or datetime.now(timezone.utc)
    with _lock:
        last = last_answer(competition)
        if last and last >= (now - timedelta(minutes=REFRESH_MINUTES)).strftime("%Y-%m-%dT%H:%M:%SZ"):
            return "fresh"
        failed = _failed_at.get(competition)
        if failed and now - failed < timedelta(minutes=FAILED_MINUTES):
            return "failed"
        key = api_key(name=KEY_NAME)
        if not key:
            return "no key"
        try:
            path, left = fetch(key, competition, now, attempts=3, wait=lambda _: time.sleep(1))
            result = store_file(path, competition)
            log.info("Player lines, %s: %d games, %d lines (%s requests left today)", competition, len(result.stored),
                     result.lines, left)
            _failed_at.pop(competition, None)
            return "fetched"
        except Exception as error:
            _failed_at[competition] = now
            log.warning("Player lines, %s: not fetched: %s", competition, error)
            return "failed"


def run(file=None, competition="euroleague"):
    """Fetch (or take a saved answer), store and log. Returns the exit code."""
    if file:
        path = Path(file)
    else:
        key = api_key(name=KEY_NAME)
        if not key:
            log.info("No %s in .env: no player lines fetched.", KEY_NAME)
            return 1
        path, left = fetch(key, competition)
        log.info("PropLine: saved %s (%s requests left today)", path.name, left)
    result = store_file(path, competition)
    log.info("Player lines: %d of %d games stored, %d lines (%d under way, skipped)", len(result.stored),
             result.games, result.lines, result.started)
    for line in result.skipped:
        log.info("  Skipped %s", line)
    for line in result.unmatched:
        log.info("  Not one of our players: %s", line)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fetch bookmakers' lines on players from PropLine.")
    parser.add_argument("--league", choices=sorted(SPORTS), default="euroleague")
    parser.add_argument("--file", help="store this saved answer instead of fetching")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return run(args.file, args.league)


if __name__ == "__main__":
    raise SystemExit(main())
