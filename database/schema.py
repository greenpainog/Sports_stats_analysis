"""Database schema for current and legacy basketball data.

The original ``matches`` and ``team_match_stats`` tables are kept in place so
existing CSV/database analysis continues to work. New collection code should
use the competition-aware tables below.
"""

from database.db import get_connection

# Columns added to `games` after the table was first created. CREATE TABLE IF
# NOT EXISTS never changes an existing table, so older databases get these
# through ALTER TABLE in create_tables().
#   phase: 'regular_season', 'second_round' (Top 16 and other second group stages),
#     'play_in', 'playoffs' or 'final_four'
#   is_neutral_venue: 1 when neither team is at home (e.g. Final Four)
#   group_name: the regular-season group for standings ('A', 'B', ... in the
#     EuroCup; 'Regular Season' in the Euroleague; NULL for the Greek league)
GAMES_ADDED_COLUMNS = {
    "round_number": "INTEGER",
    "phase": "TEXT",
    "is_neutral_venue": "INTEGER",
    "group_name": "TEXT",
}


PBP_EVENTS_ADDED_COLUMNS = {
    "home_points": "INTEGER NOT NULL DEFAULT 0",
    "away_points": "INTEGER NOT NULL DEFAULT 0",
    "clutch": "INTEGER NOT NULL DEFAULT 0",
    "home_stint_id": "INTEGER REFERENCES stints(id)",
    "away_stint_id": "INTEGER REFERENCES stints(id)",
}


# Added later: each team's estimated possessions during the stint, counted from
# the events (ingestion/euroleague.update_stint_possessions). The stint's own
# team, and its opponent; NULL until computed.
STINTS_ADDED_COLUMNS = {
    "own_possessions": "REAL",
    "opponent_possessions": "REAL",
}


# Links to pictures (ingestion/images.py): the address only, never the picture.
# The frontend shows them only when VITE_SHOW_IMAGES is on; they are for local
# use and come out before any public release.
TEAMS_ADDED_COLUMNS = {"logo_url": "TEXT"}
PLAYERS_ADDED_COLUMNS = {
    "photo_url": "TEXT",
    # Bio, from the Euroleague people lists (ingestion/bios.py); empty for Greek-only players.
    "position": "TEXT", "jersey": "TEXT", "height_cm": "INTEGER", "weight_kg": "INTEGER",
    "birth_date": "TEXT", "birth_country": "TEXT",
    # The club he is registered with, from the same lists (ingestion/bios.fill_clubs): his newest active
    # entry, and the day it started. It is his team when it started after his latest game (a player who
    # moved but hasn't played for his new club yet); empty for Greek-only players.
    "club_team_id": "INTEGER", "club_since": "TEXT",
}


# Who is injured, from an injury report the user sent from Basketnews (the
# "Send to GreenStats" bookmark, analysis/injuries.py). One row per player, in
# every league he plays in; a new report replaces the rows of each team it
# mentions. status: 'out', 'doubtful', 'questionable', 'probable', 'available'
# or 'listed' (on the report, no status word found). note: the report's line.
# source: who wrote it ('basketnews'); source_url: the article. reported_at: ISO UTC.
INJURIES_TABLE_SQL = """
    CREATE TABLE IF NOT EXISTS injuries (
        player_id INTEGER PRIMARY KEY,
        team_id INTEGER NOT NULL,
        status TEXT NOT NULL,
        note TEXT NOT NULL,
        reported_at TEXT NOT NULL,
        source TEXT NOT NULL,
        source_url TEXT NOT NULL,
        FOREIGN KEY (player_id) REFERENCES players(id),
        FOREIGN KEY (team_id) REFERENCES teams(id)
    )
"""


# The whole Basketnews injury report as the injury script saved it (scripts/injuries.json, loaded by
# ingestion/injury_report.py): one row per line of the report, its players found in our database or
# not (player_id NULL: a player with no game here yet). status: our word ('out', 'doubtful',
# 'questionable', 'probable', 'available', 'listed'); status_text: the report's own ('Game-time').
# new_until: ISO UTC, until when the report's line counts as new. reported_at: when it was saved.
INJURY_REPORT_TABLE_SQL = """
    CREATE TABLE IF NOT EXISTS injury_report (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        competition TEXT NOT NULL,
        team_id INTEGER NOT NULL,
        player_id INTEGER,
        name TEXT NOT NULL,
        position TEXT,
        status TEXT NOT NULL,
        status_text TEXT,
        round TEXT,
        comment TEXT,
        new_until TEXT,
        reported_at TEXT NOT NULL,
        source TEXT NOT NULL,
        source_url TEXT NOT NULL,
        FOREIGN KEY (team_id) REFERENCES teams(id),
        FOREIGN KEY (player_id) REFERENCES players(id)
    )
"""


