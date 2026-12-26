"""Build a compact, read-only copy of the database for the public site.

The full database (written by the loaders, on the PC) repeats words such as 'defensive_rebounds'
in millions of rows and in their indexes. The compact copy keeps each word once and a small number
in its place:

    game_stats  -> box_stats  + stat_names + stat_periods
    pbp_events  -> plays      + play_types

and has views named game_stats and pbp_events that put the words back, so every query in
analysis/, api/ and agent/ runs unchanged on either file. All other tables are copied as they are.

Left out: columns no query reads (DROPPED), and the indexes that only the loaders use. Every
question picks its games first, so both tables are kept in game order.

Views can't be written to: never point a loader at a compact file (create_tables() would fail).

    python -m database.compact SOURCE TARGET
"""
import argparse
import os
import sqlite3
import time
from pathlib import Path

# The two tables' columns as the views show them, and the ones left out. A column the builder doesn't
# know stops it, so a new one is never lost in silence.
KEPT = {
    "game_stats": {"game_id", "entity_type", "team_id", "player_id", "stat_name", "stat_value", "period"},
    "pbp_events": {"game_id", "sequence", "period", "elapsed", "team_id", "player_id", "play_type", "score_home",
                   "score_away", "home_points", "away_points", "clutch", "home_stint_id", "away_stint_id"},
}
DROPPED = {
    "game_stats": {"id", "raw_value", "unit"},
    "pbp_events": {"id", "play_number", "info"},
}
# Tables rebuilt here instead of copied; stint_players is the same table without its second copy of the rows.
REBUILT = ("game_stats", "pbp_events", "stint_players")

SCHEMA = """
CREATE TABLE stat_names (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE stat_periods (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE play_types (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE box_stats (  -- player_id 0: the team's own line (NULL in the full table)
    game_id INTEGER NOT NULL, player_id INTEGER NOT NULL, team_id INTEGER NOT NULL,
    stat_id INTEGER NOT NULL, period_id INTEGER NOT NULL, stat_value REAL,
    PRIMARY KEY (game_id, player_id, team_id, stat_id, period_id)
) WITHOUT ROWID;
CREATE TABLE plays (
    game_id INTEGER NOT NULL, sequence INTEGER NOT NULL, period INTEGER NOT NULL, elapsed INTEGER NOT NULL,
    team_id INTEGER, player_id INTEGER, play_type_id INTEGER NOT NULL,
    score_home INTEGER NOT NULL, score_away INTEGER NOT NULL,
    home_points INTEGER NOT NULL, away_points INTEGER NOT NULL, clutch INTEGER NOT NULL,
    home_stint_id INTEGER, away_stint_id INTEGER,
    PRIMARY KEY (game_id, sequence)
) WITHOUT ROWID;
CREATE TABLE stint_players (
    stint_id INTEGER NOT NULL REFERENCES stints(id) ON DELETE CASCADE,
    player_id INTEGER NOT NULL REFERENCES players(id),
    PRIMARY KEY (stint_id, player_id)
) WITHOUT ROWID;
"""
VIEWS = """
CREATE VIEW game_stats AS
    SELECT b.game_id, CASE WHEN b.player_id = 0 THEN 'team' ELSE 'player' END AS entity_type, b.team_id,
           b.player_id, n.name AS stat_name, b.stat_value, p.name AS period
    FROM box_stats b JOIN stat_names n ON n.id = b.stat_id JOIN stat_periods p ON p.id = b.period_id;
CREATE VIEW pbp_events AS
    SELECT e.game_id, e.sequence, e.period, e.elapsed, e.team_id, e.player_id, t.name AS play_type, e.score_home,
           e.score_away, e.home_points, e.away_points, e.clutch, e.home_stint_id, e.away_stint_id
    FROM plays e JOIN play_types t ON t.id = e.play_type_id;
"""


def _check_columns(connection):
    for table, kept in KEPT.items():
        columns = {row[1] for row in connection.execute(f"PRAGMA full.table_info({table})")}
        if columns != kept | DROPPED[table]:
            raise ValueError(f"{table}'s columns changed ({sorted(columns ^ (kept | DROPPED[table]))}): "
                             "update database/compact.py.")


