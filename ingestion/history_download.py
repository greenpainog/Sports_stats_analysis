"""Download the older seasons (2007-08 on) of every league into data/raw/. Nothing is written to the database.

    python -m ingestion.history_download            # start, or carry on where it stopped
    python -m ingestion.history_download --status   # how much is saved so far (no requests)

Euroleague and EuroCup games get the same four files as a new game (header, box
score, shot list, play-by-play); Greek league seasons get their round pages and
game pages. The two sites are read side by side, each one request at a time and
at least a second apart (the loaders' own limits).

It can be stopped at any moment: a saved file is never downloaded again. A game
the source has nothing for is noted in data/raw/history_missing.json and left
alone afterwards. If a site refuses us (403), that site is stopped at once; when
the connection drops, it waits and tries again. It also waits while the daily
update runs (they read the same sites) and between 07:00 and 16:30, unless
--no-quiet-hours-until gives a later date.
"""
import argparse
import json
import logging
import re
import sys
import threading
import time
from datetime import date, datetime
from datetime import time as clock

import requests

from database.db import PROJECT_ROOT
from ingestion import esake, euroleague

log = logging.getLogger("history_download")

FIRST_SEASON = 2007
KINDS = ("Header", "Boxscore", "Points", "PlaybyPlay")
# Last season of each league that wasn't loaded yet (2026-12-25).
LAST_SEASON = {"E": 2023, "U": 2024, "GBL": 2023}

MISSING_FILE = PROJECT_ROOT / "data" / "raw" / "history_missing.json"
UPDATE_LOCK = PROJECT_ROOT / "data" / "update.lock"
LOCK_FRESH_HOURS = 6  # an older lock was left by a run that crashed (as in daily_update)
MOST_PLAYOFF_ROUNDS = 30  # far more than any season has; only so the search always ends
QUIET_FROM, QUIET_TO = clock(7, 0), clock(16, 30)
RETRY_WAITS = (30, 60, 120, 300, 300, 600, 600, 900, 900, 1800, 1800, 1800)  # seconds; about 2.5 hours in all


class Refused(Exception):
    """The site said no (403), or kept failing: stop reading it."""


class Missing(Exception):
    """The source has nothing for this game."""


def seconds_to_wait(now, no_quiet_until=None, lock_age_hours=None):
    """How long to hold off before the next request: 0, or a minute at a time."""
    if lock_age_hours is not None and lock_age_hours < LOCK_FRESH_HOURS:
        return 60
    if no_quiet_until is not None and now.date() <= no_quiet_until:
        return 0
    return 60 if QUIET_FROM <= now.time() < QUIET_TO else 0


def _lock_age_hours():
    try:
        return (time.time() - UPDATE_LOCK.stat().st_mtime) / 3600
    except FileNotFoundError:
        return None


class Downloader:
    """Shared by both sites' threads: when to wait, what is missing, and the counts."""

    def __init__(self, no_quiet_until=None, sleep=time.sleep):
        self.no_quiet_until, self.sleep = no_quiet_until, sleep
        self.missing = json.loads(MISSING_FILE.read_text(encoding="utf-8")) if MISSING_FILE.exists() else {}
        self.guard = threading.Lock()

    def hold(self):
        said = False
        while wait := seconds_to_wait(datetime.now(), self.no_quiet_until, _lock_age_hours()):
            if not said:
                log.info("Waiting (daily update running, or quiet hours).")
                said = True
            self.sleep(wait)

    def note_missing(self, name, why):
        with self.guard:
            self.missing[name] = why
            partial = MISSING_FILE.with_suffix(".part")
            partial.write_text(json.dumps(self.missing, indent=1, sort_keys=True), encoding="utf-8")
            partial.replace(MISSING_FILE)

    def get(self, fetch):
        """fetch() with patience. Raises Missing when there is nothing, Refused when the site should be left alone."""
        empty = 0
        for wait in (*RETRY_WAITS, None):
            self.hold()
            try:
                return fetch()
            except json.JSONDecodeError:  # an empty answer: the source has no such file
                empty += 1
                if empty == 2:
                    raise Missing("empty answer") from None
                self.sleep(5)
                continue
            except requests.HTTPError as exc:
                status = exc.response.status_code
                if status == 404:
                    raise Missing("404") from None
                if status != 429 and status < 500:
                    raise Refused(f"HTTP {status}") from None
                problem = f"HTTP {status}"
            except requests.RequestException as exc:
                problem = type(exc).__name__
            if wait is None:
                raise Refused(f"still failing: {problem}")
            log.warning("%s; trying again in %s s", problem, wait)
            self.sleep(wait)
        raise Refused("still failing")


def european_seasons():
    """[(competition, start year)], newest first, the two leagues in turn."""
    return [(competition, year) for year in range(max(LAST_SEASON["E"], LAST_SEASON["U"]), FIRST_SEASON - 1, -1)
            for competition in ("E", "U") if year <= LAST_SEASON[competition]]


def european_file(kind, competition, season, gamecode):
    return euroleague.RAW_DIR / f"{kind.lower()}_{competition}{season}_{gamecode}.json"


def download_european(downloader):
    for competition, season in european_seasons():
        games = downloader.get(lambda: euroleague.fetch_season_games(competition, season))
        played = sorted(code for code, game in games.items() if game.get("played"))
        for number, gamecode in enumerate(played, start=1):
            for kind in KINDS:
                path = european_file(kind, competition, season, gamecode)
                if path.exists() or path.name in downloader.missing:
                    continue
                try:
                    downloader.get(lambda: euroleague.fetch_json(kind, competition, season, gamecode))
                except Missing as exc:
                    downloader.note_missing(path.name, str(exc))
            if number % 50 == 0:
                log.info("%s%s: %s of %s games", competition, season, number, len(played))
        log.info("%s%s done: %s games", competition, season, len(played))


