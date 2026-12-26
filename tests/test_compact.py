"""The compact copy for the public site: same rows and answers as the full database, and read-only by design."""
import sqlite3

import pytest

import database.db as db
from database.compact import KEPT, build_compact
from database.repositories import save_game_bundle
from database.schema import create_tables


def _stats(side, player, points):
    line = [{"entity_type": "team", "team": side, "stat_name": s, "stat_value": v, "raw_value": str(v)}
            for s, v in (("points", points), ("minutes", 200.0), ("assists", None))]
    line.append({"entity_type": "team", "team": side, "stat_name": "points", "stat_value": 20, "period": "q1"})
    return line + [{"entity_type": "player", "team": side, "player": player, "stat_name": s, "stat_value": v}
                   for s, v in (("points", points), ("minutes", 31.5))]


@pytest.fixture
def files(tmp_path, monkeypatch):
    full = tmp_path / "full.db"
    monkeypatch.setattr(db, "DATABASE_FILE", str(full))
    create_tables()
    teams = [{"name": n, "source_team_id": n} for n in ("Home", "Away")]
    players = [{"name": n, "source_player_id": n} for n in ("Ann", "Bob")]
    save_game_bundle({
        "source": "euroleague", "source_game_id": "E2010-1", "season": {"name": "2010-11"},
        "competition": {"name": "Euroleague", "source_competition_id": "E"}, "start_time": "2010-10-20T18:00:00Z",
        "home_team": teams[0], "away_team": teams[1], "home_score": 80, "away_score": 70, "phase": "regular_season",
        "appearances": [{"team": t, "player": p, "started": 1} for t, p in zip(("home", "away"), players)],
        "stats": _stats("home", players[0], 80) + _stats("away", players[1], 70)})
    with db.get_connection() as conn:
        game_id, home = conn.execute("SELECT id, home_team_id FROM games").fetchone()
        ann = conn.execute("SELECT id FROM players WHERE name = 'Ann'").fetchone()[0]
        stint = conn.execute("INSERT INTO stints (game_id, team_id, start_elapsed, end_elapsed, points_for, points_against)"
                             " VALUES (?, ?, 0, 60, 2, 0)", (game_id, home)).lastrowid
        conn.execute("INSERT INTO stint_players VALUES (?, ?)", (stint, ann))
        conn.executemany(
            "INSERT INTO pbp_events (game_id, sequence, period, elapsed, team_id, player_id, play_type, score_home,"
            " score_away, home_points, home_stint_id) VALUES (?, ?, 1, ?, ?, ?, ?, 2, 0, ?, ?)",
            [(game_id, 0, 0, None, None, "BP", 0, None), (game_id, 1, 30, home, ann, "2FGM", 2, stint)])
    conn.close()
    compact = tmp_path / "compact.db"
    build_compact(full, compact)
    return full, compact


@pytest.mark.parametrize("table", sorted(KEPT))
def test_the_views_show_the_same_rows(files, table):
    columns = ", ".join("NULLIF(player_id, 0)" if c == "player_id" else c for c in sorted(KEPT[table]))
    rows = [sorted(map(repr, sqlite3.connect(path).execute(f"SELECT {columns} FROM {table}"))) for path in files]
    assert rows[0] == rows[1] and rows[0]


def test_the_other_tables_are_copied_whole(files):
    full, compact = (sqlite3.connect(path) for path in files)
    tables = {n for (n,) in full.execute("SELECT name FROM sqlite_master WHERE type = 'table'")} - set(KEPT)
    for table in tables - {"sqlite_sequence"}:
        assert (sorted(map(repr, full.execute(f"SELECT * FROM {table}")))
                == sorted(map(repr, compact.execute(f"SELECT * FROM {table}")))), table


def test_questions_get_the_same_answer(files, monkeypatch):
    from analysis.player_rankings import player_rankings
    from analysis.stat_query import query_stats
    answers = []
    for path in files:
        monkeypatch.setattr(db, "DATABASE_FILE", str(path))
        answers.append((repr(query_stats(["points"], player="Ann", season="2010-11")),
                        repr(player_rankings(["points"], season="2010-11", min_games=0))))
    assert answers[0] == answers[1] and "80" in answers[0][0]


def test_a_new_column_stops_the_builder_and_keeps_the_old_copy(files):
    full, compact = files
    before = compact.read_bytes()
    conn = sqlite3.connect(full)
    conn.execute("ALTER TABLE game_stats ADD COLUMN extra TEXT")
    conn.commit()
    conn.close()
    with pytest.raises(ValueError, match="extra"):
        build_compact(full, compact)
    assert compact.read_bytes() == before and not list(compact.parent.glob("*.partial"))


def test_the_source_is_never_the_target(files):
    with pytest.raises(ValueError):
        build_compact(files[0], files[0])
