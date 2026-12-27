"""Load the Basketnews injury reports (Euroleague and Greek League) from the file the injury script saves.

The user's injury script (scripts/injuries.py) saves the report's table as
scripts/injuries.json: one entry per line of the report, with its team,
position, player, status ('Out', 'Doubtful', 'Uncertain', 'Game-time',
'Expected', 'Ready'), round, comment and a "New" label for 24 hours. This
module only reads that file; it never fetches anything. An entry's "competition"
says its league (none: the Euroleague) and "source_url" its page on Basketnews.

Players are found with the injury parser's own matcher (analysis.injuries:
the report's team first, players of other leagues of a named club, known
alternate names). Then, in one transaction:

- injury_report gets the whole report, every line, found or not (a player with
  no game here yet has player_id NULL, so the page can still list him);
- injuries (what the projections read) gets each found player: the report
  replaces the lists of the teams it names, and of those on the last report
  that it no longer names (nobody injured there now).

The file's time (when the script saved it) is the report's time.

    python -m ingestion.injury_report            # load scripts/injuries.json
    python -m ingestion.injury_report --upload   # and send the database to Azure
"""
import argparse
import json
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from analysis.injuries import (MAX_NOTE, _line_team, _report_candidates, _team_aliases, latest_season,
                               parse_report, status_of)
from analysis.stat_query import COMPETITIONS
from database.aliases import normalize_name
from database.db import get_connection
from database.schema import INJURIES_TABLE_SQL, INJURY_REPORT_TABLE_SQL

log = logging.getLogger(__name__)

PROJECT = Path(__file__).resolve().parent.parent
REPORT_FILE = PROJECT / "scripts" / "injuries.json"
BASKETNEWS = "https://basketnews.com/"
REPORT_URL = "https://basketnews.com/news-212393-euroleague-injury-report-updated.html"
SOURCE = "basketnews"

# The report's status words -> ours (analysis.injuries.STATUSES). Anything else goes through the
# parser's own status words, and 'listed' (on the report, status unknown) if none fits.
STATUS_WORDS = {
    "out": "out", "out for season": "out",
    "doubtful": "doubtful",
    "uncertain": "questionable", "game time": "questionable", "questionable": "questionable",
    "expected": "probable", "probable": "probable",
    "ready": "available", "available": "available",
}


@dataclass
class LoadResult:
    reported_at: str
    lines: int = 0  # entries in the file
    found: int = 0  # of them, players found in our database
    teams: list = field(default_factory=list)  # team ids whose lists were replaced
    not_found: list = field(default_factory=list)  # "Team: Player" with no player here
    ambiguous: list = field(default_factory=list)  # (line, [names]) not stored as found
    unknown_teams: list = field(default_factory=list)  # the report's team names we don't know (skipped)


def our_status(text):
    """'Game-time' -> 'questionable'; 'listed' when the words say nothing we know."""
    words = normalize_name(text or "")
    return STATUS_WORDS.get(words) or status_of(words) or "listed"


def _text(value):
    """The file's value as text: '' for empty cells (pandas writes NaN as null or 'nan')."""
    text = "" if value is None else str(value).strip()
    return "" if text.lower() in ("nan", "none") else text


def _one_player(line, players, team_id):
    """The player a report line names, when the parser found several on it: a surname can belong to
    someone else ("Gabriel Lundberg": Iffe Lundberg of this team, and Wenyen Gabriel of another). His
    full name wins, then the one of this team; None if that still leaves more than one."""
    if len(players) == 1:
        return players[0]
    text = f" {normalize_name(line)} "
    for keep in (lambda p: any(f" {name} " in text for name in p.full),
                 lambda p: team_id in (p.team_ids or {p.team_id})):
        kept = [p for p in players if keep(p)]
        if len(kept) == 1:
            return kept[0]
    return None


def read_file(path=REPORT_FILE):
    """(entries, saved at ISO UTC) from the injury script's file."""
    path = Path(path)
    entries = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(entries, list):
        raise ValueError(f"{path} should hold a list of report lines")
    saved = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return entries, saved


def _page(entry):
    """The entry's own page on Basketnews; the Euroleague report when it names none (or another site)."""
    url = _text(entry.get("source_url"))
    return url if url.startswith(BASKETNEWS) else REPORT_URL


def _find_players(conn, competition, by_team, team_ids, result):
    """{(team id, report line): player id} for one league's part of the report; ambiguous lines go in result."""
    season = latest_season(conn, COMPETITIONS[competition])
    if season is None:
        raise ValueError(f"No {competition} games are loaded yet.")
    # The candidates come from the league's whole report (a team line, then its players), as the script's
    # dry run does; then each team is read on its own, knowing only its own names, so a player whose name
    # starts like another club's ("Bar Timor": BAR is Barcelona) stays with his team.
    texts = {team: "\n".join([f"{team}:", *(_text(row.get("player")) for row in rows)])
             for team, rows in by_team.items()}
    candidates, _ = _report_candidates(conn, COMPETITIONS[competition], season, "\n".join(texts.values()))
    player_by = {}
    for team, text in texts.items():
        team_id = team_ids[team]
        aliases = [(normalize_name(team), team_id), *_team_aliases(conn, {team_id})]
        found, ambiguous, _, _ = parse_report(text, candidates, aliases)
        result.ambiguous += ambiguous
        by_line = defaultdict(list)
        for p, _, _, line in found:
            by_line[line].append(p)
        for line, players in by_line.items():
            player = _one_player(line, players, team_id)
            if player is None:
                result.ambiguous.append((line, sorted(p.name for p in players)))
            else:
                player_by[(team_id, line)] = player.player_id
    return player_by


