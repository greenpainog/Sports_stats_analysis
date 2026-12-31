"""Fetch the database from Azure Blob Storage when the API starts in the cloud.

On Azure the container has no data/ folder: the daily update (on the home or work PC)
uploads the database to Blob Storage, and each time the app starts it downloads a fresh copy
to its own disk. SQLite then reads a normal local file, which is fast and safe; a database on
a network share would be slow and its file locking unreliable.

Set SPORTS_DB_BLOB_URL to the blob's URL, e.g.
    https://<account>.blob.core.windows.net/<container>/sports_analytics.db
Without it nothing is downloaded and the app uses data/sports_analytics.db as before.

The backtests' results come down too, from projections/ next to the database's blob: the game
page's track records read them (data/projections/). They are optional: if one is missing or
broken the app still starts, and that track record is left out.

The NBA has a database of its own (nba.db, next to the main one). It is optional too: without it the app
starts and shows the European leagues, as on a PC without the file.

The app signs in with DefaultAzureCredential: on Azure that is the Container App's managed
identity (an identity Azure gives the app, so no storage key is stored anywhere); on a PC it is
the account of `az login`.
"""
import json
import logging
import os
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import database.db as db

BLOB_URL_SETTING = "SPORTS_DB_BLOB_URL"

# Written by eval/backtest_projections.py and eval/backtest_player_projections.py (_nba: with --nba).
BACKTEST_FILES = ("backtest.json", "player_backtest.json", "backtest_nba.json", "player_backtest_nba.json")
BACKTEST_FOLDER = "projections"
NBA_BLOB = "nba.db"
PROJECTIONS_DIR = db.PROJECT_ROOT / "data" / "projections"

log = logging.getLogger(__name__)


def blob_client(blob_url):
    """A client for one blob, signed in as the app (imported here so tests need no Azure)."""
    from azure.identity import DefaultAzureCredential
    from azure.storage.blob import BlobClient

    return BlobClient.from_blob_url(blob_url, credential=DefaultAzureCredential())


def check_database(path):
    """Raise if the file is not a SQLite database with games in it."""
    connection = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    try:
        games = connection.execute("SELECT COUNT(*) FROM games").fetchone()[0]
    except sqlite3.DatabaseError as error:
        raise RuntimeError(f"The downloaded database is not usable: {error}") from error
    finally:
        connection.close()
    if not games:
        raise RuntimeError("The downloaded database has no games.")
    return games


def download_database(blob_url=None, target=None, client=None):
    """Download the database if SPORTS_DB_BLOB_URL is set; return its path, or None if not set.

    The copy goes to a .partial file first and replaces the database only once it is complete
    and checked, so a failed download never leaves a half-written database behind. A failure
    raises, so the app doesn't start without data (Azure then restarts it).
    """
    blob_url = blob_url or os.environ.get(BLOB_URL_SETTING)
    if not blob_url:
        return None
    target = Path(target or db.DATABASE_FILE)
    partial = target.with_name(target.name + ".partial")
    target.parent.mkdir(parents=True, exist_ok=True)
    client = client or blob_client(blob_url)
    log.info("Downloading the database from %s", blob_url)
    try:
        with open(partial, "wb") as file:
            client.download_blob(max_concurrency=4).readinto(file)
        games = check_database(partial)
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)
    log.info("Database ready: %s games, %.0f MB", games, target.stat().st_size / 1e6)
    return target


def nba_url(database_url):
    """The NBA database's blob, next to the main one: .../data/sports.db -> .../data/nba.db."""
    parts = urlsplit(database_url)
    return urlunsplit(parts._replace(path=f"{parts.path.rsplit('/', 1)[0]}/{NBA_BLOB}"))


def download_nba(blob_url=None, target=None, client=None):
    """Download the NBA database if SPORTS_DB_BLOB_URL is set; return its path, or None without one.

    Never stops the app: if it is missing or broken, the NBA is left out until the next start."""
    blob_url = blob_url or os.environ.get(BLOB_URL_SETTING)
    if not blob_url:
        return None
    url = nba_url(blob_url)
    try:
        return download_database(url, target or db.NBA_DATABASE_FILE, client or blob_client(url))
    except Exception as error:  # noqa: BLE001 - optional: the European leagues don't wait for it
        log.warning("No NBA database from %s (%s): the NBA is left out", url, type(error).__name__)
        return None


def backtest_url(database_url, name):
    """A backtest file's blob, next to the database's: .../data/sports.db -> .../data/projections/<name>."""
    parts = urlsplit(database_url)
    folder = parts.path.rsplit("/", 1)[0]
    return urlunsplit(parts._replace(path=f"{folder}/{BACKTEST_FOLDER}/{name}"))


def download_backtests(blob_url=None, target_dir=None, client_for=None):
    """Download the backtests' results if SPORTS_DB_BLOB_URL is set; return the names downloaded.

    Unlike the database these never stop the app: a file that is missing or isn't JSON is logged
    and skipped (an older copy, if any, stays), and that page leaves its track record out.
    """
    blob_url = blob_url or os.environ.get(BLOB_URL_SETTING)
    if not blob_url:
        return []
    target_dir = Path(target_dir or PROJECTIONS_DIR)
    target_dir.mkdir(parents=True, exist_ok=True)
    client_for = client_for or blob_client
    ready = []
    for name in BACKTEST_FILES:
        url, target = backtest_url(blob_url, name), target_dir / name
        partial = target.with_name(name + ".partial")
        try:
            with open(partial, "wb") as file:
                client_for(url).download_blob().readinto(file)
            json.loads(partial.read_text(encoding="utf-8"))
            os.replace(partial, target)
            ready.append(name)
        except Exception as error:  # noqa: BLE001 - optional files: nothing here may stop the start
            log.warning("No %s from %s (%s): its track record is left out", name, url, type(error).__name__)
        finally:
            partial.unlink(missing_ok=True)
    log.info("Backtests ready: %s", ", ".join(ready) or "none")
    return ready
