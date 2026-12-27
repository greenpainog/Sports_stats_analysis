"""Daily update: load new Euroleague, EuroCup and Greek league games for the current season.

    python -m ingestion.daily_update

Run once a day (Windows Task Scheduler, see the README). Steps:
1. Take a lock (data/update.lock), so two runs never overlap and the
   one-request-per-second rule holds across both sources.
2. Back up the database to data/backups/ (the last 7 copies are kept).
3. Euroleague, then EuroCup (same API): download the season's game list
   again if it is older than 20 hours, then load finished games that aren't
   saved yet, and give games without one their standings group.
4. Play-by-play: fetch it for Euroleague/EuroCup games that don't have it
   yet, then store their events and stints (see ingestion/play_by_play.py),
   and each new game's shot spots from its saved shot list (ingestion/shots.py).
5. Greek league: re-read the round pages (only stale ones are downloaded)
   and load finished games that aren't saved yet.
   Then save the scheduled games for the scores calendar (ingestion/fixtures.py).
   Then the links to team logos and player photos (ingestion/images.py; the
   season's people lists are fetched again once they are a week old), and
   the player bios from those lists (ingestion/bios.py). Greek-only players'
   bios come from their esake player pages, one per player, team and season,
   each downloaded once (ingestion/esake_bios.py): a normal day fetches only the
   pages of players new to a team.
   Then the Basketnews injury report the injury script last saved
   (scripts/injuries.json, ingestion/injury_report.py; nothing is fetched).
   Then the NBA's new games, into its own database (data/nba.db), on a PC where
   it is loaded (ingestion/nba.py: this season's files, once a day), and their
   play-by-play (ingestion/nba_play_by_play.py).
6. Write a log to data/logs/update-<date>.log, including new Greek players
   that may be the same person as a Euroleague player (to review by hand).
7. Azure: if the data changed, upload the database and restart the app
   (see ingestion/azure_upload.py; only on a PC where it is set up in .env).

Exit code 0 = all fine, 1 = some games failed, 2 = another run holds the lock,
3 = the local update is fine but Azure was not updated.
"""
import logging
import os
import sqlite3
import sys
import time
from datetime import date, datetime
from pathlib import Path

from database import db
from database.schema import create_tables
from ingestion import azure_upload, bios, esake, esake_bios, euroleague, fixtures, images, injury_report, shots

PROJECT_ROOT = db.PROJECT_ROOT
LOCK_FILE = PROJECT_ROOT / "data" / "update.lock"
BACKUP_DIR = PROJECT_ROOT / "data" / "backups"
LOG_DIR = PROJECT_ROOT / "data" / "logs"
BACKUPS_KEPT = 7
STALE_LOCK_HOURS = 6  # a lock older than this was left by a run that crashed

log = logging.getLogger("daily_update")


def current_season(today=None):
    """Start year and esake name of the season in progress: 2026, '2026-27'.

    A season runs from autumn to the next summer, so from July on it is the
    new one.
    """
    today = today or date.today()
    start = today.year if today.month >= 7 else today.year - 1
    return start, f"{start}-{str(start + 1)[2:]}"


class Locked(Exception):
    pass


def acquire_lock(path=LOCK_FILE, stale_hours=STALE_LOCK_HOURS):
    """Create the lock file, or raise Locked if a recent one exists."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and time.time() - path.stat().st_mtime > stale_hours * 3600:
        log.warning("Removing a stale lock from %s", datetime.fromtimestamp(path.stat().st_mtime))
        path.unlink()
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise Locked(f"{path} exists: another update is running.") from None
    os.write(fd, f"{os.getpid()} {datetime.now().isoformat(timespec='seconds')}".encode())
    os.close(fd)


def backup_database(source=None, backup_dir=BACKUP_DIR, keep=BACKUPS_KEPT):
    """Copy the database with SQLite's backup API (safe while it is open); keep the newest `keep`."""
    source = Path(source or db.DATABASE_FILE)
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / f"{source.stem}-{datetime.now():%Y%m%d-%H%M%S}.db"
    with sqlite3.connect(source) as src, sqlite3.connect(target) as dst:
        src.backup(dst)
    for old in sorted(backup_dir.glob(f"{source.stem}-*.db"))[:-keep]:
        old.unlink()
    return target


def update_euroleague(season_start, competition="E"):
    name = euroleague.COMPETITION_NAMES[competition]
    conn = db.get_connection()
    try:
        report = euroleague.ingest_new_games(competition, season_start, conn)
        grouped = euroleague.fill_group_names(conn, competition, season_start)  # standings groups
    finally:
        conn.close()
    log.info("%s %s: %d new game(s)", name, season_start, len(report["saved"]))
    if grouped:
        log.info("  set the standings group of %d game(s)", grouped)
    for code, teams in report["saved"]:
        log.info("  saved game %s: %s", code, teams)
    for code, note in report["notes"]:
        log.info("  note game %s: %s", code, note)
    for code, why in report["waiting"]:
        log.info("  waiting game %s: %s", code, why)
    for code, error in report["failed"]:
        log.error("  FAILED game %s: %s", code, error)
    return len(report["failed"])


def update_play_by_play():
    conn = db.get_connection()
    try:
        failures = euroleague.fetch_play_by_play(conn, verbose=False)
        checks = euroleague.store_play_by_play(conn, verbose=False)
        shot_games, shot_count, _ = shots.store_shots(conn)  # the shot lists were saved with the games
    finally:
        conn.close()
    log.info("Play-by-play: stored %d game(s); shots: %d from %d game(s)", len(checks), shot_count, shot_games)
    for check in checks:
        if check["plus_minus_mismatches"] or check["problems"]:
            log.warning("  game id %s: stints differ from the box score (%d plus-minus mismatch(es), "
                        "minutes up to %ss off) %s", check["game_id"], check["plus_minus_mismatches"],
                        check["minutes_max_diff"], check["problems"] or "")
    for source_game_id, error in failures:
        log.error("  FAILED play-by-play %s: %s", source_game_id, error)
    return len(failures)


