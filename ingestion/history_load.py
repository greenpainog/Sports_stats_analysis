"""Load the downloaded older seasons (ingestion/history_download.py) into a copy of the database.

    python -m ingestion.history_load                      # everything, into data/sports_analytics.older-seasons.db
    python -m ingestion.history_load --only E2015 2012-13 # some seasons

Reads only data/raw/ (no requests) and never writes to the real database: the
copy is made from it on the first run and replaces it by hand, once checked.
A game that is already in the copy is skipped, so it can be stopped and started.

Greek pages from before about 2020 often miss a player or all the lines;
esake.box_state() decides what is kept of them (the final score always is).
"""
import argparse
import collections
import json
import sqlite3
import time
from pathlib import Path

from database import db
from database.repositories import merge_rows, save_game_bundle
from database.schema import create_tables
from ingestion import bios, esake, euroleague, match_players, shots
from ingestion.history_download import european_file, european_seasons, greek_seasons, round_codes

COPY = db.PROJECT_ROOT / "data" / "sports_analytics.older-seasons.db"
COMMIT_EVERY = 100  # games


def make_copy(path):
    """Copy the real database to `path` (a consistent copy even while it is in use)."""
    source, target = sqlite3.connect(db.DATABASE_FILE), sqlite3.connect(path)
    try:
        source.backup(target)
    finally:
        source.close()
        target.close()


def connect():
    conn = db.get_connection()
    # A copy that breaks can be made again, so don't wait for the disk after every write.
    conn.execute("PRAGMA synchronous = OFF")
    conn.execute("PRAGMA journal_mode = MEMORY")
    conn.execute("PRAGMA cache_size = -200000")  # 200 MB
    return conn


def _saved_ids(conn, source):
    return {row[0] for row in conn.execute("SELECT source_game_id FROM games WHERE source = ?", (source,))}


def _check_whole_game(competition, season, gamecode, game):
    """A few old box scores stop before the end: their points don't reach the final score."""
    box = euroleague.fetch_json("Boxscore", competition, season, gamecode, download=False)
    points = [side["totr"].get("Points") for side in box["Stats"]]
    score = [game["local"]["score"], game["road"]["score"]]
    if points != score:
        raise ValueError(f"the box score has {points}, the final score is {score}")


def load_european_season(conn, competition, season, report):
    schedule = euroleague.fetch_season_games(competition, season, download=False)
    saved = _saved_ids(conn, euroleague.SOURCE)
    for gamecode, game in sorted(schedule.items()):
        label = f"{competition}{season}-{gamecode}"
        if not game.get("played") or label in saved:
            continue
        try:
            _check_whole_game(competition, season, gamecode, game)
            game_id, note = euroleague.ingest_game(competition, season, gamecode, False, conn, game)
        except (euroleague.NotCached, ValueError, LookupError, TypeError) as exc:  # no box score, or not of the whole game
            try:
                save_game_bundle(euroleague.score_only_bundle(game, competition, season, gamecode), conn)
                report["score_only"].append((label, f"{type(exc).__name__}: {exc}"))
            except Exception as worse:  # keep going; reported at the end
                report["failed"].append((label, f"{type(worse).__name__}: {worse}"))
            continue
        report["saved"] += 1
        if note:
            report["notes"].append((label, note))
        home, away = game["local"]["club"]["code"], game["road"]["club"]["code"]
        try:
            conn.execute("SAVEPOINT extras")
            points = european_file("Points", competition, season, gamecode)
            if points.exists():
                shots.store_game_shots(conn, game_id, json.loads(points.read_text(encoding="utf-8"))["Rows"])
            plays = european_file("PlaybyPlay", competition, season, gamecode)
            if plays.exists():
                euroleague.store_game_play_by_play(
                    conn, game_id, json.loads(plays.read_text(encoding="utf-8")), home, away)
        except Exception as exc:  # the box score stays
            conn.execute("ROLLBACK TO extras")
            report["extras_failed"].append((label, f"{type(exc).__name__}: {exc}"))
        conn.execute("RELEASE extras")
        if report["saved"] % COMMIT_EVERY == 0:
            conn.commit()
    conn.commit()


def fold_reviewed_players(conn):
    """Greek-league players saved before their European seasons were: fold each into the
    European row of its reviewed link (esake.MANUAL_PLAYER_LINKS)."""
    folded = []
    rows = conn.execute("SELECT id, name, source_player_id FROM players WHERE source = ?", (esake.SOURCE,)).fetchall()
    for player_id, name, esake_id in rows:
        matches = conn.execute("SELECT id, name FROM players WHERE source = 'euroleague' AND source_player_id = ?",
                               (esake.MANUAL_PLAYER_LINKS.get(esake_id),)).fetchall()
        if len(matches) == 1:
            merge_rows(conn.cursor(), "player", player_id, matches[0][0], "manual")
            folded.append((name, esake_id, matches[0][1]))
    conn.commit()
    return folded


