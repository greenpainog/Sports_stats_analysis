"""The NBA loader: SportsDataverse's files into a database of their own. No requests are made."""
import csv
from datetime import datetime, timezone

import pytest

import database.db as db
from ingestion import nba

NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)
SCHEDULE = ("game_id", "date", "season_type", "type_abbreviation", "status_type_name", "status_period", "neutral_site",
            "time_valid", "venue_full_name",
            *(f"{side}_{column}" for side in ("home", "away")
              for column in ("id", "location", "name", "abbreviation", "display_name", "score", "logo")))
SHOOTING = ("field_goals_made", "field_goals_attempted", "three_point_field_goals_made",
            "three_point_field_goals_attempted", "free_throws_made", "free_throws_attempted", "offensive_rebounds",
            "defensive_rebounds", "assists", "steals", "blocks", "turnovers", "fouls")
TEAM = ("game_id", "team_id", "team_score", "total_rebounds", "total_turnovers", "fast_break_points",
        "points_in_paint", *SHOOTING)
PLAYER = ("game_id", "team_id", "athlete_id", "athlete_display_name", "minutes", "points", "rebounds", "plus_minus",
          "starter", "did_not_play", *SHOOTING)
BIOS = ("athlete_id", "position_name", "jersey", "height", "weight", "date_of_birth", "birth_country", "headshot_href")
CLUBS = {"18": ("New York", "Knicks", "NY"), "24": ("San Antonio", "Spurs", "SA"),
         "132374": ("Team", "Stars", "STARS")}


def _game(game_id, date, home="24", away="18", score=(10, 12), period=4, status="STATUS_FINAL", **other):
    row = {"game_id": game_id, "date": date, "season_type": "2", "type_abbreviation": "STD",
           "status_type_name": status, "status_period": f"{period}.0", "neutral_site": "False", "time_valid": "True",
           "venue_full_name": "Test Arena"}
    for side, team, points in (("home", home, score[0]), ("away", away, score[1])):
        city, name, short = CLUBS[team]
        row |= {f"{side}_id": team, f"{side}_location": city, f"{side}_name": name, f"{side}_abbreviation": short,
                f"{side}_display_name": f"{city} {name}", f"{side}_score": f"{points}.0",
                f"{side}_logo": f"https://img/{short}.png"}
    return row | other


def _line(fg=(4, 9), threes=(1, 3), ft=(1, 2)):
    return dict(zip(SHOOTING, (*fg, *threes, *ft, 1, 4, 3, 2, 1, 2, 5)))


