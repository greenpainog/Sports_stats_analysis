"""Who steps up without a player (analysis/absences.py, GET /teams/{id}/without/{player_id}).

Hand-made 2026-27, Alpha's games (Star is the player who is out):
  E1   Alpha 80-70 Beta    Star played     play-by-play below
  E2   Beta 75-72 Alpha    Star missed
  GBL1 Alpha 90-60 Beta    Star played     (Greek league: no play-by-play)
  GBL2 Alpha 85-80 Beta    Star missed
  E3   Alpha 77-79 Beta    Star played     play-by-play with a broken lineup -> left out of the on-floor view
Star also played E0 for Alpha in 2025-26. Bench played only with Star, so he is in no "without" list.

Box scores (minutes, points, 2PA, 3PA):
            E1            E2            GBL1          GBL2          E3
  Star      30 20  8  4   -             25 18  6  4   -             28 22  9  5
  Wing      25 10  2  6   32 20  6 10   24 12  3  5   30 16  4  8   26  8  3  5
  Big       20  8  5  0   28 14  9  0   18  6  4  0   26 12  7  1   22 10  6  0
  Kid       10  2  0  0   20  8  3  2   12  4  2  1   22 10  4  2    8  0  1  0
  Bench      5  0  1  0
Team shots: E1 26, E2 30, GBL1 25, GBL2 26, E3 29.

E1's play-by-play, Alpha's two stints (20 minutes each, 20 possessions each way):
  s1 Star, Wing, Big (40-30): Star 2FGM x2, Wing 3FGA x2, Big 2FGM          -> 5 team shots
  s2 Wing, Big, Kid (40-40):  Wing 3FGM x2 + 2FGA, Big 2FGM, Kid FTM x2 + AS -> 4 team shots
plus one Beta three, which never counts for Alpha.
"""
import pytest
from fastapi.testclient import TestClient

import database.db as db
from analysis.absences import without_player
from analysis.stat_query import QueryError
from api.main import app
from database.repositories import save_game_bundle
from database.schema import create_tables

LEAGUES = {"E": {"name": "EuroLeague", "source_competition_id": "E"},
           "GBL": {"name": "Greek Basket League", "source_competition_id": "GBL"}}
PEOPLE = {name: {"name": name, "source_player_id": f"P{i:06d}"}
          for i, name in enumerate(("Star", "Wing", "Big", "Kid", "Bench", "Rival"), start=1)}


def _game(code, day, home, away, score, lines, league="E", season="2026-27"):
    """lines: {player name: (minutes, points, 2PA, 3PA)}, Alpha's players; Rival plays for Beta."""
    alpha = "home" if home == "Alpha" else "away"
    beta = "away" if alpha == "home" else "home"
    players = [(alpha, name, line) for name, line in lines.items()] + [(beta, "Rival", (30, 10, 5, 5))]
    stats = [{"entity_type": "player", "team": side, "player": PEOPLE[name], "stat_name": stat, "stat_value": value}
             for side, name, line in players
             for stat, value in zip(("minutes", "points", "fg2_attempted", "fg3_attempted"), line)]
    return {
        "source": "euroleague", "source_game_id": code, "competition": LEAGUES[league], "season": {"name": season},
        "home_team": {"name": home, "source_team_id": home.upper()},
        "away_team": {"name": away, "source_team_id": away.upper()},
        "start_time": f"{day}T19:00:00Z", "home_score": score[0], "away_score": score[1],
        "phase": "regular_season", "status": "finished",
        "appearances": [{"team": side, "player": PEOPLE[name]} for side, name, _ in players],
        "stats": stats,
    }


STINTS = [  # (players, points for, points against, [(player, play type)])
    (("Star", "Wing", "Big"), 40, 30,
     [("Star", "2FGM"), ("Star", "2FGM"), ("Wing", "3FGA"), ("Wing", "3FGA"), ("Big", "2FGM")]),
    (("Wing", "Big", "Kid"), 40, 40,
     [("Wing", "3FGM"), ("Wing", "3FGM"), ("Wing", "2FGA"), ("Big", "2FGM"), ("Kid", "FTM"), ("Kid", "FTM"),
      ("Kid", "AS")]),
]


