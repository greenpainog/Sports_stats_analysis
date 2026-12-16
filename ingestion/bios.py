"""Player bios (position, shirt number, height, weight, birth date, country) from the people lists.

Each Euroleague/EuroCup season's people list (ingestion/images.people, saved as
data/raw/euroleague/people_E2026.json and so on) has every player of that
season's clubs. Only saved lists are read here: ingestion/images fetches them
(and the daily update refreshes the current season's once a week).

A newer season replaces an older one, and within a season a player's active
entry (his current club) replaces one he has left. Greek-league-only players
are not in these lists, so their bio stays empty.

The same active entries give the club each player is registered with now
(players.club_team_id, and club_since: the day the entry started). A player
who moved but hasn't played for his new club yet (Tamir Blatt, Maccabi to
Hapoel in November 2026, injured) has only old games, so his latest game
can't say where he is now; the pages use the club when it started after his
latest game (analysis/players.current_team).

    python -m ingestion.bios
"""
from database import db
from database.schema import create_tables
from ingestion import euroleague
from ingestion.images import PLAYER, _row_ids, _seasons, people

# players column -> how to read it from a people entry
BIO_COLUMNS = ("position", "jersey", "height_cm", "weight_kg", "birth_date", "birth_country", "country")


def bio(entry):
    """{column: value} for one people entry; values the source leaves empty are left out."""
    person = entry.get("person") or {}
    found = {
        "position": entry.get("positionName"),
        "jersey": (entry.get("dorsal") or "").strip() or None,
        "height_cm": person.get("height") or None,  # 0 means unknown
        "weight_kg": person.get("weight") or None,
        "birth_date": (person.get("birthDate") or "")[:10] or None,
        "birth_country": (person.get("birthCountry") or {}).get("name"),
        "country": (person.get("country") or {}).get("name"),
    }
    return {column: value for column, value in found.items() if value}


def euroleague_bios(competition, season):
    """{our player code ('P015557'): {column: value}} from a saved people list ({} if not saved)."""
    try:
        found = people(competition, season, download=False)
    except euroleague.NotCached:
        return {}
    bios = {}
    # Players who left the club first, so the active entry (his current club) wins.
    for entry in sorted(found, key=lambda e: bool(e.get("active"))):
        code = (entry.get("person") or {}).get("code")
        if entry.get("type") == PLAYER and code:
            bios.setdefault(euroleague._player_code(f"P{code.zfill(6)}"), {}).update(bio(entry))
    return bios


def euroleague_clubs(competition, season):
    """{our player code: (club code, start day)} of each active player entry in a saved people list."""
    try:
        found = people(competition, season, download=False)
    except euroleague.NotCached:
        return {}
    clubs = {}
    for entry in found:
        code = (entry.get("person") or {}).get("code")
        club = (entry.get("club") or {}).get("code")
        since = (entry.get("startDate") or "")[:10]
        if entry.get("type") == PLAYER and entry.get("active") and code and club and since:
            key = euroleague._player_code(f"P{code.zfill(6)}")
            if key not in clubs or since > clubs[key][1]:
                clubs[key] = (club, since)
    return clubs


def fill_clubs(conn):
    """Set players.club_team_id and club_since from the saved people lists; returns how many.

    Of all his active entries (every loaded season, Euroleague and EuroCup), the one
    that started last wins. Everyone else's club is cleared, so a stale one can't stay.
    """
    players = _row_ids(conn, "player", euroleague.SOURCE)
    teams = _row_ids(conn, "team", euroleague.SOURCE)
    found = {}  # our player row -> (our team row, start day)
    for competition, season in _seasons(conn):
        for code, (club, since) in euroleague_clubs(competition, season).items():
            if code in players and club in teams:
                row = players[code]
                if row not in found or since > found[row][1]:
                    found[row] = (teams[club], since)
    with conn:
        conn.execute("UPDATE players SET club_team_id = NULL, club_since = NULL")
        conn.executemany("UPDATE players SET club_team_id = ?, club_since = ? WHERE id = ?",
                         [(team, since, row) for row, (team, since) in found.items()])
    return len(found)


def fill_bios(conn):
    """Set the BIO_COLUMNS of every player found in a saved people list; returns how many."""
    rows = _row_ids(conn, "player", euroleague.SOURCE)
    found = {}  # our row id -> {column: value}
    for competition, season in _seasons(conn):  # oldest first: newer seasons win
        for code, values in euroleague_bios(competition, season).items():
            if code in rows:
                found.setdefault(rows[code], {}).update(values)
    with conn:
        for row, values in found.items():
            # Column names come from BIO_COLUMNS (fixed), values are parameters.
            columns = [c for c in BIO_COLUMNS if c in values]
            conn.execute(f"UPDATE players SET {', '.join(f'{c} = ?' for c in columns)} WHERE id = ?",
                         [values[c] for c in columns] + [row])
    return len(found)


def main():
    create_tables()
    conn = db.get_connection()
    try:
        count = fill_bios(conn)
        clubs = fill_clubs(conn)
        print(f"Clubs for {clubs} player(s).")
        total, with_bio = conn.execute("SELECT COUNT(*), SUM(height_cm IS NOT NULL) FROM players").fetchone()
        print(f"Bios for {count} player(s); {with_bio} of {total} players have a height.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
