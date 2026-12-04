"""Scheduled games (fixtures) for the scores calendar, from the leagues' schedules.

    python -m ingestion.fixtures            # this season, all three leagues

Euroleague and EuroCup: the season's game list, which the daily update already
downloads (no extra requests). Greek league: esake.gr's round pages, one per
round. A page is downloaded once; a round starting within the next 7 days is
downloaded again at most once a day, to catch moved games.

Each run replaces the season's fixtures with the games the schedule lists that
aren't in `games` yet: upcoming games, and finished ones still waiting to be
loaded. Played games come from `games` (see analysis/schedule.py).
"""
import argparse
import logging
from datetime import datetime, timedelta, timezone

from database.db import get_connection
from database.repositories import _find_or_create_named_row
from ingestion import esake, euroleague

log = logging.getLogger(__name__)

REFRESH_WITHIN = timedelta(days=7)  # rounds this close are checked for moved games...
REFRESH_EVERY_HOURS = 24            # ...at most once a day
MAX_ROUNDS = 40


def _season_id(conn, source_competition_id, season_name):
    row = conn.execute(
        """SELECT s.id FROM seasons s JOIN competitions c ON c.id = s.competition_id
           WHERE c.source_competition_id = ? AND s.name = ?""", (source_competition_id, season_name)).fetchone()
    return row[0] if row else None


def _loaded(conn, source):
    return {row[0] for row in conn.execute("SELECT source_game_id FROM games WHERE source = ?", (source,))}


def _replace(conn, season_id, source, rows):
    """Make `rows` the season's fixtures for `source` (one transaction)."""
    with conn:
        conn.execute("DELETE FROM fixtures WHERE season_id = ? AND source = ?", (season_id, source))
        conn.executemany(
            """INSERT INTO fixtures (season_id, source, source_game_id, start_time, home_team_id, away_team_id,
                                     round_number, phase, venue, time_confirmed) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [(season_id, source, r["source_game_id"], r["start_time"], r["home_team_id"], r["away_team_id"],
              r["round_number"], r["phase"], r["venue"], int(r["time_confirmed"])) for r in rows])


def euroleague_fixtures(conn, competition, season, download=True):
    """Fixtures of one Euroleague ("E") or EuroCup ("U") season. Returns (saved, skipped notes)."""
    season_id = _season_id(conn, competition, euroleague.season_name(season))
    if season_id is None:
        return 0, [f"no {euroleague.COMPETITION_NAMES[competition]} {season} season in the database yet"]
    games = euroleague.fetch_season_games(competition, season, download, max_age_hours=20)
    loaded = _loaded(conn, "euroleague")
    rows, notes = [], []
    cursor = conn.cursor()
    for code, game in sorted(games.items()):
        source_game_id = f"{competition}{season}-{code}"
        if source_game_id in loaded:
            continue
        home, away = game["local"]["club"], game["road"]["club"]
        if home.get("isVirtual") or away.get("isVirtual"):  # a playoff slot whose teams aren't known yet
            notes.append(f"{source_game_id}: teams not decided yet")
            continue
        try:
            phase = euroleague._phase(game, source_game_id)
        except ValueError as exc:
            notes.append(str(exc))
            continue
        rows.append({
            "source_game_id": source_game_id,
            "start_time": euroleague.utc_start_time(game),
            "home_team_id": _find_or_create_named_row(cursor, "teams", home["name"], "euroleague", home["code"]),
            "away_team_id": _find_or_create_named_row(cursor, "teams", away["name"], "euroleague", away["code"]),
            "round_number": game.get("round"),
            "phase": phase,
            "venue": (game.get("venue") or {}).get("name"),
            "time_confirmed": game.get("confirmedDate", True) and game.get("confirmedHour", True),
        })
    _replace(conn, season_id, "euroleague", rows)
    return len(rows), notes


def _greek_round_page(championship, series, season, now, download=True):
    """A round page, downloaded again (at most daily) while its games start within a week."""
    path = esake.RAW_DIR / f"results_{championship}_r{series:02d}.html"
    max_age = None
    if path.exists():
        upcoming = [g["start_time"] for g in esake.program_games(path.read_text(encoding="utf-8"), season)
                    if g["score"] is None and g["start_time"]]
        soonest = min(upcoming, default=None)
        if soonest and datetime.strptime(soonest, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) - now < REFRESH_WITHIN:
            max_age = REFRESH_EVERY_HOURS
    return esake._round_page(championship, series, download, max_age_hours=max_age)


def greek_fixtures(conn, season_name, download=True, now=None):
    """Fixtures of one Greek league season (regular season rounds). Returns (saved, skipped notes)."""
    season_id = _season_id(conn, esake.COMPETITION["source_competition_id"], season_name)
    if season_id is None or season_name not in esake.CHAMPIONSHIPS:
        return 0, [f"no Greek league {season_name} season in the database yet"]
    championship = esake.CHAMPIONSHIPS[season_name]
    now = now or datetime.now(timezone.utc)
    loaded = _loaded(conn, esake.SOURCE)
    rows, notes = [], []
    cursor = conn.cursor()
    for series in range(1, MAX_ROUNDS + 1):
        games = esake.program_games(_greek_round_page(championship, series, season_name, now, download), season_name)
        if not games:
            break  # past the last round
        for game in games:
            if game["idgame"] in loaded:
                continue
            unknown = [t for t in (game["home_id"], game["away_id"]) if t not in esake.TEAMS]
            if unknown or not game["start_time"]:
                notes.append(f"{game['idgame']}: " + (f"unknown esake team(s) {unknown}: add to esake.TEAMS"
                                                      if unknown else "no start time"))
                continue
            team_ids = [_find_or_create_named_row(cursor, "teams", esake.TEAMS[t][0], esake.SOURCE, t)
                        for t in (game["home_id"], game["away_id"])]
            rows.append({
                "source_game_id": game["idgame"],
                "start_time": game["start_time"],
                "home_team_id": team_ids[0],
                "away_team_id": team_ids[1],
                "round_number": game["round_number"] or series,
                "phase": "regular_season",
                "venue": game["venue"],
                "time_confirmed": game["time_confirmed"],
            })
    _replace(conn, season_id, esake.SOURCE, rows)
    return len(rows), notes


def update_fixtures(season_start, season_name, download=True):
    """All three leagues' fixtures for the season. Returns {league: (saved, notes)}."""
    conn = get_connection()
    try:
        return {
            "EuroLeague": euroleague_fixtures(conn, "E", season_start, download),
            "EuroCup": euroleague_fixtures(conn, "U", season_start, download),
            "Greek league": greek_fixtures(conn, season_name, download),
        }
    finally:
        conn.close()


def main():
    from ingestion.daily_update import current_season

    parser = argparse.ArgumentParser(description="Save this season's scheduled games for the scores calendar.")
    parser.parse_args()
    season_start, season_name = current_season()
    for league, (saved, notes) in update_fixtures(season_start, season_name).items():
        print(f"{league}: {saved} fixture(s)")
        for note in notes:
            print(f"  note: {note}")


if __name__ == "__main__":
    main()