def update_greek_league(season_name):
    if season_name not in esake.CHAMPIONSHIPS:
        log.error("Greek league %s: no championship id in esake.CHAMPIONSHIPS; add it "
                  "(from the season list on www.esake.gr results pages).", season_name)
        return 1
    report = esake.ingest_season(season_name, verbose=False, only_new=True)
    log.info("Greek league %s: %d new game(s)", season_name, len(report["new"]))
    for idgame in report["new"]:
        log.info("  saved game %s", idgame)
    for name, other in report["linked"]:
        log.info("  linked new player %s -> %s (exact name)", name, other)
    seen = set()
    for name, esake_id, candidates in report["review"]:
        if esake_id not in seen:
            seen.add(esake_id)
            log.warning("  REVIEW new player %s (%s): similar to %s. Same person? Add to "
                        "MANUAL_PLAYER_LINKS in ingestion/esake.py.", name, esake_id, ", ".join(candidates))
    for idgame, error in report["failed"]:
        log.error("  FAILED game %s: %s", idgame, error)
    return len(report["failed"])


def update_fixture_lists(season_start, season_name):
    """The scores calendar's upcoming games (ingestion/fixtures.py)."""
    for league, (saved, notes) in fixtures.update_fixtures(season_start, season_name).items():
        log.info("Fixtures %s: %d scheduled game(s)", league, saved)
        for note in notes:
            log.info("  note: %s", note)
    return 0


def run(today=None):
    season_start, season_name = current_season(today)
    log.info("Daily update for %s", season_name)
    backup = backup_database()
    log.info("Backed up the database to %s", backup.name)
    create_tables()  # adds tables/columns a newer loader needs; never deletes data
    failures = 0
    steps = (("Euroleague", update_euroleague, (season_start, "E")),
             ("EuroCup", update_euroleague, (season_start, "U")),
             ("Play-by-play", update_play_by_play, ()),
             ("Greek league", update_greek_league, (season_name,)),
             ("Fixtures", update_fixture_lists, (season_start, season_name)),
             ("Pictures", update_pictures, (season_start,)),
             ("Injury report", update_injury_report, ()),
             ("NBA", update_nba, (season_name,)))
    for name, step, args in steps:
        if name == "Greek league":
            time.sleep(euroleague.SECONDS_BETWEEN_REQUESTS)  # each loader times only its own requests
        try:
            failures += step(*args)
        except Exception:  # one league failing shouldn't stop the other
            log.exception("%s update failed", name)
            failures += 1
    log.info("Done: %d failure(s)", failures)
    return failures


def update_pictures(season_start):
    conn = db.get_connection()
    try:
        teams, players = images.fill_pictures(conn, download=True, refresh_season=season_start)
        with_bio = bios.fill_bios(conn)  # from the people lists just refreshed
        bios.fill_clubs(conn)  # and the club each player is registered with now
        greek = esake_bios.fill_esake_bios(conn)  # new Greek-only players' pages
    finally:
        conn.close()
    log.info("Pictures: links for %d team(s) and %d player(s); bios for %d player(s)", teams, players, with_bio)
    log.info("Greek bios: %d new page(s), %d player(s) updated", greek["downloaded"], greek["filled"])
    for word, count in greek["unknown_countries"].items():
        log.warning("  Unknown esake nationality %r (%d player(s)): add it to COUNTRIES in ingestion/esake_bios.py",
                    word, count)
    for idplayer, error in greek["failed"]:
        log.error("  FAILED esake player page %s: %s", idplayer, error)
    return len(greek["failed"])


def update_nba(season_name):
    """This season's NBA games into its own database (data/nba.db), where it is loaded; failures.

    The file never goes online: update_azure sends the main database only."""
    if not db.has_nba():
        return 0
    from ingestion import nba, nba_injuries, nba_play_by_play  # here: they need this module's current_season

    conn = db.get_connection(db.NBA)
    try:
        saved, to_come, notes = nba.load_season(conn, nba.season_year(season_name), current=True)
        checks = nba_play_by_play.load_season(conn, nba.season_year(season_name), current=True)
    finally:
        conn.close()
    log.info("NBA %s: %d game(s) saved (the last days' again), %d to come", season_name, saved, to_come)
    log.info("NBA play-by-play: %s", nba_play_by_play.summary(checks))
    for note in notes:
        log.info("  %s", note)
    return nba_injuries.update()


def update_injury_report():
    """Load the injury report the injury script saved (if any); failures (0: there's no game to miss)."""
    injury_report.load_file()
    return 0


def update_azure():
    """Send the new data to Azure. False if that failed (the local update is kept either way)."""
    try:
        azure_upload.publish()
    except Exception:
        log.exception("Azure upload failed; the next run tries again. If the error says to sign in, "
                      "run `az login` on this PC.")
        return False
    return True


def main():
    os.chdir(PROJECT_ROOT)  # the loaders save raw pages under data/raw/ relative to here
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler(LOG_DIR / f"update-{date.today()}.log", encoding="utf-8"),
                  logging.StreamHandler(sys.stdout)])
    try:
        acquire_lock()
    except Locked as exc:
        log.error("%s", exc)
        sys.exit(2)
    try:
        failures = run()
        azure_ok = update_azure()  # inside the lock: nothing changes the database meanwhile
    finally:
        LOCK_FILE.unlink(missing_ok=True)
    sys.exit(1 if failures else 0 if azure_ok else 3)


if __name__ == "__main__":
    main()
