"""Team logo and player photo addresses for the API answers (filled by ingestion/images.py).

Only addresses: the browser loads the pictures from their own servers. Local use
only; they come out before any public release.
"""
import database.db as db
from database.db import get_connection


class Pictures:
    """Logo and photo addresses for some teams and players: .team(id) and .player(id) (None if none)."""

    def __init__(self, teams=None, players=None):
        self.teams, self.players = teams or {}, players or {}

    def team(self, team_id):
        return self.teams.get(team_id)

    def player(self, player_id):
        return self.players.get(player_id)


def _lookup(conn, table, column, ids):
    ids = sorted({i for i in ids if i is not None})
    if not ids or column not in {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}:
        return {}  # nothing asked, or a database from before the column existed
    marks = ",".join("?" * len(ids))
    # Table and column names come from this module, never from a request.
    return dict(conn.execute(
        f"SELECT id, {column} FROM {table} WHERE id IN ({marks}) AND {column} IS NOT NULL", ids).fetchall())


def pictures(team_ids=(), player_ids=()):
    """The saved logo and photo addresses of these teams and players."""
    found = Pictures()
    for competition, mine in ((None, lambda i: i < db.NBA_FIRST_ID), (db.NBA, lambda i: i >= db.NBA_FIRST_ID)):
        teams, players = ([i for i in ids if i is not None and mine(i)] for ids in (team_ids, player_ids))
        if not teams and not players or competition == db.NBA and not db.has_nba():
            continue
        conn = get_connection(competition)
        try:
            found.teams |= _lookup(conn, "teams", "logo_url", teams)
            found.players |= _lookup(conn, "players", "photo_url", players)
        finally:
            conn.close()
    return found