def fold_matched_players(conn):
    """Fold every Greek-league player into the European row match_players is sure about.
    Returns (folded, looks): looks are the pairs left for a person to judge. Two rows that
    appear in the same game are never one player (twins share a birth date and a club)."""
    links, looks = match_players.match(conn)
    folded = []
    for link in links:
        if conn.execute("""SELECT 1 FROM game_appearances a JOIN game_appearances b ON b.game_id = a.game_id
                           WHERE a.player_id = ? AND b.player_id = ?""",
                        (link["greek_id"], link["european_id"])).fetchone():
            looks.append(link)
            continue
        merge_rows(conn.cursor(), "player", link["greek_id"], link["european_id"], "matched")
        folded.append(link)
    conn.commit()
    return folded, looks


def fold_second_codes(conn):
    """A player saved under a code that PLAYER_CODE_FIXES has since tied to another: one row."""
    for old, new in euroleague.PLAYER_CODE_FIXES.items():
        rows = dict(conn.execute("SELECT source_player_id, id FROM players WHERE source = 'euroleague'"
                                 " AND source_player_id IN (?, ?)", (old, new)))
        if len(rows) == 2:
            merge_rows(conn.cursor(), "player", rows[old], rows[new], "manual")
    conn.commit()


def greek_games(season):
    """[(idgame, phase)] of a season's finished games, from the saved round pages."""
    championship, found = esake.CHAMPIONSHIPS[season], {}
    first = esake.round_path(championship, 1).read_text(encoding="utf-8")
    rounds = [code for _, code in round_codes(first)] or ["01"]
    pages = [(int(code), False) for code in rounds]
    pages += [(code, True) for code in esake.playoff_codes(championship, download=False)]
    for code, playoffs in pages:
        html = esake.round_path(championship, code, playoffs).read_text(encoding="utf-8")
        for game in esake.list_games(html, season):
            if game["score"] is not None and game["start_passed"]:
                found.setdefault(game["idgame"], "playoffs" if playoffs else "regular_season")
    return list(found.items())


def load_greek_season(conn, season, report):
    saved = _saved_ids(conn, esake.SOURCE)
    for idgame, phase in greek_games(season):
        if idgame in saved:
            continue
        try:
            game = esake.parse_game_page(esake.fetch_game_page(idgame, download=False), idgame, season, incomplete=True)
            bundle = esake.build_game_bundle(game, season, phase, incomplete=True)
            esake.link_players(conn, bundle, suggest=False, by_name=False)  # matched below, all at once
            esake._keep_known_spellings(conn, bundle)
            save_game_bundle(bundle, conn)
        except Exception as exc:  # keep going; reported at the end
            report["failed"].append((idgame, f"{type(exc).__name__}: {exc}"))
            continue
        report["saved"] += 1
        for box, score in ((game.home, game.home_score), (game.away, game.away_score)):
            report["boxes"][esake.box_state(box, score)] += 1
    conn.commit()


def new_report():
    return {"saved": 0, "failed": [], "notes": [], "extras_failed": [], "score_only": [],
            "boxes": collections.Counter()}


def main():
    parser = argparse.ArgumentParser(description="Load the downloaded older seasons into a copy of the database.")
    parser.add_argument("--database", type=Path, default=COPY, help=f"the copy (default {COPY.name})")
    parser.add_argument("--only", nargs="*", help="seasons to load: E2015, U2010, 2012-13 (default: all)")
    args = parser.parse_args()
    if args.database.resolve() == Path(db.DATABASE_FILE).resolve():
        parser.error("this is the real database; load into a copy")
    if not args.database.exists():
        make_copy(args.database)
        print(f"Copied the database to {args.database}", flush=True)
    db.DATABASE_FILE = str(args.database)
    create_tables()
    conn, reports = connect(), {}
    try:
        for competition, year in european_seasons():
            label = f"{competition}{year}"
            if args.only and label not in args.only:
                continue
            reports[label], start = new_report(), time.time()
            load_european_season(conn, competition, year, reports[label])
            print(f"{label}: {reports[label]['saved']} saved, {len(reports[label]['score_only'])} score only, "
                  f"{len(reports[label]['failed'])} failed, "
                  f"{time.time() - start:.0f} s", flush=True)
        esake.link_teams(conn)
        fold_second_codes(conn)
        reports["reviewed"] = fold_reviewed_players(conn)
        for season in greek_seasons():
            if args.only and season not in args.only:
                continue
            reports[season], start = new_report(), time.time()
            load_greek_season(conn, season, reports[season])
            print(f"{season}: {reports[season]['saved']} saved, {len(reports[season]['failed'])} failed, "
                  f"boxes {dict(reports[season]['boxes'])}, {time.time() - start:.0f} s", flush=True)
        reports["links"], reports["looks"] = fold_matched_players(conn)
        print(f"Greek league players linked to their European row: {len(reports['links'])}; "
              f"to look at: {len(reports['looks'])}", flush=True)
        bios.fill_bios(conn)
        conn.execute("PRAGMA analysis_limit = 2000")
        conn.execute("ANALYZE")  # table statistics, so SQLite picks the right index on a table this large
    finally:
        conn.commit()
        conn.close()
        report_file = db.PROJECT_ROOT / "data" / "logs" / "history_load.json"
        report_file.write_text(json.dumps(reports, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Details in {report_file}")


if __name__ == "__main__":
    main()
