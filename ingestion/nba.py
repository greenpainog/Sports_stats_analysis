"""NBA box scores, schedule and player bios, from SportsDataverse's open files on GitHub.

    python -m ingestion.nba                      # this season and the two before, into data/nba.db
    python -m ingestion.nba --seasons 2026-27    # one season
    python -m ingestion.nba --reload             # save every game again, not only the new ones

The files are release assets of github.com/sportsdataverse/sportsdataverse-data, rebuilt about once a day:
"Data: SportsDataverse (sportsdataverse.org), CC BY 4.0". They start from ESPN's data, whose own terms
still apply (their DATA-USE.md). The user decided on 2026-12-31 to show the NBA on the public site too, with the
credit on its page. It lives in a database of its own, uploaded next to the main one (ingestion/azure_upload.py):
NBA players must not turn up in European rankings or name searches.

What differs from a Euroleague game:
- 48 minutes, so a team plays 240 player-minutes (+25 per overtime); minutes come rounded to whole ones.
- No PIR, fouls received or blocks against. 'efficiency' is the NBA's own sum (see efficiency()).
- The NBA Cup final counts for nobody's record: its phase is 'cup_final', not 'regular_season'.
- All-Star games are left out (their sides are not NBA teams).
"""
import argparse
import csv
import logging
import os
import re
import time
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import database.db as db
from analysis.nba import TEAMS
from database.aliases import save_aliases
from database.repositories import _find_or_create_named_row, save_game_bundle
from database.schema import create_tables
from ingestion.daily_update import current_season
from ingestion.fixtures import _loaded, _replace, _season_id

log = logging.getLogger(__name__)

SOURCE = "sportsdataverse"
COMPETITION = {"name": "NBA", "country": "USA", "gender": "men", "source_competition_id": "NBA"}
MAIN_DATABASE = db.PROJECT_ROOT / "data" / "sports_analytics.db"
RAW_DIR = db.PROJECT_ROOT / "data" / "raw" / "nba"
RELEASES = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download"
FILES = {  # kind -> (release, file name)
    "schedule": ("espn_nba_schedules", "nba_schedule_{year}.csv"),
    "teams": ("espn_nba_team_boxscores", "team_box_{year}.csv"),
    "players": ("espn_nba_player_boxscores", "player_box_{year}.csv"),
    "bios": ("espn_nba_player_core", "player_core_{year}.csv"),
}
ROTATIONS = {"rotations": ("nba_stats_game_rotations", "game_rotations_{year}.csv")}  # ingestion/nba_play_by_play.py
REFRESH_HOURS = 20       # this season's files change daily; a finished season's are fetched once
RELOAD_DAYS = 3          # games this recent are saved again: box scores get corrected in the days after
SEASONS_LOADED = 3
TEAM_MINUTES = 240       # five players for 48 minutes
OVERTIME_MINUTES = 25
PHASES = {"2": "regular_season", "3": "playoffs", "5": "play_in"}
CUP_FINAL = "cup_final"

# TEAMS (analysis/nba.py) is also the list of real teams: All-Star sides aren't in it.

# Our stat name -> the files' column. Two-pointers and efficiency are worked out from these.
SHARED = {
    "assists": "assists", "steals": "steals", "blocks": "blocks", "fouls_committed": "fouls",
    "offensive_rebounds": "offensive_rebounds", "defensive_rebounds": "defensive_rebounds",
    "fg3_made": "three_point_field_goals_made", "fg3_attempted": "three_point_field_goals_attempted",
    "ft_made": "free_throws_made", "ft_attempted": "free_throws_attempted",
}
PLAYER_STATS = {**SHARED, "points": "points", "total_rebounds": "rebounds", "turnovers": "turnovers",
                "plus_minus": "plus_minus"}
TEAM_STATS = {**SHARED, "points": "team_score", "total_rebounds": "total_rebounds",
              "turnovers": "total_turnovers",  # with the team's own (24 seconds, 8 seconds), as in Europe
              "fastbreak_points": "fast_break_points", "paint_points": "points_in_paint"}


def season_label(year):
    """2027 -> '2026-27' (the files are named after the year a season ends)."""
    return f"{year - 1}-{year % 100:02d}"


def season_year(label):
    start = int(label[:4])
    if label != f"{start}-{(start + 1) % 100:02d}":
        raise ValueError(f"'{label}' is not a season: write it like 2026-27.")
    return start + 1


def number(text):
    """A float, or None for an empty cell."""
    return float(text) if text not in ("", "NA", None) else None


def is_true(text):
    return text.strip().lower() == "true"


