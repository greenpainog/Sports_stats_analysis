"""Player bios (position, shirt number, height, weight, birth date, country) from the people lists.

Each Euroleague/EuroCup season's people list (ingestion/images.people, saved as
data/raw/euroleague/people_E2026.json and so on) has every player of that
season's clubs. Only saved lists are read here: ingestion/images fetches them
(and the daily update refreshes the current season's once a week).

A newer season replaces an older one, and within a season a player's active
entry (his current club) replaces one he has left. Greek-league-only players
are not in these lists, so their bio stays empty.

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
        total, with_bio = conn.execute("SELECT COUNT(*), SUM(height_cm IS NOT NULL) FROM players").fetchone()
        print(f"Bios for {count} player(s); {with_bio} of {total} players have a height.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