def _add_play_by_play(conn, ids):
    game, alpha, beta = ids["E1"], ids["Alpha"], ids["Beta"]
    sequence = 0
    for number, (on_floor, scored, allowed, events) in enumerate(STINTS):
        stint = conn.execute(
            """INSERT INTO stints (game_id, team_id, start_elapsed, end_elapsed, points_for, points_against,
                                   own_possessions, opponent_possessions) VALUES (?, ?, ?, ?, ?, ?, 20, 20)""",
            (game, alpha, number * 1200, (number + 1) * 1200, scored, allowed)).lastrowid
        conn.executemany("INSERT INTO stint_players VALUES (?, ?)", [(stint, ids[name]) for name in on_floor])
        for name, play_type in events:
            sequence += 1
            conn.execute("""INSERT INTO pbp_events (game_id, sequence, period, elapsed, team_id, player_id, play_type,
                                                    score_home, score_away, home_stint_id)
                            VALUES (?, ?, 1, ?, ?, ?, ?, 0, 0, ?)""",
                         (game, sequence, number * 1200 + sequence, alpha, ids[name], play_type, stint))
    conn.execute("""INSERT INTO pbp_events (game_id, sequence, period, elapsed, team_id, player_id, play_type,
                                            score_home, score_away) VALUES (?, 99, 1, 5, ?, ?, '3FGM', 0, 3)""",
                 (game, beta, ids["Rival"]))
    conn.execute("INSERT INTO pbp_checks VALUES (?, 10, 2, 0, 0, NULL)", (game,))
    conn.execute("INSERT INTO pbp_checks VALUES (?, 10, 2, 0, 0, 'ALP: 4 on the floor at 100s')", (ids["E3"],))


@pytest.fixture(autouse=True)
def league(tmp_path):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path / "absences.db")
    create_tables()
    save_game_bundle(_game("E0", "2025-10-01", "Alpha", "Beta", (70, 60), {"Star": (20, 10, 5, 2), "Wing": (20, 5, 2, 2)},
                           season="2025-26"))
    save_game_bundle(_game("E1", "2026-10-01", "Alpha", "Beta", (80, 70), {
        "Star": (30, 20, 8, 4), "Wing": (25, 10, 2, 6), "Big": (20, 8, 5, 0), "Kid": (10, 2, 0, 0),
        "Bench": (5, 0, 1, 0)}))
    save_game_bundle(_game("E2", "2026-10-08", "Beta", "Alpha", (75, 72), {
        "Wing": (32, 20, 6, 10), "Big": (28, 14, 9, 0), "Kid": (20, 8, 3, 2)}))
    save_game_bundle(_game("GBL1", "2026-10-11", "Alpha", "Beta", (90, 60), {
        "Star": (25, 18, 6, 4), "Wing": (24, 12, 3, 5), "Big": (18, 6, 4, 0), "Kid": (12, 4, 2, 1)}, league="GBL"))
    save_game_bundle(_game("GBL2", "2026-10-18", "Alpha", "Beta", (85, 80), {
        "Wing": (30, 16, 4, 8), "Big": (26, 12, 7, 1), "Kid": (22, 10, 4, 2)}, league="GBL"))
    save_game_bundle(_game("E3", "2026-10-22", "Alpha", "Beta", (77, 79), {
        "Star": (28, 22, 9, 5), "Wing": (26, 8, 3, 5), "Big": (22, 10, 6, 0), "Kid": (8, 0, 1, 0)}))
    conn = db.get_connection()
    ids = dict(conn.execute("SELECT source_game_id, id FROM games").fetchall())
    ids.update(conn.execute("SELECT name, id FROM teams").fetchall())
    ids.update(conn.execute("SELECT name, id FROM players").fetchall())
    with conn:
        _add_play_by_play(conn, ids)
    conn.close()
    yield ids
    db.DATABASE_FILE = original


def _by_name(view):
    return {t.name: t for t in view.teammates}


def test_games_he_missed_in_every_league(league):
    found = without_player(league["Alpha"], league["Star"])
    assert (found.season, found.seasons, found.leagues) == ("2026-27", ["2026-27", "2025-26"],
                                                             ["euroleague", "greek_league"])
    star = found.absent
    assert (star.games, star.minutes, star.values["points"], star.values["fg_attempted"], star.shot_share) == (
        3, 27.7, 20.0, 12.0, 45.0)  # 36 of the team's 80 shots in his games

    missed = found.missed
    assert missed.games == 2
    assert (missed.team_without.wins, missed.team_without.losses, missed.team_without.points_for,
            missed.team_without.points_against) == (1, 1, 78.5, 77.5)
    assert (missed.team_with.games, missed.team_with.wins, missed.team_with.points_for) == (3, 2, 82.3)
    # Most extra shots first: Wing +6.0, Kid +4.2, Big +3.5. Bench never played without Star.
    assert [t.name for t in missed.teammates] == ["Wing", "Kid", "Big"]
    wing = _by_name(missed)["Wing"]
    assert (wing.with_him.games, wing.with_him.minutes, wing.with_him.values["fg_attempted"],
            wing.with_him.shot_share) == (3, 25.0, 8.0, 30.0)
    assert (wing.without_him.games, wing.without_him.minutes, wing.without_him.values["points"],
            wing.without_him.values["fg_attempted"], wing.without_him.shot_share) == (2, 31.0, 18.0, 14.0, 50.0)
    assert wing.without_him.values["assists"] == 0  # not stored in this league: 0, not an error
    assert all(t.small_sample for t in missed.teammates)  # 2 games without him