# Bookmakers' game lines from The Odds API (ingestion/odds_api.py), whose terms allow showing them
# publicly. Each fetch replaces a game's rows. side: 'home'/'away' (winner, handicap) or 'over'/'under'
# (total), for OUR home and away team. line: handicap added to that side's score, or the total; NULL
# for the winner. updated_at: when the bookmaker last changed it (the API's last_update).
MARKET_LINES_TABLE_SQL = """
    CREATE TABLE IF NOT EXISTS market_lines (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        competition TEXT NOT NULL,
        source_game_id TEXT NOT NULL,
        bookmaker TEXT NOT NULL,
        bookmaker_name TEXT NOT NULL,
        kind TEXT NOT NULL,
        side TEXT NOT NULL,
        line REAL,
        price REAL NOT NULL,
        updated_at TEXT,
        fetched_at TEXT NOT NULL
    )
"""

# The market line of every reading of market_lines, with the model's chance at that moment
# (analysis/market_history.py). replayed: the chance was worked out later, from an old saved answer.
MARKET_HISTORY_TABLE_SQL = """
    CREATE TABLE IF NOT EXISTS market_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        competition TEXT NOT NULL,
        source_game_id TEXT NOT NULL,
        fetched_at TEXT NOT NULL,
        kind TEXT NOT NULL,
        side TEXT NOT NULL,
        line REAL,
        price REAL NOT NULL,
        books INTEGER NOT NULL,
        probability REAL,
        replayed INTEGER NOT NULL DEFAULT 0,
        UNIQUE(competition, source_game_id, fetched_at, kind, side)
    )
"""


def _add_missing_columns(cursor, table, columns):
    existing = {row[1] for row in cursor.execute(f"PRAGMA table_info({table})")}
    for name, column_type in columns.items():
        if name not in existing:
            cursor.execute(f"ALTER TABLE {table} ADD COLUMN {name} {column_type}")


