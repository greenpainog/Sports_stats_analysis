"""Links to team logos and player photos: the address only, the browser loads the picture.

For the frontend's local use only; they come out before any public release
(the frontend shows them only when VITE_SHOW_IMAGES is on). No picture is ever
downloaded: the robots.txt of both Euroleague image servers
(media-cdn.incrowdsports.com, media-cdn.cortextech.io) disallows all scripted
access, so we keep the address and the user's own browser shows the picture.

Where the addresses come from:
- Euroleague/EuroCup club crests: the saved season game lists
  (games_E2026.json), `local/road.club.images.crest`.
- Euroleague/EuroCup player headshots: each season's people list
  (/v2/competitions/E/seasons/E2026/people, 500 people a page), `images.headshot`,
  saved under data/raw/euroleague/ like every other response.
- Greek league team logos and player photos: the saved esake game pages
  (/dat/esaketeam/<id>/..., and /dat/esakeplayer/<id>/... in the "best players"
  boxes, so only players who were once among a game's best have one).

A newer season's picture replaces an older one. A Greek club or player linked to
a Euroleague row (source_links) is that row: it keeps its Euroleague picture and
gets the esake one only when it has none.

    python -m ingestion.images              # from saved files only
    python -m ingestion.images --download   # fetch the people lists that aren't saved yet
"""
import argparse
import re

from database import db
from database.schema import create_tables
from ingestion import esake, euroleague

PEOPLE_URL = "https://api-live.euroleague.net/v2/competitions/{competition}/seasons/{competition}{season}/people"
PEOPLE_PAGE = 500
PEOPLE_MAX_AGE_HOURS = 7 * 24  # the current season's rosters change, but slowly
PLAYER = "J"  # people[].type for players (the others are coaches and staff)
ESAKE_SITE = "https://www.esake.gr"
_ESAKE_TEAM = re.compile(r"/dat/esaketeam/(\w+)/(photo_new_\w+\.\w+)")
_ESAKE_PLAYER = re.compile(r"/dat/esakeplayer/(\w+)/(photo_new_\w+\.\w+)")


def people(competition, season, download=True, max_age_hours=None):
    """Every person of a season's clubs (players, coaches, staff), all pages."""
    found, offset = [], 0
    while True:
        suffix = f"_offset{offset}" if offset else ""
        page = euroleague._cached_get(
            euroleague.RAW_DIR / f"people_{competition}{season}{suffix}.json",
            PEOPLE_URL.format(competition=competition, season=season),
            params={"offset": offset, "limit": PEOPLE_PAGE}, download=download, max_age_hours=max_age_hours)
        items = page.get("data") or []
        found += items
        offset += len(items)
        if not items or offset >= (page.get("total") or 0):
            return found


def euroleague_crests(competition, season):
    """{club code: crest address} from a saved season game list ({} if it isn't saved)."""
    try:
        games = euroleague.fetch_season_games(competition, season, download=False)
    except euroleague.NotCached:
        return {}
    crests = {}
    for game in games.values():
        for side in ("local", "road"):
            club = (game.get(side) or {}).get("club") or {}
            crest = (club.get("images") or {}).get("crest")
            if club.get("code") and crest:
                crests[club["code"]] = crest
    return crests


def euroleague_headshots(competition, season, download=False, max_age_hours=None):
    """{our player code ('P015557'): headshot address} from a season's people list."""
    try:
        found = people(competition, season, download=download, max_age_hours=max_age_hours)
    except euroleague.NotCached:
        return {}
    headshots = {}
    for person in found:
        images = person.get("images") or {}
        picture = images.get("headshot") or images.get("action")
        code = (person.get("person") or {}).get("code")
        if person.get("type") == PLAYER and code and picture:
            headshots[euroleague._player_code(f"P{code.zfill(6)}")] = picture
    return headshots