def greek_seasons():
    return [euroleague.season_name(year) for year in range(LAST_SEASON["GBL"], FIRST_SEASON - 1, -1)]


def round_codes(html):
    """The rounds in a results page's list: [('01η', '01'), ('QF1', '201'), ...]."""
    return re.findall(r"append\(new Option\('([^']*)', '(\d+)'\)", html)


def _greek_round(downloader, championship, series, playoffs=False):
    # A finished season's page never changes, so a saved copy is always good enough.
    saved = esake.round_path(championship, series, playoffs).exists()
    fetch = lambda: esake._round_page(championship, series, download=not saved, playoffs=playoffs)
    return fetch() if saved else downloader.get(fetch)


def _numbered_playoff_rounds(downloader, championship):
    """Playoff rounds of the seasons up to 2022-23: '01', '02', ... The site doesn't
    list them (no QF1, SF1, ...), so ask for each one until two in a row are empty."""
    found, empty = [], 0
    for number in range(1, MOST_PLAYOFF_ROUNDS + 1):
        code = f"{number:02d}"
        if "EsakegameView?idgame=" in _greek_round(downloader, championship, code, playoffs=True):
            found.append(code)
            empty = 0
        else:
            empty += 1
            if empty == 2:
                break
    return found


def _greek_game(downloader, idgame):
    path = esake.RAW_DIR / f"game_{idgame}_mode3.html"
    if path.exists() or path.name in downloader.missing:
        return
    try:
        html = downloader.get(lambda: esake.fetch_game_page(idgame))
    except Missing as exc:
        downloader.note_missing(path.name, str(exc))
        return
    if "esake-pgame-view-final-score" not in html:  # an error page: don't keep it as the game's
        path.unlink()
        downloader.note_missing(path.name, "not a game page")


def download_greek(downloader):
    for season in greek_seasons():
        championship, games = esake.CHAMPIONSHIPS[season], 0
        rounds = [int(code) for _, code in round_codes(_greek_round(downloader, championship, 1))] or [1]
        pages = [(series, False) for series in rounds]
        second_phase = _greek_round(downloader, championship, "", playoffs=True)
        series_codes = (esake.playoff_series(second_phase) if round_codes(second_phase)
                        else _numbered_playoff_rounds(downloader, championship))
        pages += [(code, True) for code in series_codes]
        left_out = [label for label, code in round_codes(second_phase) if code not in series_codes]
        if left_out:
            log.info("Greek league %s: second-phase rounds left out: %s", season, ", ".join(left_out))
        for series, playoffs in pages:
            html = _greek_round(downloader, championship, series, playoffs)
            for game in esake.list_games(html, season):
                if game["score"] is not None:
                    _greek_game(downloader, game["idgame"])
                    games += 1
        log.info("Greek league %s done: %s games, %s second-phase rounds", season, games, len(series_codes))


def _run(name, work, downloader, problems):
    try:
        work(downloader)
        log.info("%s: everything is downloaded.", name)
    except Refused as exc:
        problems.append(name)
        log.error("%s: stopped, %s. Run it again later to carry on.", name, exc)
    except Exception:
        problems.append(name)
        log.exception("%s: stopped by an error.", name)


def status():
    """Lines saying how many games of each season are saved. Reads data/raw/ only."""
    missing = json.loads(MISSING_FILE.read_text(encoding="utf-8")) if MISSING_FILE.exists() else {}
    lines, total, wanted = [], 0, 0
    for competition, season in european_seasons():
        try:
            games = euroleague.fetch_season_games(competition, season, download=False)
        except euroleague.NotCached:
            lines.append(f"{competition}{season}: not started")
            continue
        played = [code for code, game in games.items() if game.get("played")]
        done = sum(all((path := european_file(kind, competition, season, code)).exists() or path.name in missing
                       for kind in KINDS) for code in played)
        total, wanted = total + done, wanted + len(played)
        lines.append(f"{competition}{season}: {done} of {len(played)} games")
    lines.append(f"Euroleague and EuroCup: {total} of {wanted} games in the seasons listed")
    for season in greek_seasons():
        ids = set()
        for path in esake.RAW_DIR.glob(f"results_{esake.CHAMPIONSHIPS[season]}_*.html"):
            ids |= {g["idgame"] for g in esake.list_games(path.read_text(encoding="utf-8"), season) if g["score"]}
        done = sum((esake.RAW_DIR / f"game_{i}_mode3.html").exists() for i in ids)
        lines.append(f"Greek league {season}: {done} of {len(ids)} games in the round pages saved so far")
    lines.append(f"Files the sources have nothing for: {len(missing)}")
    return lines


def main():
    parser = argparse.ArgumentParser(description="Download the older seasons into data/raw/.")
    parser.add_argument("--status", action="store_true", help="only say how much is saved")
    parser.add_argument("--no-quiet-hours-until", type=date.fromisoformat, metavar="YYYY-MM-DD",
                        help="also download between 07:00 and 16:30, up to and including this day")
    args = parser.parse_args()
    if args.status:
        print("\n".join(status()))
        return
    log_file = PROJECT_ROOT / "data" / "logs" / "history_download.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler(log_file, encoding="utf-8")])
    downloader, problems = Downloader(args.no_quiet_hours_until), []
    threads = [threading.Thread(target=_run, args=(name, work, downloader, problems), daemon=True)
               for name, work in (("Euroleague and EuroCup", download_european), ("Greek league", download_greek))]
    for thread in threads:
        thread.start()
    for thread in threads:
        while thread.is_alive():  # a plain join() can't be interrupted with Ctrl+C on Windows
            thread.join(1)
    raise SystemExit(1 if problems else 0)


if __name__ == "__main__":
    main()
