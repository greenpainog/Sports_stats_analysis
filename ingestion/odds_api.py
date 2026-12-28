"""Fetch the Euroleague's and the NBA's game lines from The Odds API into the market_lines table.

The Odds API is a licensed odds feed. Its terms (2026-08-31) allow displaying its data in a website,
commercial use included, and storing it; they forbid reselling or redistributing it as a data
product of its own. Attribution is optional; the page credits it anyway.

One call per league and run: /v4/sports/<league>/odds with the European bookmakers (regions=eu) and
three markets (winner, handicap, total), which costs 3 of the free plan's 500 credits a month. Two runs
a day for two leagues are about 360 a month. Player props are asked game by game (a credit per market
and game), which the NBA's 1,230 games would take far past the plan, so they aren't fetched. The NBA is
fetched only where its own database is, and its lines go there, not into the main one.
The answer is saved as it came under data/raw/oddsapi/, then read from the saved copy: each game is
matched to ours by the two team names and the start time (analysis.odds.match_game), and its rows
replace that game's earlier ones. A game already under way is skipped (the answer then holds
in-game lines), so the last lines before tip-off stay. Every reading's market line is also kept, with
the model's chance at that moment, in market_history (analysis/market_history.py). The API has no Euroleague player props, no EuroCup and no Greek
league (checked 2026-12-18).

The key is ODDS_API_KEY in .env (any capitalisation of the name). It is never logged.

Each run that fetches first fetches the player lines from PropLine too (ingestion/propline.py), so the
17:00 and 21:00 scheduled runs bring both. A problem there never stops the game lines, and one with a
league never stops the other.

    python -m ingestion.odds_api            # fetch and store
    python -m ingestion.odds_api --upload   # and send the database to Azure
    python -m ingestion.odds_api --league nba   # one league alone, without the player lines
    python -m ingestion.odds_api --file data/raw/oddsapi/<saved>.json   # store a saved answer again
    python -m ingestion.odds_api --history  # fill market_history from every saved answer, fetching nothing
"""
import argparse
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from analysis.market_history import add_readings
from analysis.odds import MATCH_WINDOW, OddsError, match_game
from analysis.stat_query import LEAGUE_PAGES
from database.db import NBA, PROJECT_ROOT, get_connection, has_nba
from database.schema import MARKET_LINES_TABLE_SQL

log = logging.getLogger(__name__)

API_URL = "https://api.the-odds-api.com/v4/sports/{sport}/odds"
SPORTS = {"euroleague": "basketball_euroleague", NBA: "basketball_nba"}
MATCH_WINDOWS = {NBA: timedelta(hours=8)}  # two NBA teams can meet again the next day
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
    readings: dict = field(default_factory=dict)  # source_game_id -> its rows


def api_key(env_file=PROJECT_ROOT / ".env", name=KEY_NAME):
    """The key from .env (the name in any capitals), or None."""
    from dotenv import dotenv_values

    for setting, value in dotenv_values(env_file).items():
        if setting.upper() == name and value and value.strip():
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


def store(events, fetched_at, competition="euroleague", conn=None, replace=True):
    """Match each game and replace its rows (replace=False: only read them, into `readings`). Returns a StoreResult."""
    own = conn is None
    conn = conn or get_connection(competition)
    result = StoreResult(games=len(events))
    code = LEAGUE_PAGES[competition]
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
                        event["home_team"], event["away_team"], event.get("commence_time"), conn=conn,
                        window=MATCH_WINDOWS.get(competition, MATCH_WINDOW))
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
                result.readings[game_id] = rows
                if not replace:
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


def answer_time(path):
    """When a saved answer was fetched, from its file name (…_20261218T200000Z.json)."""
    stamp = Path(path).stem.rsplit("_", 1)[-1]
    return datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").strftime("%Y-%m-%dT%H:%M:%SZ")


def file_league(path):
    """The league of a saved answer, from its file name ('nba_20261227T190000Z.json')."""
    league = Path(path).stem.rsplit("_", 1)[0]
    if league not in SPORTS:
        raise ValueError(f"{Path(path).name}: the name doesn't start with a league ({', '.join(SPORTS)}).")
    return league


def store_file(path, competition="euroleague", conn=None):
    """Store a saved answer."""
    return store(json.loads(Path(path).read_text(encoding="utf-8")), answer_time(path), competition, conn)


def fill_history(competition="euroleague", raw_dir=RAW_DIR):
    """Add every saved answer to market_history (what is already there stays). Returns the rows added."""
    added = 0
    for path in sorted(Path(raw_dir).glob(f"{competition}_*T*Z.json")):
        fetched_at = answer_time(path)
        found = store(json.loads(path.read_text(encoding="utf-8")), fetched_at, competition, replace=False)
        rows = add_readings(found.readings, fetched_at, competition, replayed=True)
        log.info("  %s: %d games, %d rows added", path.name, len(found.readings), rows)
        added += rows
    return added


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fetch the Euroleague's and the NBA's game lines.")
    parser.add_argument("--league", choices=[*SPORTS], help="this league alone (default: every one loaded)")
    parser.add_argument("--file", help="store this saved answer instead of fetching")
    parser.add_argument("--upload", action="store_true", help="then send the database to Azure")
    parser.add_argument("--history", action="store_true",
                        help="fill the odds history from every saved answer, fetching nothing")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its request lines show the address, key included
    if args.history:
        for league in [args.league] if args.league else _leagues():
            log.info("Odds history (%s): %d rows added", league, fill_history(league))
        return _upload() if args.upload else 0
    if args.file:
        path = Path(args.file)
        _store_answer(path, args.league or file_league(path), replayed=True)
        return _upload() if args.upload else 0
    if not args.league:
        _player_lines()
    key = api_key()
    if not key:
        log.error("No %s in .env: nothing fetched.", KEY_NAME)
        return 1
    failed = 0
    for league in [args.league] if args.league else _leagues():
        try:
            path, left = fetch(key, league)
            log.info("The Odds API: saved %s (%s credits left this month)", path.name, left)
            _store_answer(path, league)
        except Exception as error:  # the type and our own message only: an address would hold the key
            log.error("%s lines: not stored (%s)", league, error if isinstance(error, RuntimeError) else type(error).__name__)
            failed += 1
    if args.upload:
        _upload()
    return 1 if failed else 0


def _leagues():
    return [league for league in SPORTS if league != NBA or has_nba()]


def _store_answer(path, league, replayed=False):
    result = store_file(path, league)
    log.info("Market lines (%s): %d of %d games stored, %d lines (%d under way, skipped)", league,
             len(result.stored), result.games, result.rows, result.started)
    for line in result.skipped:
        log.info("  Skipped %s", line)
    try:  # the lines are stored already: a problem here must not stop their upload
        added = add_readings(result.readings, answer_time(path), league, replayed=replayed)
        log.info("Odds history (%s): %d rows added", league, added)
    except Exception:
        log.exception("Odds history (%s): not added (python -m ingestion.odds_api --history adds it later)", league)


def _player_lines():
    try:
        from ingestion import propline
        propline.run()
    except Exception:
        log.exception("Player lines: not fetched")
    try:
        from analysis.round_player_picks import save_coming
        log.info("Player picks: %d saved, to be scored after the games", save_coming("euroleague"))
    except Exception:
        log.exception("Player picks: not saved")


def _upload():
    from ingestion import azure_upload
    log.info("Azure upload: %s", azure_upload.publish())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
