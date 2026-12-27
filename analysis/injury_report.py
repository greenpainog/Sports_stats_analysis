"""One team's lines of the saved Basketnews injury report (the injury_report table).

ingestion/injury_report.py stores the report the injury script saved: every
line, with the report's own status words, round, comment and "new" time. The
preview page shows them next to the injuries table's rows (which the
projections read): the details of each found player, and the players the
report names who have no game here yet.
"""
from dataclasses import dataclass

from analysis.injuries import SOURCE_NAMES, STATUSES
from database.db import NBA


def source_name(source):
    """Who wrote a stored report, as shown after "per"."""
    return {**SOURCE_NAMES, "nba_report": "the NBA's injury report and ESPN"}.get(source, source)


def report_name(competition):
    """The report a league's missing players come from, as shown after "per"."""
    return source_name("nba_report" if competition == NBA else "basketnews")


@dataclass
class ReportLine:
    player_id: int | None  # None: no game here yet
    name: str  # as the report writes it
    position: str | None
    status: str  # ours: analysis.injuries.STATUSES
    status_text: str | None  # the report's: 'Game-time'
    round: str | None  # 'Round 18'
    comment: str | None
    new: bool  # the report's line is new (its first 24 hours)
    reported_at: str
    source: str
    source_url: str


def team_report(conn, team_id, now):
    """The report's lines for one team, worst status first; [] before any report (or table)."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'injury_report'").fetchone():
        return []
    rows = conn.execute(
        """SELECT player_id, name, position, status, status_text, round, comment, new_until, reported_at, source,
                  source_url FROM injury_report WHERE team_id = ?""", (team_id,)).fetchall()
    lines = [ReportLine(player_id, name, position, status, status_text, round_, comment,
                        bool(new_until and new_until > now), reported_at, source, source_url)
             for player_id, name, position, status, status_text, round_, comment, new_until, reported_at, source,
             source_url in rows]
    rank = {status: i for i, status in enumerate(STATUSES)}
    lines.sort(key=lambda line: (rank.get(line.status, len(STATUSES)), line.name))
    return lines
