"""The NBA's play-by-play: events, stints (who was on the floor) and shot spots, into the NBA's own database.

    python -m ingestion.nba_play_by_play                      # every loaded game without it yet
    python -m ingestion.nba_play_by_play --seasons 2026-27 --rebuild   # that season's games again

Two of SportsDataverse's files per season (see ingestion/nba.py for the source and its terms):
- play_by_play_<year>.csv: one row per play, with ESPN's ids, which are our source ids. Over half a
  gigabyte for a whole season, so it is kept compressed (.csv.gz).
- game_rotations_<year>.csv: when each player came on and went off, to a tenth of a second, from the
  NBA. The plays list substitutions too, but not those between quarters.

So the rotations say who is on the floor, and the plays only say where in the order of events a change
belongs: a substitution between two free throws has the same clock as both. Everything after that is as
in Europe (play_by_play.build_stints, euroleague.save_events).

Each field-goal attempt's spot is in the plays too, in whole feet, seen from half court as the NBA's own shot
charts are (checked against the NBA's spots on 2026-27: half within 14 cm, 98% within 26, sides included).
"""
import argparse
import csv
import gzip
import os
import time
import urllib.request
from collections import defaultdict

import database.db as db
from database.aliases import normalize_name
from ingestion import nba
from ingestion.euroleague import save_events
from ingestion.play_by_play import NBA_QUARTER_SECONDS, OVERTIME_SECONDS, period_length, period_start
from ingestion.shots import FIELD_GOALS

PLAYS = ("espn_nba_pbp", "play_by_play_{year}.csv")
SAME_MOMENT = 3  # seconds between a change's time in the two files (whole seconds in one, tenths in the other)
MINUTES_ROUNDING = 30  # seconds: the box score has whole minutes
MINUTES_OFF = 60  # seconds beyond that rounding: the rotation is wrong, and the game's lineups aren't used
NO_ROTATION = "no rotation in the source"
HEAVES_FROM = 2026  # since 2025-26 a missed heave at the end of a quarter is nobody's attempt
FOOT = 30.48  # cm
BASKET_X = 25  # feet from the sideline; y counts from the basket
# A technical is no personal foul, and the box score doesn't count it.
NOT_PERSONAL = ("technical", "3-seconds", "delay", "flopping", "too many players", "hanging")


# --- Reading ---------------------------------------------------------------------