def test_one_league(league):
    found = without_player(league["Alpha"], league["Star"], competition="euroleague")
    assert found.leagues == ["euroleague", "greek_league"]  # the filter's choices stay
    wing = _by_name(found.missed)["Wing"]
    assert (found.missed.games, wing.without_him.values["fg_attempted"], wing.without_him.shot_share) == (1, 16.0, 53.3)
    greek = without_player(league["Alpha"], league["Star"], competition="greek_league")
    assert greek.on_floor.teammates == [] and "no play-by-play" in greek.on_floor.note


def test_minutes_he_sat(league):
    on_floor = without_player(league["Alpha"], league["Star"]).on_floor
    assert on_floor.games == 1  # E3's lineups are broken
    assert on_floor.note == "1 of his 2 games left out: no play-by-play, or its substitutions don't add up."
    assert [t.name for t in on_floor.teammates] == ["Wing", "Big", "Kid"]
    wing = _by_name(on_floor)["Wing"]
    assert (wing.with_him.minutes, wing.with_him.values["fg3_attempted"], wing.with_him.values["points"],
            wing.with_him.shot_share) == (20.0, 4.0, 0.0, 40.0)
    assert (wing.without_him.minutes, wing.without_him.values["points"], wing.without_him.values["fg3_made"],
            wing.without_him.values["fg_attempted"], wing.without_him.shot_share) == (20.0, 12.0, 4.0, 6.0, 75.0)
    assert wing.small_sample  # 20 minutes
    kid = _by_name(on_floor)["Kid"]
    assert kid.with_him is None
    assert (kid.without_him.values["points"], kid.without_him.values["ft_attempted"], kid.without_him.values["assists"],
            kid.without_him.shot_share) == (4.0, 4.0, 2.0, 0.0)
    team_with, team_without = on_floor.team_with, on_floor.team_without
    assert (team_with.minutes, team_with.off_rating, team_with.def_rating, team_with.net_rating) == (
        20.0, 200.0, 150.0, 50.0)
    assert (team_without.points_for, team_without.points_against, team_without.net_rating) == (40, 40, 0.0)


def test_a_season_without_missed_games(league):
    found = without_player(league["Alpha"], league["Star"], season="2025-26")
    assert (found.missed.games, found.missed.teammates) == (0, [])
    assert found.missed.note == "He hasn't missed a game in these leagues this season."


def test_mistakes(league):
    with pytest.raises(QueryError, match="didn't play for Alpha in 2024-25"):
        without_player(league["Alpha"], league["Star"], season="2024-25")
    with pytest.raises(QueryError, match="hasn't played for Alpha"):
        without_player(league["Alpha"], league["Rival"])
    with pytest.raises(QueryError, match="competition"):
        without_player(league["Alpha"], league["Star"], competition="nba")
    assert without_player(league["Alpha"], 9999) is None


def test_endpoint(league):
    client = TestClient(app)
    data = client.get(f"/teams/{league['Alpha']}/without/{league['Star']}").json()
    assert (data["team"]["name"], data["player"]["name"], data["season"], data["competition"]) == (
        "Alpha", "Star", "2026-27", "all")
    assert data["missed"]["teammates"][0]["player"]["name"] == "Wing"
    assert data["missed"]["teammates"][0]["without_him"]["values"]["fg_attempted"] == 14.0
    assert data["on_floor"]["team_without"]["minutes"] == 20.0
    assert client.get(f"/teams/{league['Alpha']}/without/{league['Rival']}").status_code == 400
    assert client.get(f"/teams/{league['Alpha']}/without/9999").status_code == 404
    assert client.get(f"/teams/{league['Alpha']}/without/{league['Star']}?season=2026").status_code == 422
