"""The week's picture for a matchup: schedule, form in one league alone, rotation, workload, injury report.

A hand-made season: Big Club plays the Euroleague and the Greek league (GBL), Local plays the GBL only.
Big Club's foreign stars play more in the Euroleague; its Greek players play more in the GBL.
"""
import pytest

import database.db as db
from analysis.game_factors import game_factors
from database.repositories import save_game_bundle
from database.schema import create_tables

LEAGUES = {"E": "EuroLeague", "GBL": "Greek Basket League"}
BEFORE = "2026-10-20T19:00:00Z"


def _when(day):
    return f"2026-10-{day:02d}T19:00:00Z"


def _players(side, team, league):
    """(name, country, minutes): Big Club's stars carry more in the Euroleague, its Greeks more in the GBL."""
    if team != "Big Club":
        return [(f"{team} {n}", "Greece" if n < 4 else "United States of America", 20) for n in range(10)]
    stars = 34 if league == "E" else 24
    greeks = 6 if league == "E" else 22
    return ([(f"Star {n}", "United States of America", stars) for n in range(5)]
            + [(f"Greek {n}", "Greece", greeks) for n in range(4)])


def _game(i, league, day, home, away, h, a):
    stats = []
    for side, team, points in (("home", home, h), ("away", away, a)):
        stats.append({"entity_type": "team", "team": side, "stat_name": "points", "stat_value": points})
        for name, country, minutes in _players(side, team, league):
            stats.append({"entity_type": "player", "team": side, "stat_name": "minutes", "stat_value": minutes,
                          "player": {"name": name, "source_player_id": name, "country": country}})
    save_game_bundle({
        "source": "test", "source_game_id": f"F{i}",
        "competition": {"name": LEAGUES[league], "source_competition_id": league}, "season": {"name": "2026-27"},
        "home_team": {"name": home, "source_team_id": home}, "away_team": {"name": away, "source_team_id": away},
        "start_time": _when(day), "home_score": h, "away_score": a, "phase": "regular_season",
        "is_neutral_venue": False, "stats": stats})


@pytest.fixture
def season(tmp_path):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path / "factors.db")
    create_tables()
    games = [
        ("E", 2, "Big Club", "Euro Rival", 90, 80), ("GBL", 4, "Other", "Big Club", 70, 72),
        ("E", 9, "Euro Rival", "Big Club", 85, 75), ("GBL", 11, "Big Club", "Other", 75, 80),
        ("E", 16, "Big Club", "Euro Rival", 88, 84), ("E", 18, "Euro Rival", "Big Club", 91, 79),
        ("GBL", 5, "Local", "Other", 80, 70), ("GBL", 12, "Other", "Local", 70, 85),
        ("GBL", 15, "Local", "Other", 90, 60),
    ]
    for i, game in enumerate(games):
        _game(i, *game)
    conn = db.get_connection()
    ids = dict(conn.execute("SELECT name, id FROM teams").fetchall())
    star = conn.execute("SELECT id FROM players WHERE name = 'Star 0'").fetchone()[0]
    greek = conn.execute("SELECT id FROM players WHERE name = 'Greek 0'").fetchone()[0]
    star1 = conn.execute("SELECT id FROM players WHERE name = 'Star 1'").fetchone()[0]
    conn.executemany("INSERT INTO injuries VALUES (?, ?, ?, ?, ?, 'basketnews', 'https://basketnews.com/x')", [
        (star, ids["Big Club"], "doubtful", "Star 0", "2026-10-19T10:00:00Z"),
        (greek, ids["Big Club"], "available", "Greek 0", "2026-10-19T10:00:00Z"),
        (star1, ids["Big Club"], "out", "Star 1", "2026-09-01T10:00:00Z"),  # an old report: not shown
    ])
    conn.commit()
    conn.close()
    yield ids
    db.DATABASE_FILE = original


def test_the_week_for_a_club_in_two_competitions(season):
    factors = game_factors("GBL", "2026-27", season["Big Club"], season["Local"], BEFORE)
    big, local = factors["home"].sentences, factors["away"].sentences

    schedule = big[0]
    assert "2 games in the last 7 days and 4 in the last 14" in schedule
    assert "last played 2.0 days before, L -12 at Euro Rival (Euroleague)" in schedule

    assert any(s.startswith("Big Club in the GBL alone this season: 1-1; last 2: L -5 vs Other; W +2 at Other")
               for s in big)
    assert not any("alone" in s for s in local)  # one competition: its form is its league form

    (rotation,) = [s for s in big if "rotation" in s]
    assert "last 2 GBL games: 9.0 players with 10+ minutes, top 7 play 79%, Greek players 42% of the minutes" in rotation  # 164 and 88 of 208
    assert "last 4 Euroleague games:" in rotation and "Greek players 12% of the minutes" in rotation
    assert "GBL average:" not in rotation  # 3 GBL teams: too few for an average

    (load,) = [s for s in big if "heaviest minutes" in s]
    assert load.endswith("Star 0 126 min in 4 games; Star 1 126 min in 4 games; Star 2 126 min in 4 games.")

    (report,) = [s for s in big if "injury report" in s]
    assert report == "Big Club on the injury report (Basketnews, 2026-10-19): Star 0 (doubtful)."
    assert not any("injury report" in s for s in local)


def test_only_earlier_games_count(season):
    factors = game_factors("GBL", "2026-27", season["Big Club"], season["Local"], "2026-10-10T19:00:00Z")
    assert "last played 1.0 days before, L -10 at Euro Rival (Euroleague)" in factors["home"].sentences[0]
    assert "1-0; last 1: W +2 at Other" in " ".join(factors["home"].sentences)
