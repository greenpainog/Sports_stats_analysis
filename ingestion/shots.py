"""Every field-goal attempt's spot on the floor, from the saved Euroleague/EuroCup shot lists.

The shot list ("Points" endpoint, saved as data/raw/euroleague/points_E2026_17.json
when a game is loaded) has one row per field-goal attempt and made free throw:
the shooter, made or missed, 2 or 3, x/y in cm (basket at 0,0), the minute and
clock. Only field goals are kept (free throws have no spot). Reads data/raw/
only: no requests.

    python -m ingestion.shots              # games not read yet
    python -m ingestion.shots --rebuild    # every game again
"""
import argparse
import json

from database import db
from database.schema import create_tables
from ingestion import euroleague

FIELD_GOALS = {"2FGM": (2, 1), "2FGA": (2, 0), "3FGM": (3, 1), "3FGA": (3, 0)}
QUARTER_MINUTES = 10
OVERTIME_MINUTES = 5


def period_of(minute):
    """The shot list's game minute (1-40, then 41-45 for the first overtime...) as a period: 1-4, 5+."""
    if minute <= 4 * QUARTER_MINUTES:
        return max(1, (minute - 1) // QUARTER_MINUTES + 1)
    return 5 + (minute - 4 * QUARTER_MINUTES - 1) // OVERTIME_MINUTES


def parse_shots(rows):
    """The field-goal rows as dicts with source codes (team, player), not our ids. Pure."""
    shots = []
    for row in rows:
        kind = FIELD_GOALS.get(euroleague.shot_action(row))
        if kind is None:
            continue
        value, made = kind
        shots.append({
            "team": euroleague._clean(row.get("TEAM")), "player": euroleague._player_code(row.get("ID_PLAYER")),
            "play_number": row.get("NUM_ANOT"), "value": value, "made": made,
            "x": int(row["COORD_X"]), "y": int(row["COORD_Y"]), "zone": euroleague._clean(row.get("ZONE")) or None,
            "period": period_of(int(row.get("MINUTE") or 1)), "clock": euroleague._clean(row.get("CONSOLE")) or None,
            "fastbreak": int(euroleague._clean(row.get("FASTBREAK")) == "1"),
            "second_chance": int(euroleague._clean(row.get("SECOND_CHANCE")) == "1"),
        })
    return shots


def store_game_shots(conn, game_id, rows):
    """Replace one game's shots (no commit). Returns (shots saved, rows skipped)."""
    teams = dict(conn.execute(
        """SELECT t.source_team_id, t.id FROM games g JOIN teams t ON t.id IN (g.home_team_id, g.away_team_id)
           WHERE g.id = ?""", (game_id,)).fetchall())
    players = dict(conn.execute(
        """SELECT p.source_player_id, p.id FROM game_appearances a JOIN players p ON p.id = a.player_id
           WHERE a.game_id = ?""", (game_id,)).fetchall())
    saved, skipped = [], 0
    for shot in parse_shots(rows):
        team_id, player_id = teams.get(shot["team"]), players.get(shot["player"])
        if team_id is None or player_id is None:
            skipped += 1
            continue
        saved.append((game_id, team_id, player_id, shot["play_number"], shot["value"], shot["made"], shot["x"],
                      shot["y"], shot["zone"], shot["period"], shot["clock"], shot["fastbreak"], shot["second_chance"]))
    conn.execute("DELETE FROM shots WHERE game_id = ?", (game_id,))
    conn.executemany(
        """INSERT INTO shots (game_id, team_id, player_id, play_number, value, made, x, y, zone, period, clock,
                              fastbreak, second_chance) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", saved)
    conn.execute("INSERT OR REPLACE INTO shot_checks (game_id, shots, skipped) VALUES (?, ?, ?)",
                 (game_id, len(saved), skipped))
    return len(saved), skipped


def store_shots(conn, rebuild=False, raw_dir=None):
    """Store the shots of every loaded Euroleague/EuroCup game with a saved shot list.

    Games already in shot_checks are skipped unless `rebuild`. Returns (games, shots, skipped rows).
    """
    raw_dir = raw_dir or euroleague.RAW_DIR
    rows = conn.execute(
        """SELECT id, source_game_id FROM games WHERE source = ? AND status = 'finished'
             AND id IN (SELECT game_id FROM game_appearances)  -- not the few known only by their score
             AND (? OR id NOT IN (SELECT game_id FROM shot_checks)) ORDER BY source_game_id""",
        (euroleague.SOURCE, int(rebuild))).fetchall()
    games = shots = skipped = 0
    for game_id, source_game_id in rows:
        season_code, gamecode = source_game_id.split("-")  # 'E2026-17'
        path = raw_dir / f"points_{season_code}_{gamecode}.json"
        if not path.exists():
            continue
        saved, missed = store_game_shots(conn, game_id, json.loads(path.read_text(encoding="utf-8"))["Rows"])
        games, shots, skipped = games + 1, shots + saved, skipped + missed
    conn.commit()
    return games, shots, skipped


def main():
    parser = argparse.ArgumentParser(description="Store field-goal spots from the saved shot lists.")
    parser.add_argument("--rebuild", action="store_true", help="read every game's shot list again")
    args = parser.parse_args()
    create_tables()
    conn = db.get_connection()
    try:
        games, shots, skipped = store_shots(conn, rebuild=args.rebuild)
        print(f"Stored {shots} shots from {games} game(s); {skipped} row(s) without a known player or team.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
