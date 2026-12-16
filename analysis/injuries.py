"""Injury reports from Basketnews: read the article's text, match it to players, store it.

The app never fetches Basketnews itself: its Cloudflare check blocks scripts. The
user opens the report in their own browser and clicks the "Send to GreenStats"
bookmark, which hands the article's text and address to the app (the frontend's
/injuries/import page, then POST /injuries). The text is read line by line:

- a line that starts with a team's name ("Olympiacos:") sets the team for the
  lines below it, until the next team;
- a player is found by his full name anywhere, or by his surname alone when it
  belongs to one player of that line's team (or of the team above it);
- the status comes from words on the line ("out", "doubtful", "questionable",
  "game-time decision", "probable", "available"...). A short line with a status
  and no player ("Out:") gives that status to the lines below it. With no status
  word anywhere the player is 'listed': on the report, status unknown.

Candidates are the players of this league in this season or the one before,
plus recent players from other leagues for teams named by the report. Known
Basketnews spelling aliases can include an older player record. When the report
names a team, that team is stored for the injury, even if the player's latest
game here was for another team. A new report replaces the stored injuries of
every team it mentions, so a player who is no longer on that team's list is no
longer shown as injured.
"""
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlparse

from analysis.stat_query import COMPETITIONS, QueryError
from database.aliases import normalize_name, player_name_variants
from database.db import get_connection
from database.schema import INJURIES_TABLE_SQL

STATUSES = ("out", "doubtful", "questionable", "probable", "available", "listed")
MAX_TEXT = 50000  # characters in one report
# Where reports may come from: host -> (source id, name shown, "per Basketnews").
SOURCES = {"basketnews.com": ("basketnews", "Basketnews")}
SOURCE_NAMES = {source: name for source, name in SOURCES.values()}
MAX_NOTE = 200  # characters of the report's line kept as the note
MIN_SURNAME = 3  # shorter surnames ("Ho") are only found with the first name
MIN_TEAM_ALIAS = 4  # shorter team names ("PAO") only count at the start of a line
HEADING_EXTRA_WORDS = 1  # "Out:", "Questionable players": a status and at most this many other words
REPORT_NAME_ALIASES = {"mam jaiteh": ("mouhammadou jaiteh",)}

# Checked in this order: the first status with a phrase on the line wins. The
# specific "out" phrases come first ("not available" is not "available"), and
# the bare "out"/"miss" last, because those also turn up in other sentences.
STATUS_PHRASES = (
    ("out", ("ruled out", "unavailable", "not available", "will not play", "won t play", "will miss",
             "sidelined", "season ending", "out for", "out indefinitely")),
    ("doubtful", ("doubtful", "unlikely to play", "unlikely")),
    ("questionable", ("questionable", "game time decision", "gtd", "day to day", "uncertain", "50 50")),
    ("probable", ("probable", "likely to play", "expected to play")),
    ("available", ("available", "cleared", "will play", "fit to play")),
    ("out", ("out", "miss", "misses", "missing")),
)


@dataclass
class Injury:
    player_id: int
    name: str
    team_id: int
    status: str
    note: str
    reported_at: str
    source: str = "basketnews"
    source_url: str = ""


@dataclass
class ReportResult:
    injuries: list = field(default_factory=list)  # Injury, as stored by this report
    team_ids: list = field(default_factory=list)  # teams whose list it replaced
    ambiguous: list = field(default_factory=list)  # (line, [player names]) for a surname of several players
    unmatched: list = field(default_factory=list)  # lines with no player and no team


@dataclass
class _Player:
    player_id: int
    name: str
    team_id: int
    full: list  # normalized full names ('sasha vezenkov', and 'vezenkov sasha')
    surname: str  # normalized, '' when too short to use alone
    team_ids: set = field(default_factory=set)  # recent teams across leagues


def _contains(text, phrase):
    """Whole words: ' out ' is in ' he is out ', not in ' without '."""
    return f" {phrase} " in text


def status_of(text):
    """The status words on one normalized line say, or None."""
    padded = f" {text} "
    for status, phrases in STATUS_PHRASES:
        if any(_contains(padded, phrase) for phrase in phrases):
            return status
    return None


def _is_heading(text):
    """'Out:' or 'Game-time decision': a status and (almost) nothing else."""
    rest = f" {text} "
    for _, phrases in STATUS_PHRASES:
        for phrase in phrases:
            rest = rest.replace(f" {phrase} ", " ")
    return len(rest.split()) <= HEADING_EXTRA_WORDS


def source_of(url):
    """'basketnews' for an https Basketnews address; QueryError for anything else."""
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower()
    for allowed, (source, _) in SOURCES.items():
        if parsed.scheme == "https" and (host == allowed or host.endswith("." + allowed)):
            return source
    raise QueryError("Only Basketnews reports are read: open the report on basketnews.com first.")