def esake_pictures(raw_dir=None):
    """({esake team id: logo address}, {esake player id: photo address}) from the saved game pages.

    Pages are read oldest file first, so a newer picture replaces an older one.
    """
    raw_dir = raw_dir or esake.RAW_DIR
    teams, players = {}, {}
    for path in sorted(raw_dir.glob("game_*_mode3.html"), key=lambda p: p.stat().st_mtime):
        html = path.read_text(encoding="utf-8")
        for found, pattern, kind in ((teams, _ESAKE_TEAM, "esaketeam"), (players, _ESAKE_PLAYER, "esakeplayer")):
            for entity_id, file_name in pattern.findall(html):
                found[entity_id] = f"{ESAKE_SITE}/dat/{kind}/{entity_id}/{file_name}"
    return teams, players


def _row_ids(conn, kind, source):
    """{source id: our row id} for one source's teams or players, linked rows included."""
    table = f"{kind}s"
    ids = dict(conn.execute(f"SELECT source_{kind}_id, id FROM {table} WHERE source = ?", (source,)).fetchall())
    ids.update(conn.execute("SELECT source_id, entity_id FROM source_links WHERE kind = ? AND source = ?",
                            (kind, source)).fetchall())
    return ids


def _seasons(conn):
    """[(competition code, season start year)] of the loaded Euroleague/EuroCup seasons, oldest first."""
    rows = conn.execute(
        """SELECT DISTINCT c.source_competition_id, s.name FROM games g
           JOIN seasons s ON s.id = g.season_id JOIN competitions c ON c.id = s.competition_id
           WHERE g.source = ? ORDER BY s.name""", (euroleague.SOURCE,)).fetchall()
    return [(code, int(name[:4])) for code, name in rows]


def fill_pictures(conn, download=False, refresh_season=None):
    """Set teams.logo_url and players.photo_url from the sources above; returns (teams, players) set.

    download=True fetches people lists that aren't saved yet; refresh_season (a
    start year, e.g. 2026) also fetches that season's lists again when they are
    over a week old (the daily update passes the current season).
    """
    team_pictures, player_pictures = {}, {}  # our row id -> address

    euroleague_teams = _row_ids(conn, "team", euroleague.SOURCE)
    euroleague_players = _row_ids(conn, "player", euroleague.SOURCE)
    for competition, season in _seasons(conn):
        for code, crest in euroleague_crests(competition, season).items():
            if code in euroleague_teams:
                team_pictures[euroleague_teams[code]] = crest
        max_age = PEOPLE_MAX_AGE_HOURS if season == refresh_season else None
        for code, headshot in euroleague_headshots(competition, season, download, max_age).items():
            if code in euroleague_players:
                player_pictures[euroleague_players[code]] = headshot

    esake_teams, esake_players = esake_pictures()
    for found, pictures, kind in ((esake_teams, team_pictures, "team"), (esake_players, player_pictures, "player")):
        rows = _row_ids(conn, kind, esake.SOURCE)
        for source_id, address in found.items():
            if source_id in rows:
                pictures.setdefault(rows[source_id], address)

    with conn:
        conn.executemany("UPDATE teams SET logo_url = ? WHERE id = ?",
                         [(address, row) for row, address in team_pictures.items()])
        conn.executemany("UPDATE players SET photo_url = ? WHERE id = ?",
                         [(address, row) for row, address in player_pictures.items()])
    return len(team_pictures), len(player_pictures)


def main():
    parser = argparse.ArgumentParser(description="Save links to team logos and player photos.")
    parser.add_argument("--download", action="store_true", help="fetch people lists that aren't saved yet")
    args = parser.parse_args()
    create_tables()
    conn = db.get_connection()
    try:
        teams, players = fill_pictures(conn, download=args.download)
        print(f"Logos for {teams} team(s), photos for {players} player(s).")
        for kind, column in (("teams", "logo_url"), ("players", "photo_url")):
            total, missing = conn.execute(
                f"SELECT COUNT(*), SUM({column} IS NULL) FROM {kind}").fetchone()
            print(f"  {kind}: {total - missing} of {total} have one")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