def build_compact(source, target):
    """Write the compact copy of `source` to `target` (replacing it); returns its size in bytes.

    The source is opened read-only. The file appears under its name only once it is complete and checked.
    """
    target = Path(target)
    if target.resolve() == Path(source).resolve():
        raise ValueError("The compact copy needs a file of its own.")
    partial = target.with_name(target.name + ".partial")
    partial.unlink(missing_ok=True)
    connection = sqlite3.connect(f"file:{partial.as_posix()}", uri=True, isolation_level=None)
    try:
        connection.execute("PRAGMA journal_mode = OFF")  # a new file: if this fails, it is thrown away
        connection.execute("PRAGMA synchronous = OFF")
        connection.execute("ATTACH ? AS full", (f"file:{Path(source).resolve().as_posix()}?mode=ro",))
        _check_columns(connection)
        connection.execute("BEGIN")
        objects = connection.execute(
            "SELECT type, name, tbl_name, sql FROM full.sqlite_master WHERE sql IS NOT NULL").fetchall()
        copied = [(name, sql) for kind, name, _, sql in objects
                  if kind == "table" and name not in REBUILT and not name.startswith("sqlite_")]
        for name, sql in copied:
            connection.execute(sql)
            connection.execute(f'INSERT INTO main."{name}" SELECT * FROM full."{name}"')
        for statement in SCHEMA.split(";\n"):
            if statement.strip():
                connection.execute(statement)
        connection.execute("INSERT INTO stat_names (name) SELECT DISTINCT stat_name FROM full.game_stats ORDER BY 1")
        connection.execute("INSERT INTO stat_periods (name) SELECT DISTINCT period FROM full.game_stats ORDER BY 1")
        connection.execute("INSERT INTO play_types (name) SELECT DISTINCT play_type FROM full.pbp_events ORDER BY 1")
        connection.execute("""
            INSERT INTO box_stats SELECT s.game_id, COALESCE(s.player_id, 0), s.team_id, n.id, p.id, s.stat_value
            FROM full.game_stats s JOIN stat_names n ON n.name = s.stat_name JOIN stat_periods p ON p.name = s.period
            ORDER BY 1, 2, 3, 4, 5""")
        connection.execute("""
            INSERT INTO plays SELECT e.game_id, e.sequence, e.period, e.elapsed, e.team_id, e.player_id, t.id,
                e.score_home, e.score_away, e.home_points, e.away_points, e.clutch, e.home_stint_id, e.away_stint_id
            FROM full.pbp_events e JOIN play_types t ON t.name = e.play_type ORDER BY 1, 2""")
        connection.execute("INSERT INTO stint_players SELECT stint_id, player_id FROM full.stint_players ORDER BY 1, 2")
        for kind, _, table, sql in objects:
            if kind == "index" and table not in REBUILT:
                connection.execute(sql)
        for statement in VIEWS.split(";\n"):
            if statement.strip():
                connection.execute(statement)
        for table, compact in (("game_stats", "box_stats"), ("pbp_events", "plays"),
                               ("stint_players", "stint_players"), *((name, name) for name, _ in copied)):
            full, kept = (connection.execute(f'SELECT COUNT(*) FROM {schema}."{name}"').fetchone()[0]
                          for schema, name in (("full", table), ("main", compact)))
            if full != kept:
                raise RuntimeError(f"{table}: {full} rows, but {kept} in the compact copy.")
        connection.execute("COMMIT")
        connection.execute("DETACH full")
        connection.execute("PRAGMA analysis_limit = 2000")
        connection.execute("ANALYZE")  # table statistics, so SQLite reads each query's tables in a good order
        connection.close()
        os.replace(partial, target)
    finally:
        connection.close()
        partial.unlink(missing_ok=True)
    return target.stat().st_size


def main():
    parser = argparse.ArgumentParser(description="Build a compact, read-only copy of the database.")
    parser.add_argument("source")
    parser.add_argument("target")
    args = parser.parse_args()
    start = time.time()
    size = build_compact(args.source, args.target)
    print(f"{args.target}: {size / 1e6:.0f} MB (from {Path(args.source).stat().st_size / 1e6:.0f} MB) "
          f"in {time.time() - start:.0f} s")


if __name__ == "__main__":
    main()
