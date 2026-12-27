"""The NBA's injury report, from PropLine, into the NBA's own database.

PropLine's feed (GET /v1/sports/basketball_nba/injuries, on the free plan) lists every player on ESPN's injury
list or the NBA's official report: his status, the reason and the game the official status is for. Its terms
allow showing and keeping the data, not reselling it. Players come with ESPN's ids, which are our source ids;
the few without one are found by name on their team.

The official status is for one game. So it counts until that game has started; after it, ESPN's own status does
("Day-To-Day": questionable). Nothing here is ever guessed from missed games.

The report is asked for when it's needed: a game's page or projections being opened (refresh: at most one
request in REFRESH_MINUTES), and by the daily update.

    python -m ingestion.nba_injuries
"""
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import database.db as db
from analysis.cache import keeping_results
from analysis.injuries import MAX_NOTE
from database.aliases import normalize_name
from database.schema import INJURIES_TABLE_SQL, INJURY_REPORT_TABLE_SQL
from ingestion import propline
from ingestion.odds_api import api_key

log = logging.getLogger(__name__)

API_URL = "https://api.prop-line.com/v1/sports/basketball_nba/injuries"
SOURCE = "nba_report"
SOURCE_NAME = "the NBA's injury report and ESPN, via PropLine"
SOURCE_URL = "https://www.espn.com/nba/injuries"  # the public list, for the page's link
REFRESH_MINUTES = 30
RETRY_MINUTES = 2  # after a failed request, before the next one
STATUSES = {"out": "out", "doubtful": "doubtful", "questionable": "questionable", "day to day": "questionable",
            "probable": "probable", "available": "available"}

_lock = threading.Lock()
_failed_at = None


@dataclass
class LoadResult:
    lines: int = 0
    found: int = 0
    not_found: list = field(default_factory=list)  # "Team: Player" with no game here yet
    unknown_teams: list = field(default_factory=list)


def status_of(row, now):
    """(our status, the report's own word) of one line, for his next game."""
    official, until = row.get("official_status"), row.get("official_game_at")
    text = official if official and until and until > now else row.get("status")
    return STATUSES.get(normalize_name(text or ""), "listed"), text


def comment_of(row, now):
    """'Left Achilles Tendinitis / Tendinopathy; expected back 10 Jan 2027' (a date already past says nothing)."""
    reason = (row.get("official_reason") or "").removeprefix("Injury/Illness - ").strip()
    if not reason:
        reason = " ".join(part for part in (row.get("side"), row.get("injury_type"), row.get("detail")) if part)
    back = row.get("expected_return") or ""
    if back > now[:10]:
        day = date.fromisoformat(back[:10])
        reason = "; ".join(part for part in (reason, f"expected back {day.day} {day:%b %Y}") if part)
    return reason[:MAX_NOTE]


def store(players, reported_at, conn=None):
    """Replace the NBA's stored report with this one. Returns a LoadResult."""
    own = conn is None
    conn = conn or db.get_connection(db.NBA)
    result = LoadResult(lines=len(players))
    try:
        conn.execute(INJURIES_TABLE_SQL)
        conn.execute(INJURY_REPORT_TABLE_SQL)
        teams = {normalize_name(alias): team_id for alias, team_id in conn.execute(
            "SELECT alias, team_id FROM team_aliases UNION SELECT name, id FROM teams")}
        ids = dict(conn.execute("SELECT source_player_id, id FROM players"))
        report, injuries = [], {}
        for row in players:
            team_id = teams.get(normalize_name(row.get("team") or "")) or teams.get(normalize_name(row.get("team_abbr") or ""))
            name = (row.get("player_name") or "").strip()
            if team_id is None or not name:
                result.unknown_teams.append(row.get("team") or name)
                continue
            player_id = ids.get(str(row["espn_athlete_id"])) if row.get("espn_athlete_id") else None
            if player_id is None:
                player_id = propline.match_player(name, propline._roster(conn, (team_id,), reported_at))
            status, text = status_of(row, reported_at)
            comment = comment_of(row, reported_at)
            report.append((db.NBA, team_id, player_id, name, row.get("position"), status, text, comment or None,
                           reported_at, SOURCE, SOURCE_URL))
            if player_id is None:
                result.not_found.append(f"{row.get('team')}: {name}")
            else:
                injuries[player_id] = (player_id, team_id, status, comment or text or name, reported_at, SOURCE, SOURCE_URL)
        with conn:
            conn.execute("DELETE FROM injury_report")
            conn.execute("DELETE FROM injuries")
            conn.executemany(
                """INSERT INTO injury_report (competition, team_id, player_id, name, position, status, status_text,
                   comment, reported_at, source, source_url) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", report)
            conn.executemany(
                """INSERT INTO injuries (player_id, team_id, status, note, reported_at, source, source_url)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""", list(injuries.values()))
        result.found = len(injuries)
        return result
    finally:
        if own:
            conn.close()


def last_report():
    """When the stored report was fetched (ISO UTC), or None."""
    conn = db.get_connection(db.NBA)
    try:
        conn.execute(INJURY_REPORT_TABLE_SQL)
        return conn.execute("SELECT MAX(reported_at) FROM injury_report").fetchone()[0]
    finally:
        conn.close()


def load(key, now=None, **options):
    """Fetch the report and store it; the LoadResult. An empty answer changes nothing."""
    now = now or datetime.now(timezone.utc)
    players = propline.request(API_URL, key, **options).json().get("players") or []
    if not players:  # never empty in season: better the last report than none
        raise RuntimeError("PropLine's injury report came back empty")
    return store(players, now.strftime("%Y-%m-%dT%H:%M:%SZ"))


def refresh(now=None):
    """Bring the report up to date if it's older than REFRESH_MINUTES. Never raises: a page is waiting."""
    global _failed_at
    if not db.has_nba():
        return
    now = now or datetime.now(timezone.utc)
    with _lock:  # a page asks for several things at once: one request
        if _failed_at and now - _failed_at < timedelta(minutes=RETRY_MINUTES):
            return
        try:
            last = last_report()
            oldest = (now - timedelta(minutes=REFRESH_MINUTES)).strftime("%Y-%m-%dT%H:%M:%SZ")
            key = None if last and last >= oldest else api_key(name=propline.KEY_NAME)
            if key:
                with keeping_results(db.NBA_DATABASE_FILE):
                    load(key, now, attempts=3, wait=lambda _: time.sleep(1), timeout=10)
            _failed_at = None
        except Exception as error:
            _failed_at = now
            log.warning("NBA injury report not refreshed: %s", error)


def update():
    """The daily update's fetch: 0, or 1 when it failed. Without the key there is nothing to do."""
    key = api_key(name=propline.KEY_NAME)
    if not key:
        log.info("NBA injury report: no %s in .env", propline.KEY_NAME)
        return 0
    try:
        result = load(key)
    except Exception:
        log.exception("NBA injury report failed")
        return 1
    log.info("NBA injury report: %d of %d lines found", result.found, result.lines)
    if result.not_found:
        log.info("  No game here yet: %s", "; ".join(result.not_found))
    if result.unknown_teams:
        log.warning("  Unknown teams (skipped): %s", "; ".join(map(str, result.unknown_teams)))
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    raise SystemExit(update())
