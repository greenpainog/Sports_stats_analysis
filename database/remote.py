"""Fetch the database from Azure Blob Storage when the API starts in the cloud.

On Azure the container has no data/ folder: the daily update (on the home or work PC)
uploads the database to Blob Storage, and each time the app starts it downloads a fresh copy
to its own disk. SQLite then reads a normal local file, which is fast and safe; a database on
a network share would be slow and its file locking unreliable.

Set SPORTS_DB_BLOB_URL to the blob's URL, e.g.
    https://<account>.blob.core.windows.net/<container>/sports_analytics.db
Without it nothing is downloaded and the app uses data/sports_analytics.db as before.

The app signs in with DefaultAzureCredential: on Azure that is the Container App's managed
identity (an identity Azure gives the app, so no storage key is stored anywhere); on a PC it is
the account of `az login`.
"""
import logging
import os
import sqlite3
from pathlib import Path

import database.db as db

BLOB_URL_SETTING = "SPORTS_DB_BLOB_URL"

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