def fetch_plays(year, current, download=True):
    """The path of a season's plays, compressed while they download; this season's again when a day old."""
    release, name = PLAYS
    path = nba.RAW_DIR / (name.format(year=year) + ".gz")
    fresh = path.exists() and (not current or time.time() - path.stat().st_mtime < nba.REFRESH_HOURS * 3600)
    if fresh or not download:
        if not path.exists():
            raise FileNotFoundError(f"{path} is missing: run without --no-download.")
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    request = urllib.request.Request(f"{nba.RELEASES}/{release}/{name.format(year=year)}",
                                     headers={"User-Agent": "python-urllib"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response, gzip.open(partial, "wb", compresslevel=3) as file:
            while chunk := response.read(1 << 20):
                file.write(chunk)
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)
    time.sleep(1)
    return path


def games_of(path, wanted):
    """Yield (ESPN game id, its rows) for the wanted games; a game's rows are together in the file."""
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", newline="") as file:
        reader = csv.reader(file)
        header = next(reader)
        at = header.index("game_id")
        current, rows = None, []
        for values in reader:
            if values[at] != current:
                if rows:
                    yield current, rows
                current, rows = values[at], []
            if current in wanted:
                rows.append(dict(zip(header, values)))
        if rows:
            yield current, rows


def read_rotations(path):
    """{NBA game id: {"home"/"away": [(NBA player id, name, in, out)]}} in seconds, and the ids of the sides
    whose stints don't add up in the source."""
    games, broken = defaultdict(lambda: {"home": [], "away": []}), set()
    with open(path, encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            games[row["game_id"]][row["side"]].append(
                (row["person_id"], f"{row['player_first']} {row['player_last']}".strip(),
                 float(row["in_time_real"]) / 10, float(row["out_time_real"]) / 10))
            if not nba.is_true(row["rotation_complete"]):
                broken.add((row["game_id"], row["side"]))
    return games, broken


# --- Events ----------------------------------------------------------------------

def elapsed_seconds(period, clock):
    """Seconds since tip-off, from the period and the time left in it ("11:42", or "42.1" in the last minute)."""
    minutes, _, seconds = clock.rpartition(":")
    left = 60 * int(minutes or 0) + float(seconds or 0)
    return period_start(period, NBA_QUARTER_SECONDS) + period_length(period, NBA_QUARTER_SECONDS) - int(left)


def play_events(row):
    """[(play type as in play_by_play.EVENT_STATS, team id, player id)] of one play."""
    is_, text = (lambda name: nba.is_true(row[name])), row["type_text"].lower()
    team, player = row["team_id"] or None, row["athlete_id_1"] or None
    other = {row["home_team_id"]: row["away_team_id"], row["away_team_id"]: row["home_team_id"]}.get(team)
    if is_("is_free_throw"):
        return [("FTM" if is_("scoring_play") else "FTA", team, player)]
    if is_("is_field_goal"):
        value = "3" if row["points_attempted"] == "3" else "2"
        shooter = row["shooter_player_id"] or player
        if is_("is_made_shot"):
            return [(f"{value}FGM", team, shooter)] + (
                [("AS", team, row["assist_player_id"])] if row["assist_player_id"] else [])
        if is_("is_block") and row["block_player_id"]:
            return [(f"{value}FGA", team, shooter), ("FV", other, row["block_player_id"]), ("AG", team, shooter)]
        if is_("is_end_period_heave") and int(row["season"]) >= HEAVES_FROM:
            return [("HEAVE", team, shooter)]
        return [(f"{value}FGA", team, shooter)]
    if is_("is_rebound"):
        if not player:  # a team's: our NBA box scores (and so the possession estimate) leave them out
            return [("TEAM_REBOUND", team, None)]
        return [("O" if "offensive" in text else "D", team, player)]
    if is_("is_turnover"):
        return [("TO", team, player)] + (
            [("ST", other, row["steal_player_id"])] if is_("is_steal") and row["steal_player_id"] else [])
    if is_("is_foul"):
        if any(word in text for word in NOT_PERSONAL):
            return [("TECHNICAL", team, player)]
        return [("OF" if "offensive" in text else "CM", team, row["foul_player_id"] or player)]
    if text == "jumpball":
        return [("JB", team, player)]
    if "timeout" in text:
        return [("TOUT", team, None)]
    if text in ("end period", "end game"):
        return [("EP" if text == "end period" else "EG", None, None)]  # the stints end here, not at the last play
    return []


def shots_of(rows):
    """[(team id, player id, play number, value, made, x, y, period, clock)] of the field-goal attempts with a spot:
    cm from the basket, y towards half court, as in ingestion/shots.py."""
    shots = []
    for number, row in enumerate(rows, 1):
        kind, team, player = (play_events(row) or [(None, None, None)])[0]
        if kind not in FIELD_GOALS or not player:
            continue
        x, y = (float(row[name] or "nan") for name in ("coordinate_x_raw", "coordinate_y_raw"))
        if not (0 <= x <= 50 and -6 <= y <= 90):  # no spot in the source (also when it's nan)
            continue
        value, made = FIELD_GOALS[kind]
        period = int(float(row["period_number"]))
        left = (period_start(period + 1, NBA_QUARTER_SECONDS) - elapsed_seconds(period, row["clock_display_value"]))
        shots.append((team, player, number, value, made, round((x - BASKET_X) * FOOT), round(y * FOOT), period,
                      f"{left // 60:02d}:{left % 60:02d}"))
    return shots


def store_shots(conn, game_id, rows, player_ids):
    """Replace one game's shots (no commit)."""
    teams = dict(conn.execute("""SELECT t.source_team_id, t.id FROM games g
                                 JOIN teams t ON t.id IN (g.home_team_id, g.away_team_id) WHERE g.id = ?""", (game_id,)))
    found = shots_of(rows)
    saved = [(game_id, teams[team], player_ids[player], *shot) for team, player, *shot in found
             if team in teams and player in player_ids]
    conn.execute("DELETE FROM shots WHERE game_id = ?", (game_id,))
    conn.executemany("""INSERT INTO shots (game_id, team_id, player_id, play_number, value, made, x, y, period, clock)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", saved)
    conn.execute("INSERT OR REPLACE INTO shot_checks (game_id, shots, skipped) VALUES (?, ?, ?)",
                 (game_id, len(saved), len(found) - len(saved)))


def changes(stints):
    """(the five who start, [(time, players coming on, players going off)]) of one team's rotation."""
    on, off = defaultdict(set), defaultdict(set)
    for player, start, end in stints:
        on[start].add(player)
        off[end].add(player)
    last = max(off, default=0)
    return on.pop(0, set()), [(t, on[t] - off[t], off[t] - on[t]) for t in sorted(set(on) | set(off))
                              if t != last and on[t] != off[t]]


def after_free_throws(events, index, at):
    """Where a change at `at` counts from, when it is listed before (more) free throws of the same moment: after
    them. The NBA credits their points to the players on the floor at the foul."""
    end = index
    for i in range(index, len(events)):
        if abs(events[i]["elapsed"] - at) > 1:
            break
        if events[i]["play_type"] in ("FTM", "FTA"):
            end = i + 1
    return end


def build_events(rows, rotations, home_code, away_code):
    """The game's events in order, with the rotations' substitutions put where the plays have them.

    rotations: {team code: [(player code, in, out)]}. Returns (events, {team code: the starters})."""
    events, places = [], []  # places: (index in events, time, {players of the play}) of the plays' substitutions
    score = {home_code: 0, away_code: 0}
    number = 0
    for row in rows:
        period = int(float(row["period_number"]))
        at = elapsed_seconds(period, row["clock_display_value"])
        if nba.is_true(row["is_substitution"]):
            places.append((len(events), at, row["team_id"], {row["athlete_id_1"], row["athlete_id_2"]}))
            continue
        number += 1
        found = play_events(row)
        after = {home_code: int(float(row["home_score"] or 0)), away_code: int(float(row["away_score"] or 0))}
        for i, (play_type, team, player) in enumerate(found):
            scored = i == 0 and after != score
            events.append({"sequence": number, "period": period, "elapsed": at, "team_code": team,
                           "player_code": player, "play_type": play_type, "info": None,
                           "score_a": after[home_code] if scored else None,
                           "score_b": after[away_code] if scored else None})
        if found:
            score = after

    starters, inserts = {}, []
    for code, stints in rotations.items():
        starters[code], moves = changes(stints)
        for at, on, off in moves:
            period = next(p for p in range(1, 20) if at < period_start(p + 1, NBA_QUARTER_SECONDS))
            begins = at == period_start(period, NBA_QUARTER_SECONDS)
            listed = [i for i, when, team, who in places
                      if team == code and not begins and abs(when - at) <= SAME_MOMENT and who & (on | off)]
            if listed:
                index = max(listed)
            elif begins:  # between two quarters: before the new one's first event
                index = next((i for i, e in enumerate(events) if e["period"] >= period), len(events))
            else:
                index = next((i for i, e in enumerate(events) if e["elapsed"] > at), len(events))
            index = after_free_throws(events, index, at)
            subs = [{"sequence": None, "period": period, "elapsed": round(at), "team_code": code, "player_code": who,
                     "play_type": kind, "score_a": None, "score_b": None, "info": None}
                    for kind, players in (("OUT", off), ("IN", on)) for who in sorted(players)]
            inserts.append((index, at, subs))
    for index, _, subs in sorted(inserts, key=lambda item: (item[0], item[1]), reverse=True):
        events[index:index] = subs
    return events, starters


# --- Saving ----------------------------------------------------------------------

def _box(conn, game_id):
    """(box for compare_with_box, {source player id: player id}, {source team id: {name: source player id}})."""
    minutes = {}
    for player_id, name, value in conn.execute(
            """SELECT player_id, stat_name, stat_value FROM game_stats WHERE game_id = ? AND entity_type = 'player'
               AND period = 'match' AND stat_name IN ('minutes', 'plus_minus')""", (game_id,)):
        minutes[player_id, name] = value
    box, ids, names = {}, {}, defaultdict(dict)
    for team, player, player_id, name in conn.execute(
            """SELECT t.source_team_id, p.source_player_id, p.id, p.name FROM game_appearances a
               JOIN players p ON p.id = a.player_id JOIN teams t ON t.id = a.team_id WHERE a.game_id = ?""", (game_id,)):
        ids[player] = player_id
        names[team][player] = name
        box[team, player] = (None, minutes.get((player_id, "plus_minus")))
    return box, ids, names, {p: 60 * (minutes.get((i, "minutes")) or 0) for p, i in ids.items()}


def match_players(rotation, names, minutes, known):
    """{NBA player id: our source player id} for one team's rotation: by name, then by surname, then (one or more
    left) by the minutes he played. `known`: ids matched by name before, filled as they are found."""
    played = defaultdict(float)
    people = {}
    for person, name, start, end in rotation:
        played[person] += end - start
        people[person] = normalize_name(name)
    left = {player: normalize_name(name) for player, name in names.items()}
    found = {}

    def take(person, player, sure):
        found[person] = player
        left.pop(player)
        if sure:
            known[person] = player

    for person in people:
        if known.get(person) in left:
            take(person, known[person], True)
    for same in (lambda a, b: a == b,
                 lambda a, b: a.split()[-1:] == b.split()[-1:] or a.split()[:2][-1:] == b.split()[:2][-1:]):
        for person, name in people.items():
            fits = [player for player, other in left.items() if person not in found and same(name, other)]
            rivals = [p for p, other in people.items() if p not in found and same(other, name)]
            if len(fits) == 1 and len(rivals) == 1:
                take(person, fits[0], True)
    for person in people:
        if person not in found:
            fits = [p for p in left if abs(minutes[p] - played[person]) <= MINUTES_ROUNDING + 5]
            if len(fits) == 1:
                take(person, fits[0], False)
    return found


def store_game(conn, game_id, rows, rotation, broken, home_code, away_code, known):
    """Save one game's events and stints (no commit); its pbp_checks row. rotation: read_rotations' for the game."""
    box, player_ids, names, minutes = _box(conn, game_id)
    problems, rotations = [], {}
    for side, code in (("home", home_code), ("away", away_code)):
        stints = rotation.get(side, []) if rotation else []
        matched = match_players(stints, names[code], minutes, known)
        strangers = {name for person, name, _, _ in stints if person not in matched}
        if not stints:
            problems.append(f"{code}: {NO_ROTATION}")
        elif side in broken:
            problems.append(f"{code}: the source's rotation doesn't add up")
        if strangers:
            problems.append(f"{code}: not in the box score: {', '.join(sorted(strangers))}")
        rotations[code] = [(matched[p], start, end) for p, _, start, end in stints if p in matched]
        played = defaultdict(float)
        for player, start, end in rotations[code]:
            played[player] += end - start
        # The box has whole minutes: up to half a minute off is the rounding.
        for player in names[code]:
            box[code, player] = (played[player] + max(0, abs(minutes[player] - played[player]) - MINUTES_ROUNDING),
                                 box[code, player][1])
    store_shots(conn, game_id, rows, player_ids)
    events, starters = build_events(rows, rotations, home_code, away_code)
    return save_events(conn, game_id, events, starters, box, player_ids, home_code, away_code,
                       NBA_QUARTER_SECONDS, problems, "the rotation isn't the box score's", MINUTES_OFF)


def nba_game_id(rows):
    """The NBA's own id of the game, zero-padded as in the rotations; None when the plays don't have it."""
    found = next((row["v3_game_id"] for row in rows if row["v3_game_id"]), None)
    return str(int(float(found))).zfill(10) if found else None


def load_season(conn, year, current=False, download=True, rebuild=False):
    """Store the play-by-play of one season's loaded games that lack it (or their shots), or whose rotation wasn't out yet.
    Returns the pbp_checks rows."""
    todo = {source_id: (game_id, home, away) for source_id, game_id, home, away in conn.execute(
        """SELECT g.source_game_id, g.id, h.source_team_id, a.source_team_id FROM games g
           JOIN teams h ON h.id = g.home_team_id JOIN teams a ON a.id = g.away_team_id
           JOIN seasons s ON s.id = g.season_id
           WHERE s.name = ? AND g.source = ? AND g.status = 'finished'
             AND (? OR g.id NOT IN (SELECT game_id FROM pbp_checks WHERE problems IS NULL OR problems NOT LIKE ?)
                  OR g.id NOT IN (SELECT game_id FROM shot_checks))""",
        (nba.season_label(year), nba.SOURCE, int(rebuild), f"%{NO_ROTATION}%"))}
    if not todo:
        return []
    plays = fetch_plays(year, current, download)
    rotations, broken = read_rotations(nba.fetch_file("rotations", year, current, download))
    checks, known = [], {}
    for source_id, rows in games_of(plays, todo):
        game_id, home, away = todo[source_id]
        nba_id = nba_game_id(rows)
        checks.append(store_game(conn, game_id, rows, rotations.get(nba_id), {side for g, side in broken if g == nba_id},
                                 home, away, known))
        if len(checks) % 50 == 0:
            conn.commit()
    conn.commit()
    return checks


def summary(checks):
    sound = [c for c in checks if not c["problems"]]
    exact = sum(c["plus_minus_mismatches"] == 0 for c in sound)
    return (f"{len(checks)} game(s) stored; lineups sound in {len(sound)}, "
            f"plus-minus equal to the box score's for every player in {exact}")


def main():
    parser = argparse.ArgumentParser(description="Store the NBA's play-by-play and who was on the floor.")
    parser.add_argument("--seasons", nargs="+", help="e.g. 2026-27 (default: this season and the two before)")
    parser.add_argument("--rebuild", action="store_true", help="also games that have it already")
    parser.add_argument("--no-download", action="store_true", help="use the saved files only")
    args = parser.parse_args()
    if not db.has_nba():
        parser.error("the NBA isn't loaded here: run python -m ingestion.nba first.")
    this_year = nba.season_year(nba.current_season()[1])
    years = (sorted(nba.season_year(label) for label in args.seasons) if args.seasons
             else range(this_year - nba.SEASONS_LOADED + 1, this_year + 1))
    conn = db.get_connection(db.NBA)
    try:
        for year in years:
            start = time.time()
            checks = load_season(conn, year, year == this_year, not args.no_download, args.rebuild)
            print(f"NBA {nba.season_label(year)}: {summary(checks)} ({time.time() - start:.0f} s)", flush=True)
            for check in checks:
                if check["problems"]:
                    print(f"  game {check['game_id']}: {check['problems'][:200]}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