def create_tables():
    """Create the database tables without deleting existing data."""
    conn = get_connection()
    try:
        cursor = conn.cursor()

        # Legacy schema. Kept until the old scraper and analysis commands have
        # been migrated to the competition-aware schema.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS matches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                team1 TEXT NOT NULL,
                team2 TEXT NOT NULL,
                UNIQUE(date, team1, team2)
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS team_match_stats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                match_id INTEGER NOT NULL,
                team TEXT NOT NULL,
                stat_name TEXT NOT NULL,
                stat_value REAL,
                FOREIGN KEY (match_id) REFERENCES matches(id),
                UNIQUE(match_id, team, stat_name)
            )
        """)

        cursor.execute("""
            CREATE VIEW IF NOT EXISTS team_stats_view AS
            SELECT m.date, m.team1, m.team2, s.team, s.stat_name, s.stat_value
            FROM team_match_stats s
            JOIN matches m ON m.id = s.match_id
        """)

        # A competition is a tournament such as EuroLeague or the Greek A1.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS competitions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                country TEXT,
                gender TEXT,
                source TEXT NOT NULL DEFAULT 'flashscore',
                source_competition_id TEXT,
                UNIQUE(source, source_competition_id)
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS seasons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                competition_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                start_date TEXT,
                end_date TEXT,
                FOREIGN KEY (competition_id) REFERENCES competitions(id),
                UNIQUE(competition_id, name)
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS teams (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                country TEXT,
                source TEXT NOT NULL DEFAULT 'flashscore',
                source_team_id TEXT,
                UNIQUE(source, source_team_id)
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS players (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                country TEXT,
                source TEXT NOT NULL DEFAULT 'flashscore',
                source_player_id TEXT,
                UNIQUE(source, source_player_id)
            )
        """)
        _add_missing_columns(cursor, "teams", TEAMS_ADDED_COLUMNS)
        _add_missing_columns(cursor, "players", PLAYERS_ADDED_COLUMNS)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS games (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                season_id INTEGER NOT NULL,
                source TEXT NOT NULL DEFAULT 'flashscore',
                source_game_id TEXT,
                source_url TEXT,
                start_time TEXT NOT NULL,
                status TEXT,
                home_team_id INTEGER NOT NULL,
                away_team_id INTEGER NOT NULL,
                home_score INTEGER,
                away_score INTEGER,
                round_number INTEGER,
                phase TEXT,
                is_neutral_venue INTEGER,
                FOREIGN KEY (season_id) REFERENCES seasons(id),
                FOREIGN KEY (home_team_id) REFERENCES teams(id),
                FOREIGN KEY (away_team_id) REFERENCES teams(id),
                UNIQUE(source, source_game_id),
                CHECK(home_team_id <> away_team_id)
            )
        """)

        # Keep participation separate from stats: a player may have appeared
        # even when a particular stat is missing or equal to zero.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS game_appearances (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                game_id INTEGER NOT NULL,
                player_id INTEGER NOT NULL,
                team_id INTEGER NOT NULL,
                started INTEGER,
                FOREIGN KEY (game_id) REFERENCES games(id) ON DELETE CASCADE,
                FOREIGN KEY (player_id) REFERENCES players(id),
                FOREIGN KEY (team_id) REFERENCES teams(id),
                UNIQUE(game_id, player_id)
            )
        """)

        # One table stores any named stat for either a team or player. For a
        # player stat, team_id records the team they represented in that game.
        # raw_value preserves the source text (for example "10/18"), while
        # stat_value is populated when the value is numeric and analyzable.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS game_stats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                game_id INTEGER NOT NULL,
                entity_type TEXT NOT NULL CHECK(entity_type IN ('team', 'player')),
                team_id INTEGER,
                player_id INTEGER,
                stat_name TEXT NOT NULL,
                stat_value REAL,
                raw_value TEXT,
                unit TEXT,
                period TEXT NOT NULL DEFAULT 'match',
                FOREIGN KEY (game_id) REFERENCES games(id) ON DELETE CASCADE,
                FOREIGN KEY (team_id) REFERENCES teams(id),
                FOREIGN KEY (player_id) REFERENCES players(id),
                CHECK(
                    (entity_type = 'team' AND team_id IS NOT NULL AND player_id IS NULL)
                    OR
                    (entity_type = 'player' AND team_id IS NOT NULL AND player_id IS NOT NULL)
                )
            )
        """)

        # SQLite treats NULL values as distinct in regular unique constraints,
        # so use separate indexes to prevent duplicate stats for each entity.
        cursor.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_game_team_stat
            ON game_stats(game_id, team_id, stat_name, period)
            WHERE entity_type = 'team'
        """)
        cursor.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_game_player_stat
            ON game_stats(game_id, player_id, stat_name, period)
            WHERE entity_type = 'player'
        """)

        _add_missing_columns(cursor, "games", GAMES_ADDED_COLUMNS)

        # Coaches and referees of each game, from the Euroleague/EuroCup header.
        # A coach has the team they coached; a referee has team_id NULL.
        # `normalized` is the name as normalize_name() writes it, for lookups.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS game_staff (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                game_id INTEGER NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('coach', 'referee')),
                team_id INTEGER,
                name TEXT NOT NULL,
                normalized TEXT NOT NULL,
                FOREIGN KEY (game_id) REFERENCES games(id) ON DELETE CASCADE,
                FOREIGN KEY (team_id) REFERENCES teams(id),
                CHECK((role = 'coach') = (team_id IS NOT NULL)),
                UNIQUE(game_id, role, normalized)
            )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS ix_game_staff_lookup ON game_staff(role, normalized)")

        # Play-by-play (Euroleague/EuroCup), see ingestion/play_by_play.py.
        # One row per event in the source's order (`sequence`); `elapsed` is
        # seconds since tip-off. score_home/score_away is the running score
        # after the event, filled on every row. player_id is NULL for team
        # events and for the rare source ID that matches no box-score player.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS pbp_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                game_id INTEGER NOT NULL,
                sequence INTEGER NOT NULL,
                play_number INTEGER,
                period INTEGER NOT NULL,
                elapsed INTEGER NOT NULL,
                team_id INTEGER,
                player_id INTEGER,
                play_type TEXT NOT NULL,
                score_home INTEGER NOT NULL,
                score_away INTEGER NOT NULL,
                info TEXT,
                FOREIGN KEY (game_id) REFERENCES games(id) ON DELETE CASCADE,
                FOREIGN KEY (team_id) REFERENCES teams(id),
                FOREIGN KEY (player_id) REFERENCES players(id),
                UNIQUE(game_id, sequence)
            )
        """)
        # Added later: what each team scored on the event, whether it was in
        # clutch time, and the two stints (lineups) on the floor when it happened.
        _add_missing_columns(cursor, "pbp_events", PBP_EVENTS_ADDED_COLUMNS)
        # Deleting a stint checks these references, so without the indexes a
        # rebuild scans every event once per stint.
        cursor.execute("CREATE INDEX IF NOT EXISTS ix_pbp_events_home_stint ON pbp_events(home_stint_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS ix_pbp_events_away_stint ON pbp_events(away_stint_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS ix_pbp_events_player ON pbp_events(player_id, play_type)")

        # A stint: a stretch of one game in which one team had the same five
        # players on the floor (start/end in elapsed seconds). Its players are
        # in stint_players.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS stints (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                game_id INTEGER NOT NULL,
                team_id INTEGER NOT NULL,
                start_elapsed INTEGER NOT NULL,
                end_elapsed INTEGER NOT NULL,
                points_for INTEGER NOT NULL,
                points_against INTEGER NOT NULL,
                FOREIGN KEY (game_id) REFERENCES games(id) ON DELETE CASCADE,
                FOREIGN KEY (team_id) REFERENCES teams(id),
                CHECK(end_elapsed >= start_elapsed)
            )
        """)
        _add_missing_columns(cursor, "stints", STINTS_ADDED_COLUMNS)
        cursor.execute("CREATE INDEX IF NOT EXISTS ix_stints_game ON stints(game_id, team_id)")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS stint_players (
                stint_id INTEGER NOT NULL,
                player_id INTEGER NOT NULL,
                FOREIGN KEY (stint_id) REFERENCES stints(id) ON DELETE CASCADE,
                FOREIGN KEY (player_id) REFERENCES players(id),
                PRIMARY KEY (stint_id, player_id)
            )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS ix_stint_players_player ON stint_players(player_id, stint_id)")

        # How well each game's stints agree with its box score, so answers
        # can leave out (or warn about) games where the source's
        # substitutions are wrong. minutes_max_diff: the largest gap, in
        # seconds, between a player's stint time and box-score minutes.
        # plus_minus_mismatches: players whose stint plus-minus differs from
        # the box score's. problems: lineups that weren't five players.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS pbp_checks (
                game_id INTEGER PRIMARY KEY,
                events INTEGER NOT NULL,
                stints INTEGER NOT NULL,
                minutes_max_diff INTEGER,
                plus_minus_mismatches INTEGER NOT NULL,
                problems TEXT,
                FOREIGN KEY (game_id) REFERENCES games(id) ON DELETE CASCADE
            )
        """)

        # Every known name for a team or player, for resolving user questions.
        # `normalized` is lowercase without accents or punctuation (see
        # database/aliases.py). One alias may belong to several entities,
        # e.g. the surname "Hernangomez"; the resolver reports that as ambiguous.
        for kind in ("team", "player"):
            cursor.execute(f"""
                CREATE TABLE IF NOT EXISTS {kind}_aliases (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    {kind}_id INTEGER NOT NULL,
                    alias TEXT NOT NULL,
                    normalized TEXT NOT NULL,
                    FOREIGN KEY ({kind}_id) REFERENCES {kind}s(id) ON DELETE CASCADE,
                    UNIQUE({kind}_id, normalized)
                )
            """)
            cursor.execute(
                f"CREATE INDEX IF NOT EXISTS ix_{kind}_aliases_normalized "
                f"ON {kind}_aliases(normalized)"
            )

        # One person or club seen by several sources (Kendrick Nunn in the
        # Euroleague and the Greek league) is one row. A link sends another
        # source's ID to that existing row; method is 'manual' (hand-written
        # list) or 'name' (exact name match, see ingestion/esake.py).
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS source_links (
                kind TEXT NOT NULL CHECK (kind IN ('team', 'player')),
                source TEXT NOT NULL,
                source_id TEXT NOT NULL,
                entity_id INTEGER NOT NULL,
                method TEXT NOT NULL,
                PRIMARY KEY (kind, source, source_id)
            )
        """)

        # Scheduled games that aren't in `games` yet, for the scores calendar
        # (ingestion/fixtures.py rebuilds them each day from the schedules).
        # Kept apart from `games` on purpose: every stat query assumes a row in
        # `games` was played. source_game_id is the id the game will have in
        # `games` once it is loaded, so a loaded game is never shown twice.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS fixtures (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                season_id INTEGER NOT NULL,
                source TEXT NOT NULL,
                source_game_id TEXT NOT NULL,
                start_time TEXT NOT NULL,
                home_team_id INTEGER NOT NULL,
                away_team_id INTEGER NOT NULL,
                round_number INTEGER,
                phase TEXT,
                venue TEXT,
                time_confirmed INTEGER NOT NULL DEFAULT 1,  -- 0: only the day is known yet
                FOREIGN KEY (season_id) REFERENCES seasons(id),
                FOREIGN KEY (home_team_id) REFERENCES teams(id),
                FOREIGN KEY (away_team_id) REFERENCES teams(id),
                UNIQUE(source, source_game_id)
            )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS ix_fixtures_start_time ON fixtures(start_time)")

        # Every field-goal attempt of a Euroleague/EuroCup game, with where it was
        # taken, from the saved shot lists (ingestion/shots.py). x/y in cm with the
        # basket at (0, 0) and y towards half court; period 1-4, 5+ for overtimes.
        # Free throws aren't here (they have no spot); the Greek league has no shot list.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS shots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                game_id INTEGER NOT NULL,
                team_id INTEGER NOT NULL,
                player_id INTEGER NOT NULL,
                play_number INTEGER,
                value INTEGER NOT NULL CHECK(value IN (2, 3)),
                made INTEGER NOT NULL CHECK(made IN (0, 1)),
                x INTEGER NOT NULL,
                y INTEGER NOT NULL,
                zone TEXT,
                period INTEGER NOT NULL,
                clock TEXT,
                fastbreak INTEGER NOT NULL DEFAULT 0,
                second_chance INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (game_id) REFERENCES games(id) ON DELETE CASCADE,
                FOREIGN KEY (team_id) REFERENCES teams(id),
                FOREIGN KEY (player_id) REFERENCES players(id)
            )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS ix_shots_game_player ON shots(game_id, player_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS ix_shots_player ON shots(player_id)")
        # Games whose shot list was read, with or without shots (so they aren't read again).
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS shot_checks (
                game_id INTEGER PRIMARY KEY,
                shots INTEGER NOT NULL,
                skipped INTEGER NOT NULL DEFAULT 0,  -- rows whose player or team wasn't found
                FOREIGN KEY (game_id) REFERENCES games(id) ON DELETE CASCADE
            )
        """)

        cursor.execute(INJURIES_TABLE_SQL)
        cursor.execute(INJURY_REPORT_TABLE_SQL)
        cursor.execute(MARKET_LINES_TABLE_SQL)
        cursor.execute(MARKET_HISTORY_TABLE_SQL)
        cursor.execute("CREATE INDEX IF NOT EXISTS ix_market_lines_game ON market_lines(competition, source_game_id)")

        cursor.execute("CREATE INDEX IF NOT EXISTS ix_games_start_time ON games(start_time)")
        cursor.execute("CREATE INDEX IF NOT EXISTS ix_games_season_time ON games(season_id, start_time)")
        cursor.execute("CREATE INDEX IF NOT EXISTS ix_game_stats_name ON game_stats(stat_name)")
        cursor.execute("CREATE INDEX IF NOT EXISTS ix_game_appearances_player ON game_appearances(player_id, game_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS ix_players_name ON players(name)")
        cursor.execute("CREATE INDEX IF NOT EXISTS ix_teams_name ON teams(name)")

        conn.commit()
    finally:
        conn.close()
