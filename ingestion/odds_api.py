"""Fetch the Euroleague's game lines from The Odds API into the market_lines table.

The Odds API is a licensed odds feed. Its terms (2026-08-31) allow displaying its data in a website,
commercial use included, and storing it; they forbid reselling or redistributing it as a data
product of its own. Attribution is optional; the page credits it anyway.

One call per run: /v4/sports/basketball_euroleague/odds with the European bookmakers (regions=eu)
and three markets (winner, handicap, total), which costs 3 of the free plan's 500 credits a month.
The answer is saved as it came under data/raw/oddsapi/, then read from the saved copy: each game is
matched to ours by the two team names and the start time (analysis.odds.match_game), and its rows
replace that game's earlier ones. A game already under way is skipped (the answer then holds
in-game lines), so the last lines before tip-off stay. The API has no Euroleague player props, no EuroCup and no Greek
league (checked 2026-12-18).

The key is ODDS_API_KEY in .env (any capitalisation of the name). It is never logged.

    python -m ingestion.odds_api            # fetch and store
    python -m ingestion.odds_api --upload   # and send the database to Azure
    python -m ingestion.odds_api --file data/raw/oddsapi/<saved>.json   # store a saved answer again
"""
import argparse
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from analysis.odds import OddsError, match_game
from analysis.stat_query import COMPETITIONS
from database.db import PROJECT_ROOT, get_connection
from database.schema import MARKET_LINES_TABLE_SQL

log = logging.getLogger(__name__)

API_URL = "https://api.the-odds-api.com/v4/sports/{sport}/odds"
SPORTS = {"euroleague": "basketball_euroleague"}
REGIONS = "eu"
MARKETS = {"h2h": "winner", "spreads": "handicap", "totals": "total"}
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "oddsapi"
KEY_NAME = "ODDS_API_KEY"


@dataclass
class StoreResult:
    games: int = 0  # games the answer had
    started: int = 0  # already under way: their in-game lines are skipped, the last pre-game ones kept
    stored: list = field(default_factory=list)  # source_game_ids
    skipped: list = field(default_factory=list)  # "Home - Away: why"
    rows: int = 0


def api_key(env_file=PROJECT_ROOT / ".env"):
    """The key from .env (the name in any capitals), or None."""
    from dotenv import dotenv_values

    for name, value in dotenv_values(env_file).items():
        if name.upper() == KEY_NAME and value and value.strip():
            return value.strip().strip("'\"")
    return None


def fetch(key, competition="euroleague", now=None, raw_dir=RAW_DIR, client=None):
    """Ask the API once and save its answer as it came. Returns (saved file, credits left or None)."""
    import httpx

    now = now or datetime.now(timezone.utc)
    params = {"apiKey": key, "regions": REGIONS, "markets": ",".join(MARKETS), "oddsFormat": "decimal",
              "dateFormat": "iso"}
    get = client.get if client else httpx.get
    response = get(API_URL.format(sport=SPORTS[competition]), params=params, timeout=30)
    if response.status_code != 200:  # the message, never the address (it holds the key)
        try:
            message = response.json().get("message")
        except ValueError:
            message = None
        raise RuntimeError(f"The Odds API answered {response.status_code}: {message or 'no message'}")
    path = Path(raw_dir) / f"{competition}_{now.strftime('%Y%m%dT%H%M%SZ')}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(response.text, encoding="utf-8")
    return path, response.headers.get("x-requests-remaining")


def _rows(event, swapped):
    """(bookmaker key, name, kind, side, line, price, last_update) for our home/away team."""
    teams = {event["home_team"]: "away" if swapped else "home", event["away_team"]: "home" if swapped else "away"}
    rows = []
    for book in event.get("bookmakers", []):
        for market in book.get("markets", []):
            kind = MARKETS.get(market.get("key"))
            if kind is None:
                continue
            for outcome in market.get("outcomes", []):
                name, price, point = outcome.get("name"), outcome.get("price"), outcome.get("point")
                if not isinstance(price, (int, float)) or price <= 1:
                    continue
                if kind == "total":
                    side = {"over": "over", "under": "under"}.get(str(name).lower())
                else:
                    side = teams.get(name)
                if side is None or (kind != "winner" and point is None):
                    continue
                rows.append((book["key"], book.get("title") or book["key"], kind, side,
                             None if kind == "winner" else float(point), float(price),
                             market.get("last_update") or book.get("last_update")))
    return rows


def store(events, fetched_at, competition="euroleague", conn=None):
    """Match each game and replace its rows. Returns a StoreResult."""
    own = conn is None
    conn = conn or get_connection()
    result = StoreResult(games=len(events))
    code = COMPETITIONS[competition]
    try:
        conn.execute(MARKET_LINES_TABLE_SQL)
        with conn:
            for event in events:
                label = f"{event.get('home_team')} - {event.get('away_team')}"
                if str(event.get("commence_time") or "") <= fetched_at:  # both ISO UTC 'Z'
                    result.started += 1
                    continue
                try:
                    found, game_id, _home, _away, swapped = match_game(
                        event["home_team"], event["away_team"], event.get("commence_time"), conn=conn)
                except OddsError as error:
                    result.skipped.append(f"{label}: {error}")
                    continue
                if found != code:
                    result.skipped.append(f"{label}: matched a {found} game, not {code}")
                    continue
                rows = _rows(event, swapped)
                if not rows:
                    result.skipped.append(f"{label}: no lines yet")
                    continue
                conn.execute("DELETE FROM market_lines WHERE competition = ? AND source_game_id = ?",
                             (competition, game_id))
                conn.executemany(
                    """INSERT INTO market_lines (competition, source_game_id, bookmaker, bookmaker_name, kind, side,
                                                 line, price, updated_at, fetched_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    [(competition, game_id, *row, fetched_at) for row in rows])
                result.stored.append(game_id)
                result.rows += len(rows)
    finally:
        if own:
            conn.close()
    return result


def store_file(path, competition="euroleague", conn=None):
    """Store a saved answer; its time comes from the file name (…_20261218T200000Z.json)."""
    path = Path(path)
    stamp = path.stem.rsplit("_", 1)[-1]
    fetched_at = datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").strftime("%Y-%m-%dT%H:%M:%SZ")
    return store(json.loads(path.read_text(encoding="utf-8")), fetched_at, competition, conn)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fetch the Euroleague's game lines from The Odds API.")
    parser.add_argument("--file", help="store this saved answer instead of fetching")
    parser.add_argument("--upload", action="store_true", help="then send the database to Azure")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its request lines show the address, key included
    if args.file:
        path = Path(args.file)
    else:
        key = api_key()
        if not key:
            log.error("No %s in .env: nothing fetched.", KEY_NAME)
            return 1
        path, left = fetch(key)
        log.info("The Odds API: saved %s (%s credits left this month)", path.name, left)
    result = store_file(path)
    log.info("Market lines: %d of %d games stored, %d lines (%d under way, skipped)", len(result.stored),
             result.games, result.rows, result.started)
    for line in result.skipped:
        log.info("  Skipped %s", line)
    if args.upload:
        from ingestion import azure_upload
        log.info("Azure upload: %s", azure_upload.publish())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