def latest_season(conn, code):
    """The newest season with a loaded game in a league, e.g. '2026-27'; None if none."""
    return conn.execute("""SELECT MAX(s.name) FROM games g JOIN seasons s ON s.id = g.season_id
                           JOIN competitions c ON c.id = s.competition_id
                           WHERE c.source_competition_id = ?""", (code,)).fetchone()[0]


def _previous_season(season):
    start = int(season[:4])
    return f"{start - 1}-{str(start)[2:]}"


def _candidates(conn, code, season):
    """Every player of the league this season or last, at his latest team."""
    rows = conn.execute(
        """SELECT a.player_id, p.name, a.team_id, MAX(g.start_time)
           FROM game_appearances a JOIN games g ON g.id = a.game_id JOIN seasons s ON s.id = g.season_id
           JOIN competitions c ON c.id = s.competition_id JOIN players p ON p.id = a.player_id
           WHERE c.source_competition_id = ? AND s.name IN (?, ?)
           GROUP BY a.player_id""", (code, season, _previous_season(season))).fetchall()
    return [_make_candidate(player_id, name, team_id) for player_id, name, team_id, _ in rows]


def _make_candidate(player_id, name, team_id):
    parts = normalize_name(name).split()
    full = [" ".join(parts)]
    if len(parts) >= 2:
        full.append(" ".join(parts[1:] + parts[:1]))  # 'VEZENKOV, Sasha' style
    variants = player_name_variants(name)
    surname = normalize_name(variants[2]) if len(variants) > 2 else ""
    return _Player(player_id, name, team_id, full, surname if len(surname) >= MIN_SURNAME else "", {team_id})


def _report_candidates(conn, code, season, text):
    """Use this league's players plus recent players from other named report teams."""
    players = {p.player_id: p for p in _candidates(conn, code, season)}
    all_team_ids = {row[0] for row in conn.execute("SELECT id FROM teams").fetchall()}
    all_aliases = _team_aliases(conn, all_team_ids)

    report_team_ids = set()
    for raw in text.splitlines():
        norm = normalize_name(" ".join(raw.split()))
        if norm:
            team_id, starts = _line_team(norm, all_aliases)
            if team_id is not None and starts:
                report_team_ids.add(team_id)

    for other_code in COMPETITIONS.values():
        if other_code == code:
            continue
        other_season = latest_season(conn, other_code)
        if other_season is None:
            continue
        for candidate in _candidates(conn, other_code, other_season):
            if candidate.team_id not in report_team_ids:
                continue
            existing = players.get(candidate.player_id)
            if existing:
                existing.team_ids.add(candidate.team_id)
            else:
                players[candidate.player_id] = candidate

    normalized_text = f" {normalize_name(text)} "
    for canonical_name, report_names in REPORT_NAME_ALIASES.items():
        if not any(_contains(normalized_text, normalize_name(name)) for name in report_names):
            continue
        row = conn.execute(
            """SELECT a.player_id, p.name, a.team_id, MAX(g.start_time)
               FROM game_appearances a JOIN games g ON g.id = a.game_id
               JOIN players p ON p.id = a.player_id
               WHERE lower(p.name) = ? GROUP BY a.player_id
               ORDER BY MAX(g.start_time) DESC LIMIT 1""",
            (canonical_name,),
        ).fetchone()
        if row and row[0] not in players:
            players[row[0]] = _make_candidate(row[0], row[1], row[2])

    return list(players.values()), report_team_ids


def _team_aliases(conn, team_ids):
    """(normalized alias, team id), longest first, for the teams the players play for."""
    if not team_ids:
        return []
    marks = ",".join("?" * len(team_ids))
    rows = conn.execute(f"SELECT id, name FROM teams WHERE id IN ({marks})", list(team_ids)).fetchall()
    rows += conn.execute(f"SELECT team_id, alias FROM team_aliases WHERE team_id IN ({marks})",
                         list(team_ids)).fetchall()
    aliases = {(normalize_name(alias), tid) for tid, alias in rows if normalize_name(alias)}
    return sorted(aliases, key=lambda pair: -len(pair[0]))


def _line_team(text, aliases):
    """(team id named on the line or None, whether the line starts with it)."""
    padded = f" {text} "
    for alias, tid in aliases:
        if text == alias or text.startswith(alias + " "):
            return tid, True
    for alias, tid in aliases:
        if len(alias) >= MIN_TEAM_ALIAS and _contains(padded, alias):
            return tid, False
    return None, False


