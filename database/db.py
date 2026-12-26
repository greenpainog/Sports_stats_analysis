import os
import sqlite3
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Absolute, so it works whatever folder a command or server is started from.
# Set SPORTS_DB_PATH to use another database (e.g. in Docker or for a demo).
DATABASE_FILE = os.environ.get(
    "SPORTS_DB_PATH", str(PROJECT_ROOT / "data" / "sports_analytics.db")
)

# The NBA has a file of its own (ingestion/nba.py says why). Its games, teams and players are numbered from
# NBA_FIRST_ID, so an id alone tells which file it is in. No file (the public site): no NBA.
NBA = "nba"
NBA_DATABASE_FILE = os.environ.get("NBA_DB_PATH", str(PROJECT_ROOT / "data" / "nba.db"))
NBA_FIRST_ID = 1_000_000


def has_nba():
    return os.path.exists(NBA_DATABASE_FILE)


def league_file(entity_id):
    """'nba' when a game, team or player id belongs to the NBA's file, else None (the main one)."""
    return NBA if entity_id >= NBA_FIRST_ID and has_nba() else None


def get_connection(competition=None):
    """The database of a league ('nba' has its own); the main one without a competition."""
    connection = sqlite3.connect(NBA_DATABASE_FILE if competition == NBA else DATABASE_FILE)
    # SQLite leaves foreign-key checks off by default. Enable them for each
    # connection so the new tables cannot point at missing teams or games.
    connection.execute("PRAGMA foreign_keys = ON")
    return connection