def _box(game_id, home="24", away="18", score=(10, 12)):
    """Each side: one player with all the points, one on the bench."""
    teams, players = [], []
    for team, points in ((home, score[0]), (away, score[1])):
        line = _line(fg=((points - 2) // 2, 9), threes=(1, 3), ft=(1, 2))
        teams.append({"game_id": game_id, "team_id": team, "team_score": points, "total_rebounds": 5,
                      "total_turnovers": "4.0", "fast_break_points": "2.0", "points_in_paint": "6.0", **line})
        players += [
            {"game_id": game_id, "team_id": team, "athlete_id": f"{team}1.0", "athlete_display_name": f"Star {team}",
             "minutes": "38.0", "points": f"{points}.0", "rebounds": 5, "plus_minus": "-2.0", "starter": "True",
             "did_not_play": "False", **line},
            {"game_id": game_id, "team_id": team, "athlete_id": f"{team}2.0", "athlete_display_name": f"Bench {team}",
             "starter": "False", "did_not_play": "True"}]
    return teams, players


def _write(folder, year, games, boxes, bios=()):
    files = {"schedule": (SCHEDULE, games), "teams": (TEAM, [row for box in boxes for row in box[0]]),
             "players": (PLAYER, [row for box in boxes for row in box[1]]), "bios": (BIOS, bios)}
    for kind, (columns, rows) in files.items():
        with open(folder / nba.FILES[kind][1].format(year=year), "w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, columns)
            writer.writeheader()
            writer.writerows(rows)


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATABASE_FILE", db.DATABASE_FILE)  # put back after use_database()
    monkeypatch.setattr(nba, "RAW_DIR", tmp_path)
    nba.use_database(tmp_path / "nba.db")
    connection = db.get_connection()
    yield connection
    connection.close()


def _load(conn, **options):
    return nba.load_season(conn, 2027, download=False, now=NOW, **options)


def _stats(conn, name, game="1"):
    return dict(conn.execute(
        """SELECT s.stat_name, s.stat_value FROM game_stats s JOIN games g ON g.id = s.game_id
           LEFT JOIN players p ON p.id = s.player_id JOIN teams t ON t.id = s.team_id
           WHERE g.source_game_id = ? AND COALESCE(p.name, t.name) = ?""", (game, name)).fetchall())


def test_a_game_is_saved_with_our_stat_names(conn, tmp_path):
    _write(tmp_path, 2027, [_game("1", "2026-11-02T00:30Z", period=5)], [_box("1")])
    assert _load(conn) == (1, 0, [])
    assert conn.execute("""SELECT s.name, g.start_time, h.name, a.name, home_score, away_score, phase, is_neutral_venue
                           FROM games g JOIN seasons s ON s.id = g.season_id JOIN teams h ON h.id = home_team_id
                           JOIN teams a ON a.id = away_team_id""").fetchall() == [
        ("2026-27", "2026-11-02T00:30:00Z", "San Antonio Spurs", "New York Knicks", 10, 12, "regular_season", 0)]
    star = _stats(conn, "Star 24")
    assert (star["fg2_made"], star["fg2_attempted"], star["fg3_made"], star["minutes"]) == (3, 6, 1, 38)
    assert star["efficiency"] == 10 + 5 + 3 + 2 + 1 - (9 - 4) - (2 - 1) - 2  # missed shots and free throws, turnovers
    team = _stats(conn, "San Antonio Spurs")
    assert team["turnovers"] == 4  # the team's own turnovers included
    assert team["minutes"] == 265  # one overtime
    assert "pir" not in star


def test_ids_never_clash_with_the_main_database(conn, tmp_path):
    _write(tmp_path, 2027, [_game("1", "2026-11-02T00:30Z")], [_box("1")])
    _load(conn)
    for table in ("games", "teams", "players"):
        assert conn.execute(f"SELECT MIN(id) FROM {table}").fetchone() == (db.NBA_FIRST_ID,)


def test_players_on_the_bench_did_not_play(conn, tmp_path):
    _write(tmp_path, 2027, [_game("1", "2026-11-02T00:30Z")], [_box("1")])
    _load(conn)
    assert conn.execute("SELECT p.name, a.started FROM game_appearances a JOIN players p ON p.id = a.player_id "
                        "ORDER BY 1").fetchall() == [("Star 18", 1), ("Star 24", 1)]


def test_a_nameless_player_is_noted_not_saved(conn, tmp_path):
    teams, players = _box("1")
    players[0] |= {"athlete_id": "", "athlete_display_name": "", "minutes": "", "points": "0.0"}
    _write(tmp_path, 2027, [_game("1", "2026-11-02T00:30Z")], [(teams, players)])
    saved, _, notes = _load(conn)
    assert saved == 1 and len(notes) == 2
    assert "no name" in notes[0] and "add up to 0 of 10 points" in notes[1]


def test_a_box_score_that_disagrees_with_the_schedule_is_not_saved(conn, tmp_path):
    _write(tmp_path, 2027, [_game("1", "2026-11-02T00:30Z", score=(11, 12))], [_box("1")])
    saved, _, notes = _load(conn)
    assert saved == 0 and "10 points, the schedule 11" in notes[0]


def test_phases_and_all_star_games(conn, tmp_path):
    games = [_game("1", "2026-12-12T01:00Z", type_abbreviation="CC", neutral_site="True"),
             _game("2", "2027-04-14T23:00Z", season_type="5"), _game("3", "2027-04-20T23:00Z", season_type="3"),
             _game("4", "2027-02-14T23:00Z", home="132374")]
    _write(tmp_path, 2027, games, [_box("1"), _box("2"), _box("3"), _box("4", home="132374")])
    _load(conn)
    assert conn.execute("SELECT source_game_id, phase, is_neutral_venue FROM games ORDER BY 1").fetchall() == [
        ("1", "cup_final", 1), ("2", "play_in", 0), ("3", "playoffs", 0)]


def test_games_to_come_are_fixtures_until_they_are_played(conn, tmp_path):
    played = _game("1", "2026-11-02T00:30Z")
    coming = _game("2", "2026-12-27T00:30Z", status="STATUS_SCHEDULED", period=0, score=(0, 0))
    off = _game("3", "2026-12-01T00:30Z", status="STATUS_POSTPONED", period=0, score=(0, 0))
    _write(tmp_path, 2027, [played, coming, off], [_box("1")])
    assert _load(conn)[:2] == (1, 1)
    assert conn.execute("SELECT source_game_id, start_time, venue FROM fixtures").fetchall() == [
        ("2", "2026-12-27T00:30:00Z", "Test Arena")]
    _write(tmp_path, 2027, [played, _game("2", "2026-12-27T00:30Z")], [_box("1"), _box("2")])
    assert _load(conn)[:2] == (1, 0)  # only the new game is saved


def test_recent_games_are_saved_again_for_corrections(conn, tmp_path):
    games = [_game("1", "2026-11-02T00:30Z"), _game("2", "2026-12-25T00:30Z")]
    _write(tmp_path, 2027, games, [_box("1"), _box("2")])
    _load(conn)
    teams, players = _box("2")
    players[0]["assists"] = 9
    _write(tmp_path, 2027, games, [_box("1"), (teams, players)])
    assert _load(conn)[0] == 1
    assert _stats(conn, "Star 24", "2")["assists"] == 9
    assert _load(conn, reload=True)[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM games").fetchone() == (2,)


def test_a_game_without_a_box_score_waits(conn, tmp_path):
    _write(tmp_path, 2027, [_game("1", "2026-12-25T00:30Z")], [])
    saved, _, notes = _load(conn)
    assert saved == 0 and "no box score" in notes[0]


def test_bios_in_centimetres_and_kilos(conn, tmp_path):
    bio = {"athlete_id": "241", "position_name": "Forward", "jersey": "23.0", "height": "81.0", "weight": "250.0",
           "date_of_birth": "1984-12-30T08:00Z", "birth_country": "",
           "headshot_href": "https://img/24.png"}
    _write(tmp_path, 2027, [_game("1", "2026-11-02T00:30Z")], [_box("1")], [bio])
    _load(conn)
    assert conn.execute("SELECT position, jersey, height_cm, weight_kg, birth_date, birth_country, photo_url "
                        "FROM players WHERE name = 'Star 24'").fetchone() == (
        "Forward", "23", 206, 113, "1984-12-30", None, "https://img/24.png")
    assert conn.execute("SELECT logo_url FROM teams ORDER BY 1").fetchall() == [
        ("https://img/NY.png",), ("https://img/SA.png",)]


def test_never_into_the_main_database(monkeypatch):
    monkeypatch.setattr(db, "DATABASE_FILE", db.DATABASE_FILE)
    with pytest.raises(ValueError, match="main database"):
        nba.use_database(nba.MAIN_DATABASE)


def test_thirty_teams_in_two_conferences():
    assert len(nba.TEAMS) == 30
    divisions = list(nba.TEAMS.values())
    assert all(divisions.count(division) == 5 for division in set(divisions)) and len(set(divisions)) == 6


def test_season_names():
    assert (nba.season_label(2027), nba.season_year("2026-27"), nba.season_label(2000)) == ("2026-27", 2027, "1999-00")
    with pytest.raises(ValueError):
        nba.season_year("2026-28")