def load(entries, reported_at, conn=None):
    """Store one saved report (entries as in scripts/injuries.json), every league in it; the LoadResult."""
    own = conn is None
    conn = conn or get_connection()
    try:
        conn.execute(INJURIES_TABLE_SQL)
        conn.execute(INJURY_REPORT_TABLE_SQL)
        result = LoadResult(reported_at=reported_at, lines=len(entries))

        by_team = defaultdict(list)  # (league, team name) -> its lines
        for entry in entries:
            team, player = _text(entry.get("team")), _text(entry.get("player"))
            competition = _text(entry.get("competition")) or "euroleague"
            if competition not in COMPETITIONS:
                raise ValueError(f"Unknown league in the injury report: {competition}")
            if team and player:
                by_team[competition, team].append(entry)

        # The report's teams, by the same team names the parser knows.
        all_aliases = _team_aliases(conn, {row[0] for row in conn.execute("SELECT id FROM teams")})
        team_ids = {}
        for team in dict.fromkeys(name for _, name in by_team):
            # 'Kosner Baskonia' isn't one of our names, but holds one ('Baskonia').
            team_id, _ = _line_team(normalize_name(team), all_aliases)
            if team_id is None:
                result.unknown_teams.append(team)
            else:
                team_ids[team] = team_id

        player_by = {}
        for competition in dict.fromkeys(league for league, _ in by_team):
            named = {team: rows for (league, team), rows in by_team.items() if league == competition and team in team_ids}
            player_by.update(_find_players(conn, competition, named, team_ids, result))

        report_rows, injury_rows = [], {}
        for (competition, team), rows in by_team.items():
            team_id = team_ids.get(team)
            if team_id is None:
                continue
            for row in rows:
                name = _text(row.get("player"))
                player_id = player_by.get((team_id, " ".join(name.split())[:MAX_NOTE]))
                status_text = _text(row.get("status"))
                status = our_status(status_text)
                comment = _text(row.get("comments"))
                report_rows.append((competition, team_id, player_id, name, _text(row.get("position")) or None,
                                    status, status_text or None, _text(row.get("round")) or None, comment or None,
                                    _text(row.get("new_until_utc")) or None, reported_at, SOURCE, _page(row)))
                if player_id is None:
                    result.not_found.append(f"{team}: {name}")
                else:
                    injury_rows[player_id] = (player_id, team_id, status, comment or status_text or name,
                                              reported_at, SOURCE, _page(row))
        result.found = len(injury_rows)
        result.teams = sorted(set(team_ids.values()))

        # A team on the last report and not on this one has nobody injured now: its rows go too.
        before = {row[0] for row in conn.execute("SELECT DISTINCT team_id FROM injury_report")}
        with conn:
            conn.execute("DELETE FROM injury_report")  # the file is the whole report, every league
            conn.executemany(
                """INSERT INTO injury_report (competition, team_id, player_id, name, position, status, status_text,
                   round, comment, new_until, reported_at, source, source_url)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", report_rows)
            for team_id in before | set(result.teams):
                conn.execute("DELETE FROM injuries WHERE team_id = ?", (team_id,))
            conn.executemany(
                """INSERT OR REPLACE INTO injuries (player_id, team_id, status, note, reported_at, source, source_url)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""", list(injury_rows.values()))
        return result
    finally:
        if own:
            conn.close()


def load_file(path=REPORT_FILE):
    """Load the saved report if there is one; the LoadResult, or None without a file."""
    if not Path(path).exists():
        log.info("Injury report: no %s yet", path)
        return None
    entries, saved = read_file(path)
    result = load(entries, saved)
    log.info("Injury report of %s: %d of %d lines found, %d team(s)", saved, result.found, result.lines,
             len(result.teams))
    if result.not_found:
        log.info("  Not in our database yet: %s", "; ".join(result.not_found))
    for line, names in result.ambiguous:
        log.warning("  Ambiguous: %r could be %s", line, " or ".join(names))
    if result.unknown_teams:
        log.warning("  Unknown teams (skipped): %s", "; ".join(result.unknown_teams))
    return result


def main():
    parser = argparse.ArgumentParser(description="Load the injury report the injury script saved.")
    parser.add_argument("--file", default=str(REPORT_FILE), help="the saved report (default: scripts/injuries.json)")
    parser.add_argument("--upload", action="store_true", help="then send the database to Azure")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if load_file(args.file) is None:
        return
    if args.upload:
        from ingestion import azure_upload
        log.info("Azure upload: %s", azure_upload.publish())


if __name__ == "__main__":
    main()