def parse_report(text, players, aliases):
    """Read a report: ([(player, status, line)], ambiguous, unmatched, team ids it names).

    players: _Player candidates; aliases: (normalized alias, team id), longest first.
    """
    found, ambiguous, unmatched, teams = {}, [], [], set()
    context_team, context_status = None, None
    by_full = {}
    by_surname = {}
    for p in players:
        names = [*p.full, *REPORT_NAME_ALIASES.get(normalize_name(p.name), ())]
        for name in names:
            by_full.setdefault(name, []).append(p)
        if p.surname:
            by_surname.setdefault(p.surname, []).append(p)

    for raw in text.splitlines():
        line = " ".join(raw.split())
        norm = normalize_name(line)
        if not norm:
            continue
        line_team, starts = _line_team(norm, aliases)
        if starts:
            context_team, context_status = line_team, None
        team = line_team if starts or context_team is None else context_team
        if line_team:
            teams.add(line_team)

        rest = f" {norm} "
        matched = []
        matched_ids = set()
        # Full names first. Prefer a player already assigned to the report's team;
        # if the only known player is assigned to an old team, keep that player ID
        # but use the report team for this injury record.
        for name, owners in sorted(by_full.items(), key=lambda item: -len(item[0])):
            if not _contains(rest, name):
                continue
            owners = list({p.player_id: p for p in owners}.values())
            team_owners = [p for p in owners if team in p.team_ids] if team is not None else []
            if team_owners:
                owners = team_owners
            if len(owners) == 1:
                player = owners[0]
                matched.append((player, team or player.team_id))
                matched_ids.add(player.player_id)
            elif len(owners) > 1:
                ambiguous.append((line, sorted({p.name for p in owners})))
            rest = rest.replace(f" {name} ", " # ")
        for surname, owners in by_surname.items():
            if not _contains(rest, surname):
                continue
            owners = [p for p in owners if p.player_id not in matched_ids]
            team_owners = [p for p in owners if team in p.team_ids] if team is not None else []
            if team_owners:
                owners = team_owners
            if len(owners) == 1:
                player = owners[0]
                matched.append((player, team or player.team_id))
                matched_ids.add(player.player_id)
            elif len(owners) > 1:
                ambiguous.append((line, sorted({p.name for p in owners})))

        status = status_of(norm)
        if not matched:
            if status and _is_heading(norm):
                context_status = status
            elif not line_team:
                unmatched.append(line)
            continue
        for p, matched_team_id in matched:
            found[p.player_id] = (p, matched_team_id, status or context_status or "listed", line[:MAX_NOTE])
            teams.add(matched_team_id)
    return list(found.values()), ambiguous, unmatched, teams


def store_report(competition, season, text, source_url, now=None):
    """Store the injuries in a report's text; the ReportResult.

    competition: 'euroleague', 'eurocup' or 'greek_league' (whose players are looked for).
    season: e.g. '2026-27'; None for the league's newest loaded season.
    source_url: the article's address (only Basketnews is accepted).
    now: ISO UTC time (tests); the current time by default.
    """
    if competition not in COMPETITIONS:
        raise QueryError(f"competition must be one of {', '.join(COMPETITIONS)}.")
    if season is not None and not re.fullmatch(r"\d{4}-\d{2}", season):
        raise QueryError("season must look like 2026-27.")
    source = source_of(source_url)
    if len(text) > MAX_TEXT:
        raise QueryError(f"The report is too long (more than {MAX_TEXT} characters).")
    now = now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = get_connection()
    try:
        conn.execute(INJURIES_TABLE_SQL)
        season = season or latest_season(conn, COMPETITIONS[competition])
        if season is None:
            raise QueryError(f"No {competition} games are loaded yet.")
        players, report_team_ids = _report_candidates(conn, COMPETITIONS[competition], season, text)
        candidate_team_ids = set(report_team_ids)
        for player in players:
            candidate_team_ids.update(player.team_ids or {player.team_id})
        aliases = _team_aliases(conn, candidate_team_ids)
        found, ambiguous, unmatched, teams = parse_report(text, players, aliases)
        result = ReportResult(team_ids=sorted(teams), ambiguous=ambiguous, unmatched=unmatched)
        with conn:
            for tid in teams:
                conn.execute("DELETE FROM injuries WHERE team_id = ?", (tid,))
            for p, team_id, status, note in found:
                conn.execute("INSERT OR REPLACE INTO injuries (player_id, team_id, status, note, reported_at, "
                             "source, source_url) VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (p.player_id, team_id, status, note, now, source, source_url))
                result.injuries.append(Injury(p.player_id, p.name, team_id, status, note, now, source, source_url))
        result.injuries.sort(key=lambda i: (STATUSES.index(i.status), i.name))
        return result
    finally:
        conn.close()


def team_injuries(conn, team_id):
    """The stored injuries of one team, worst status first."""
    conn.execute(INJURIES_TABLE_SQL)
    rows = conn.execute(
        """SELECT i.player_id, p.name, i.team_id, i.status, i.note, i.reported_at, i.source, i.source_url
           FROM injuries i JOIN players p ON p.id = i.player_id WHERE i.team_id = ?""", (team_id,)).fetchall()
    injuries = [Injury(*row) for row in rows]
    injuries.sort(key=lambda i: (STATUSES.index(i.status) if i.status in STATUSES else len(STATUSES), i.name))
    return injuries


def clear_team(team_id):
    """Forget one team's injuries; how many rows went."""
    conn = get_connection()
    try:
        conn.execute(INJURIES_TABLE_SQL)
        with conn:
            return conn.execute("DELETE FROM injuries WHERE team_id = ?", (team_id,)).rowcount
    finally:
        conn.close()