def utc_time(text):
    """The files' times ('2026-06-14T00:30Z', '2026-06-13T20:30:00-0400') as our '...:00Z'."""
    return datetime.fromisoformat(text).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_file(kind, year, current, download=True):
    """The path of a season's file, downloaded when it is missing or (this season's) a day old."""
    release, name = {**FILES, **ROTATIONS}[kind]
    path = RAW_DIR / name.format(year=year)
    fresh = path.exists() and (not current or time.time() - path.stat().st_mtime < REFRESH_HOURS * 3600)
    if fresh or not download:
        if not path.exists():
            raise FileNotFoundError(f"{path} is missing: run without --no-download.")
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    request = urllib.request.Request(f"{RELEASES}/{release}/{path.name}", headers={"User-Agent": "python-urllib"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response, open(partial, "wb") as file:
            while chunk := response.read(1 << 20):
                file.write(chunk)
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)
    time.sleep(1)
    return path


def read_rows(path):
    with open(path, encoding="utf-8", newline="") as file:
        yield from csv.DictReader(file)


def efficiency(stats):
    """The NBA's EFF: what a player added minus missed shots, missed free throws and turnovers."""
    good = ("points", "total_rebounds", "assists", "steals", "blocks", "fg2_made", "fg3_made", "ft_made")
    bad = ("fg2_attempted", "fg3_attempted", "ft_attempted", "turnovers")
    if any(stats.get(name) is None for name in (*good, *bad)):
        return None
    return sum(stats[name] for name in good) - sum(stats[name] for name in bad)


def box_line(row, columns):
    """{our stat name: value} of one player or team, without the empty ones."""
    stats = {name: number(row[column]) for name, column in columns.items()}
    made, attempted = number(row["field_goals_made"]), number(row["field_goals_attempted"])
    if None not in (made, attempted, stats["fg3_made"], stats["fg3_attempted"]):
        stats["fg2_made"] = made - stats["fg3_made"]
        stats["fg2_attempted"] = attempted - stats["fg3_attempted"]
    if stats["turnovers"] is None:  # the total is missing: the players' turnovers
        stats["turnovers"] = number(row["turnovers"])
    stats["efficiency"] = efficiency(stats)
    return {name: value for name, value in stats.items() if value is not None}


def phase_of(game):
    return CUP_FINAL if game["type_abbreviation"] == "CC" else PHASES[game["season_type"]]


# How people call a team besides its city, nickname and abbreviation.
NICKNAMES = {
    "Cavaliers": ["Cavs"], "Mavericks": ["Mavs"], "Timberwolves": ["Wolves"], "76ers": ["Sixers", "Philly"],
    "Trail Blazers": ["Blazers"], "Warriors": ["GSW", "Dubs"], "Knicks": ["NYK"], "Spurs": ["SAS"],
    "Pelicans": ["NOP", "Pels"], "Clippers": ["LA Clippers", "Los Angeles Clippers", "Clips"], "Lakers": ["LA Lakers"],
    "Grizzlies": ["Grizz"], "Jazz": ["UTA"], "Wizards": ["WAS"],
}


PLAYER_NICKNAMES = {
    "Shai Gilgeous-Alexander": ["SGA"], "Kevin Durant": ["KD"], "Stephen Curry": ["Steph", "Steph Curry"],
    "Victor Wembanyama": ["Wemby"], "Anthony Davis": ["AD"], "Karl-Anthony Towns": ["KAT"],
    "Giannis Antetokounmpo": ["Greek Freak"], "Kentavious Caldwell-Pope": ["KCP"],
    "Nickeil Alexander-Walker": ["NAW"], "Anthony Edwards": ["Ant", "Ant-Man"], "LaMelo Ball": ["Melo Ball"],
}


def save_player_nicknames(conn):
    with conn:
        for name, nicknames in PLAYER_NICKNAMES.items():
            for (player_id,) in conn.execute("SELECT id FROM players WHERE name = ?", (name,)).fetchall():
                save_aliases(conn.cursor(), "player", player_id, nicknames)


def team_item(game, side):
    city, nickname = game[f"{side}_location"], game[f"{side}_name"]
    aliases = [nickname, game[f"{side}_abbreviation"], *NICKNAMES.get(nickname, [])]
    if city not in ("LA", "Los Angeles"):  # two teams
        aliases.append(city)
    return {"name": game[f"{side}_display_name"], "source_team_id": game[f"{side}_id"], "aliases": aliases}


def build_bundle(game, team_rows, player_rows, season):
    """One finished game for save_game_bundle(). Returns (bundle, notes)."""
    side_of = {game["home_id"]: "home", game["away_id"]: "away"}
    notes, stats, appearances = [], [], []
    points = dict.fromkeys(("home", "away"), 0)
    for row in player_rows:
        minutes = number(row["minutes"])
        if is_true(row["did_not_play"]) or minutes is None and row["athlete_id"]:
            continue  # on the bench: no minutes at all (0 minutes is a few seconds on court)
        side = side_of[row["team_id"]]
        if not row["athlete_id"]:
            notes.append(f"{season} game {game['game_id']}: a {game[f'{side}_display_name']} player has no name "
                         "or stats in the source")
            continue
        player = {"name": row["athlete_display_name"], "source_player_id": str(int(float(row["athlete_id"])))}
        line = box_line(row, PLAYER_STATS)
        points[side] += line.get("points", 0)
        appearances.append({"team": side, "player": player, "started": int(is_true(row["starter"]))})
        stats += [{"entity_type": "player", "team": side, "player": player, "stat_name": name, "stat_value": value}
                  for name, value in line.items()]
        stats.append({"entity_type": "player", "team": side, "player": player, "stat_name": "minutes",
                      "stat_value": minutes, "unit": "min"})
    score = {side: int(float(game[f"{side}_score"])) for side in points}
    overtimes = max(int(float(game["status_period"])) - 4, 0)
    for row in team_rows:
        side = side_of[row["team_id"]]
        line = box_line(row, TEAM_STATS)
        if line["points"] != score[side]:
            raise ValueError(f"game {game['game_id']}: the box score says {line['points']:.0f} points, "
                             f"the schedule {score[side]}")
        if points[side] != score[side]:
            notes.append(f"{season} game {game['game_id']}: the {game[f'{side}_display_name']} players add up to "
                         f"{points[side]:.0f} of {score[side]} points")
        stats += [{"entity_type": "team", "team": side, "stat_name": name, "stat_value": value}
                  for name, value in line.items()]
        stats.append({"entity_type": "team", "team": side, "stat_name": "minutes", "unit": "min",
                      "stat_value": TEAM_MINUTES + OVERTIME_MINUTES * overtimes})
        stats += [{"entity_type": "team", "team": side, "stat_name": "points", "stat_value": value, "period": period}
                  for period, value in quarter_points(game.get(f"{side}_linescores"), score[side]).items()]
    return {
        "source": SOURCE, "source_game_id": game["game_id"], "competition": COMPETITION, "season": season,
        "start_time": utc_time(game["date"]), "status": "finished",
        "home_team": team_item(game, "home"), "away_team": team_item(game, "away"),
        "home_score": score["home"], "away_score": score["away"],
        "phase": phase_of(game), "is_neutral_venue": is_true(game["neutral_site"]),
        "appearances": appearances, "stats": stats,
    }, notes


def quarter_points(text, score):
    """{'q1': 36, ..., 'ot': 10} from the schedule's score by period, every overtime together.

    Empty when it is missing or doesn't add up to the final score."""
    found = {}
    for cell in re.findall(r"\{[^}]*\}", text or ""):
        period, points = (re.search(rf"'{name}': ([\d.]+)", cell) for name in ("period", "value"))
        if not period or not points:
            return {}
        number_ = int(float(period[1]))
        name = f"q{number_}" if number_ <= 4 else "ot"
        found[name] = found.get(name, 0) + int(float(points[1]))
    return found if sum(found.values()) == score else {}


def rows_by_game(path, wanted):
    games = defaultdict(list)
    for row in read_rows(path):
        if row["game_id"] in wanted:
            games[row["game_id"]].append(row)
    return games


def save_fixtures(conn, games, season):
    """The games still to come, for the calendar. Games already loaded are left out."""
    season_id = _season_id(conn, COMPETITION["source_competition_id"], season)
    if season_id is None:
        return 0
    loaded, cursor = _loaded(conn, SOURCE), conn.cursor()
    rows = [{
        "source_game_id": game["game_id"], "start_time": utc_time(game["date"]),
        "home_team_id": _find_or_create_named_row(cursor, "teams", game["home_display_name"], SOURCE, game["home_id"]),
        "away_team_id": _find_or_create_named_row(cursor, "teams", game["away_display_name"], SOURCE, game["away_id"]),
        "round_number": None, "phase": phase_of(game), "venue": game["venue_full_name"] or None,
        "time_confirmed": is_true(game["time_valid"]),
    } for game in games if game["status_type_name"] == "STATUS_SCHEDULED" and game["game_id"] not in loaded]
    _replace(conn, season_id, SOURCE, rows)
    return len(rows)


def save_logos(conn, games):
    """Every team's logo address (shown on the owner's PC only, like the other leagues')."""
    logos = {game[f"{side}_id"]: game[f"{side}_logo"] for game in games for side in ("home", "away")}
    conn.executemany("UPDATE teams SET logo_url = ? WHERE source = ? AND source_team_id = ?",
                     [(logo, SOURCE, team_id) for team_id, logo in logos.items() if logo])


def save_bios(conn, path):
    """Position, shirt, size, photo address and birth of the players we have. Returns how many were filled."""
    filled = 0
    for row in read_rows(path):
        inches, pounds, jersey = number(row["height"]), number(row["weight"]), number(row["jersey"])
        bio = {
            "position": row["position_name"] or None,
            "jersey": None if jersey is None else f"{jersey:.0f}",
            "height_cm": round(inches * 2.54) if inches else None,
            "weight_kg": round(pounds * 0.45359237) if pounds else None,
            "birth_date": row["date_of_birth"][:10] or None,
            "birth_country": row["birth_country"] or None,
            "photo_url": row["headshot_href"] or None,
        }
        bio = {column: value for column, value in bio.items() if value is not None}
        if bio:
            filled += conn.execute(
                f"UPDATE players SET {', '.join(f'{column} = ?' for column in bio)} "
                "WHERE source = ? AND source_player_id = ?", (*bio.values(), SOURCE, row["athlete_id"])).rowcount
    conn.commit()
    return filled


def load_season(conn, year, current=False, download=True, reload=False, now=None):
    """Load one season's new games, fixtures and bios. Returns (games saved, fixtures, notes)."""
    season = season_label(year)
    paths = {kind: fetch_file(kind, year, current, download) for kind in FILES}
    schedule = [game for game in read_rows(paths["schedule"])
                if game["home_id"] in TEAMS and game["away_id"] in TEAMS]
    recent = ((now or datetime.now(timezone.utc)) - timedelta(days=RELOAD_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    loaded = set() if reload else _loaded(conn, SOURCE)
    games = {game["game_id"]: game for game in schedule if game["status_type_name"] == "STATUS_FINAL"
             and (game["game_id"] not in loaded or utc_time(game["date"]) >= recent)}
    team_rows, player_rows = (rows_by_game(paths[kind], games) for kind in ("teams", "players"))
    saved, notes = 0, []
    for game_id, game in sorted(games.items(), key=lambda item: utc_time(item[1]["date"])):
        if len(team_rows[game_id]) != 2 or not player_rows[game_id]:
            notes.append(f"{season} game {game_id}: no box score in the files yet")
            continue
        try:
            bundle, game_notes = build_bundle(game, team_rows[game_id], player_rows[game_id], season)
        except ValueError as exc:
            notes.append(f"{season} {exc}: not saved")
            continue
        save_game_bundle(bundle, conn)
        notes += game_notes
        saved += 1
    conn.commit()
    fixtures = save_fixtures(conn, schedule, season)
    save_logos(conn, schedule)
    save_bios(conn, paths["bios"])
    save_player_nicknames(conn)
    return saved, fixtures, notes


def use_database(path):
    """Point this process at the NBA's own database, creating it if needed. Never the main one.

    A new file numbers its games, teams and players from db.NBA_FIRST_ID, so they never clash with the main
    database's."""
    if Path(path).resolve() == MAIN_DATABASE.resolve():
        raise ValueError("The NBA can't go into the main database: the daily job puts that one online.")
    db.DATABASE_FILE = str(path)
    create_tables()
    conn = db.get_connection()
    with conn:
        for table in ("games", "teams", "players"):
            if conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is None:
                conn.execute("DELETE FROM sqlite_sequence WHERE name = ?", (table,))
                conn.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (table, db.NBA_FIRST_ID - 1))
    conn.close()


def main():
    parser = argparse.ArgumentParser(description="Load the NBA into a database of its own.")
    parser.add_argument("--seasons", nargs="+", help="e.g. 2026-27 (default: this season and the two before)")
    parser.add_argument("--database", default=db.NBA_DATABASE_FILE)
    parser.add_argument("--reload", action="store_true", help="save games that are already loaded again")
    parser.add_argument("--no-download", action="store_true", help="use the saved files only")
    args = parser.parse_args()
    this_year = season_year(current_season()[1])
    years = (sorted(season_year(label) for label in args.seasons) if args.seasons
             else range(this_year - SEASONS_LOADED + 1, this_year + 1))
    use_database(args.database)
    conn = db.get_connection()
    try:
        for year in years:
            start = time.time()
            saved, fixtures, notes = load_season(conn, year, year == this_year, not args.no_download, args.reload)
            print(f"NBA {season_label(year)}: {saved} game(s) saved, {fixtures} to come "
                  f"({time.time() - start:.0f} s)", flush=True)
            for note in notes:
                print(f"  note: {note}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
