"""Bios of Greek-league-only players from their esake.gr player pages.

The Euroleague people lists (ingestion/bios.py) don't have players who only play
in the Greek league. Their esake page (EsakeplayerView?idplayer=...&mode=1, the
link their name has in a saved box score) shows number, position, birth date,
nationality and height (no weight), and has a photo.

A page is saved per player, team and season (data/raw/esake/players/
player_<idplayer>_<idteam>_<idchampionship>.html), downloaded once, at least 1 s
after the previous esake request, and the bio is read from the saved copy. The
link comes from the player's latest box score, so a new player, a player who
moved club and every returning player in a new season get one new download (on
the day of their first game for that team); anyone else gets none. The newest
page's values replace older ones (a new club often means a new number).

Terms (read again 2026-12-10, www.esake.gr/el/A19800D1; no robots.txt): copies
strictly for personal use with the source cited; anything public needs ESAKE's
written permission. So, like the rest of the Greek data, these bios stay local.

    python -m ingestion.esake_bios              # fetch missing pages, fill bios
    python -m ingestion.esake_bios --no-download
"""
import argparse
import html
import re
import sys
import time
import unicodedata
from datetime import date

import requests

from database import db
from database.schema import create_tables
from ingestion import esake
from ingestion.images import ESAKE_SITE, _ESAKE_PLAYER

PAGE_URL = "https://www.esake.gr/el/action/EsakeplayerView"
_LINK = re.compile(r"EsakeplayerView\?idplayer=(\w+)&(?:amp;)?mode=1&(?:amp;)?idteam=(\w+)&(?:amp;)?idchampionship=(\w+)")
_ROW = re.compile(r"<tr[^>]*>\s*<td>([^<]+)</td>\s*<td>([^<]*)</td>\s*</tr>")
_NUMBER = re.compile(r'class="player-path-number[^"]*">\s*(\w+)\s*<')

# esake's positions -> the Euroleague's three words (combined ones like "PF/C" use the first).
POSITIONS = {"PG": "Guard", "SG": "Guard", "G": "Guard", "SF": "Forward", "PF": "Forward", "F": "Forward",
             "C": "Center"}

# Nationalities as esake writes them (Greek, capitals) -> the Euroleague's English names.
COUNTRIES = {
    "ΕΛΛΑΔΑ": "Greece", "ΗΠΑ": "United States of America", "ΚΑΝΑΔΑΣ": "Canada", "ΓΑΛΛΙΑ": "France",
    "ΓΕΡΜΑΝΙΑ": "Germany", "ΙΤΑΛΙΑ": "Italy", "ΙΣΠΑΝΙΑ": "Spain", "ΣΕΡΒΙΑ": "Serbia", "ΚΡΟΑΤΙΑ": "Croatia",
    "ΣΛΟΒΕΝΙΑ": "Slovenia", "ΜΑΥΡΟΒΟΥΝΙΟ": "Montenegro", "ΒΟΣΝΙΑ": "Bosnia and Herzegovina",
    "ΒΟΣΝΙΑ-ΕΡΖΕΓΟΒΙΝΗ": "Bosnia and Herzegovina", "ΒΟΣΝΙΑ ΕΡΖΕΓΟΒΙΝΗ": "Bosnia and Herzegovina",
    "ΒΟΡΕΙΑ ΜΑΚΕΔΟΝΙΑ": "North Macedonia", "ΒΟΥΛΓΑΡΙΑ": "Bulgaria", "ΡΟΥΜΑΝΙΑ": "Romania",
    "ΤΟΥΡΚΙΑ": "Turkiye", "ΚΥΠΡΟΣ": "Cyprus", "ΑΛΒΑΝΙΑ": "Albania", "ΛΙΘΟΥΑΝΙΑ": "Lithuania",
    "ΛΕΤΟΝΙΑ": "Latvia", "ΕΣΘΟΝΙΑ": "Estonia", "ΦΙΝΛΑΝΔΙΑ": "Finland", "ΦΙΝΛΑΝΔΟΣ": "Finland", "ΣΟΥΗΔΙΑ": "Sweden",
    "ΝΟΡΒΗΓΙΑ": "Norway", "ΔΑΝΙΑ": "Denmark", "ΟΛΛΑΝΔΙΑ": "Netherlands", "ΒΕΛΓΙΟ": "Belgium",
    "ΕΛΒΕΤΙΑ": "Switzerland", "ΑΥΣΤΡΙΑ": "Austria", "ΠΟΛΩΝΙΑ": "Poland", "ΤΣΕΧΙΑ": "Czech Republic",
    "ΣΛΟΒΑΚΙΑ": "Slovakia", "ΟΥΓΓΑΡΙΑ": "Hungary", "ΟΥΚΡΑΝΙΑ": "Ukraine", "ΡΩΣΙΑ": "Russia",
    "ΓΕΩΡΓΙΑ": "Georgia", "ΑΡΜΕΝΙΑ": "Armenia", "ΙΣΡΑΗΛ": "Israel", "ΜΕΓΑΛΗ ΒΡΕΤΑΝΙΑ": "United Kingdom",
    "Μ. ΒΡΕΤΑΝΙΑ": "United Kingdom",
    "ΗΝΩΜΕΝΟ ΒΑΣΙΛΕΙΟ": "United Kingdom", "ΑΓΓΛΙΑ": "United Kingdom", "ΙΡΛΑΝΔΙΑ": "Ireland",
    "ΠΟΡΤΟΓΑΛΙΑ": "Portugal", "ΑΥΣΤΡΑΛΙΑ": "Australia", "ΝΕΑ ΖΗΛΑΝΔΙΑ": "New Zealand",
    "ΒΡΑΖΙΛΙΑ": "Brazil", "ΑΡΓΕΝΤΙΝΗ": "Argentina", "ΜΕΞΙΚΟ": "Mexico", "ΠΟΥΕΡΤΟ ΡΙΚΟ": "Puerto Rico",
    "ΔΟΜΙΝΙΚΑΝΗ ΔΗΜΟΚΡΑΤΙΑ": "Dominican Republic", "ΤΖΑΜΑΙΚΑ": "Jamaica", "ΒΕΝΕΖΟΥΕΛΑ": "Venezuela",
    "ΚΟΥΒΑ": "Cuba", "ΣΕΝΕΓΑΛΗ": "Senegal", "ΝΙΓΗΡΙΑ": "Nigeria", "ΚΑΜΕΡΟΥΝ": "Cameroon", "ΜΑΛΙ": "Mali",
    "ΑΓΚΟΛΑ": "Angola", "ΝΟΤΙΑ ΑΦΡΙΚΗ": "South Africa", "ΑΙΓΥΠΤΟΣ": "Egypt", "ΤΥΝΗΣΙΑ": "Tunisia",
    "ΚΟΓΚΟ": "DR Congo", "ΓΚΑΝΑ": "Ghana", "ΑΚΤΗ ΕΛΕΦΑΝΤΟΣΤΟΥ": "Cote d'Ivoire", "ΓΟΥΙΝΕΑ": "Guinea",
    "ΣΟΥΔΑΝ": "Sudan", "ΝΟΤΙΟ ΣΟΥΔΑΝ": "South Sudan", "ΙΑΠΩΝΙΑ": "Japan", "ΚΙΝΑ": "China",
    "ΦΙΛΙΠΠΙΝΕΣ": "Philippines", "ΙΟΡΔΑΝΙΑ": "Jordan", "ΛΙΒΑΝΟΣ": "Lebanon", "ΙΡΑΝ": "Iran",
    "ΚΑΖΑΚΣΤΑΝ": "Kazakhstan", "ΛΕΥΚΟΡΩΣΙΑ": "Belarus", "ΙΣΛΑΝΔΙΑ": "Iceland", "ΚΟΣΟΒΟ": "Kosovo",
    "ΜΠΑΧΑΜΕΣ": "Bahamas", "ΓΑΛΛΙΚΗ ΓΟΥΙΑΝΑ": "French Guiana", "ΚΟΛΟΜΒΙΑ": "Colombia",
    "ΟΥΡΟΥΓΟΥΑΗ": "Uruguay", "ΠΑΝΑΜΑΣ": "Panama", "ΓΟΥΑΔΕΛΟΥΠΗ": "Guadeloupe", "ΜΑΡΤΙΝΙΚΑ": "Martinique",
    "ΜΑΡΟΚΟ": "Morocco", "ΑΛΓΕΡΙΑ": "Algeria", "ΓΚΑΜΠΟΝ": "Gabon", "ΡΟΥΑΝΤΑ": "Rwanda",
    "Η.Π.Α.": "United States of America", "ΑΝΓΚΟΛΑ": "Angola", "ΜΠΑΡΜΠΑΝΤΟΣ": "Barbados",
    "ΒΡΕΤΑΝΙΚΟΙ ΠΑΡΘΕΝΟΙ ΝΗΣΟΙ": "British Virgin Islands", "ΚΕΝΥΑ": "Kenya", "ΜΠΕΝΙΝ": "Benin", "ΤΣΑΝΤ": "Chad", "ΣΙΕΡΑ ΛΕΟΝΕ": "Sierra Leone",
    "ΛΙΒΕΡΙΑ": "Liberia", "ΜΟΛΔΑΒΙΑ": "Moldova", "ΛΟΥΞΕΜΒΟΥΡΓΟ": "Luxembourg",
}


def _clean(text):
    return " ".join(html.unescape(text).split())


def country_name(text):
    """'ΗΠΑ' or 'Ελλάδα' -> the English name; None for an unknown name (see `unknown_countries`)."""
    plain = "".join(c for c in unicodedata.normalize("NFD", _clean(text)) if not unicodedata.combining(c))
    return COUNTRIES.get(plain.upper())


YOUNGEST = 14  # a birth date that makes him younger is a slip on the page (some say 2025 or 2026)


def parse_bio(page, today=None):
    """{column: value} from a saved player page; values it doesn't show are left out.

    Also 'photo_url' when the page has a photo, and '_country_text' (esake's own
    word) when the nationality isn't in COUNTRIES yet.
    """
    fields = {}
    for label, value in _ROW.findall(page):
        fields.setdefault(_clean(label), _clean(value))
    found = {}
    position = fields.get("ΘΕΣΗ", "").upper()
    if position:
        found["position"] = POSITIONS.get(re.split(r"[/\-, ]", position)[0], position)
    number = _NUMBER.search(page)
    if number:
        found["jersey"] = number.group(1)
    born = re.fullmatch(r"(\d{1,2})-(\d{1,2})-(\d{4})", fields.get("ΗΜ. ΓΕΝΝΗΣΗΣ", ""))
    if born:
        day, month, year = (int(x) for x in born.groups())
        today = today or date.today()
        try:
            born_on = date(year, month, day)
        except ValueError:
            born_on = None
        if born_on and born_on.year <= today.year - YOUNGEST:
            found["birth_date"] = born_on.isoformat()
    height = re.match(r"(\d)[,.](\d{2})", fields.get("ΥΨΟΣ", ""))
    if height and 150 <= int(height.group(1) + height.group(2)) <= 240:
        found["height_cm"] = int(height.group(1) + height.group(2))
    if fields.get("ΧΩΡΑ"):
        country = country_name(fields["ΧΩΡΑ"])
        if country:
            found["country"] = country
        else:
            found["_country_text"] = fields["ΧΩΡΑ"]
    photo = _ESAKE_PLAYER.search(page)
    if photo:
        found["photo_url"] = f"{ESAKE_SITE}/dat/esakeplayer/{photo.group(1)}/{photo.group(2)}"
    return found


def page_path(idplayer, idteam, idchampionship, raw_dir=None):
    """Where the page for this player, team and season (championship) is saved."""
    return (raw_dir or esake.RAW_DIR) / "players" / f"player_{idplayer}_{idteam}_{idchampionship}.html"


def fetch_player_page(idplayer, idteam, idchampionship, download=True, raw_dir=None):
    """The saved page's HTML, downloaded first when missing (None if missing and download=False)."""
    path = page_path(idplayer, idteam, idchampionship, raw_dir)
    if not path.exists():
        if not download:
            return None
        # esake's own request clock, so game pages and player pages together keep 1 s apart.
        wait = esake.SECONDS_BETWEEN_REQUESTS - (time.monotonic() - esake._last_request_time)
        if wait > 0:
            time.sleep(wait)
        try:
            response = requests.get(PAGE_URL, timeout=60, params={
                "idplayer": idplayer, "mode": 1, "idteam": idteam, "idchampionship": idchampionship})
        finally:
            esake._last_request_time = time.monotonic()
        response.raise_for_status()
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".part")
        partial.write_bytes(response.content)
        partial.replace(path)
    return path.read_text(encoding="utf-8")


def player_links(conn, raw_dir=None):
    """{our row id: (idplayer, idteam, idchampionship)} for esake players, from the box score of
    each one's latest saved game (so the link has his latest team)."""
    rows = conn.execute(
        """SELECT p.id, p.source_player_id, g.source_game_id FROM players p
           JOIN game_appearances a ON a.player_id = p.id JOIN games g ON g.id = a.game_id
           WHERE p.source = ? AND g.source = ?
           ORDER BY p.id, g.start_time DESC""", (esake.SOURCE, esake.SOURCE)).fetchall()
    links, pages = {}, {}
    for row_id, idplayer, idgame in rows:
        if row_id in links:
            continue
        if idgame not in pages:
            path = (raw_dir or esake.RAW_DIR) / f"game_{idgame}_mode3.html"
            pages[idgame] = {m[0]: m for m in _LINK.findall(path.read_text(encoding="utf-8"))} if path.exists() else {}
        if idplayer in pages[idgame]:
            links[row_id] = pages[idgame][idplayer]
    return links


BIO_COLUMNS = ("position", "jersey", "height_cm", "birth_date", "country")


def fill_esake_bios(conn, download=True, raw_dir=None):
    """Set every esake player's bio from the page for his latest team and season,
    downloading the pages not saved yet.

    Only esake players are touched (Euroleague players get theirs from ingestion/bios.py),
    and only the values the page shows: a value it leaves out is kept.
    Returns {"downloaded", "filled" (players whose bio changed), "no_link",
             "failed": [(idplayer, error)], "unknown_countries": {esake word: count}}.
    """
    report = {"downloaded": 0, "filled": 0, "no_link": 0, "failed": [], "unknown_countries": {}}
    links = player_links(conn, raw_dir)
    report["no_link"] = conn.execute("SELECT COUNT(*) FROM players WHERE source = ?",
                                     (esake.SOURCE,)).fetchone()[0] - len(links)
    updates = {}
    for row_id, (idplayer, idteam, idchampionship) in sorted(links.items()):
        had_page = page_path(idplayer, idteam, idchampionship, raw_dir).exists()
        try:
            page = fetch_player_page(idplayer, idteam, idchampionship, download, raw_dir)
        except requests.RequestException as error:
            report["failed"].append((idplayer, str(error)))
            continue
        if page is None:
            continue
        report["downloaded"] += not had_page
        values = parse_bio(page)
        unknown = values.pop("_country_text", None)
        if unknown:
            report["unknown_countries"][unknown] = report["unknown_countries"].get(unknown, 0) + 1
        if values:
            updates[row_id] = values
    with conn:
        for row_id, values in updates.items():
            # Column names come from BIO_COLUMNS and photo_url (fixed), values are parameters.
            # The WHERE part skips rows that already have these values, so rowcount is the changes.
            columns = [c for c in (*BIO_COLUMNS, "photo_url") if c in values]
            params = [values[c] for c in columns]
            report["filled"] += conn.execute(
                f"""UPDATE players SET {', '.join(f'{c} = ?' for c in columns)}
                    WHERE id = ? AND source = ? AND ({' OR '.join(f'{c} IS NOT ?' for c in columns)})""",
                params + [row_id, esake.SOURCE] + params).rowcount
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--no-download", action="store_true", help="only read pages saved already")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")  # Greek words on a Windows console
    create_tables()
    conn = db.get_connection()
    try:
        report = fill_esake_bios(conn, download=not args.no_download)
        total, with_bio = conn.execute(
            "SELECT COUNT(*), SUM(birth_date IS NOT NULL OR height_cm IS NOT NULL) FROM players WHERE source = ?",
            (esake.SOURCE,)).fetchone()
    finally:
        conn.close()
    print(f"Downloaded {report['downloaded']} page(s); bios for {with_bio} of {total} Greek-only players.")
    if report["no_link"]:
        print(f"{report['no_link']} player(s) have no player link in a saved box score.")
    for word, count in sorted(report["unknown_countries"].items()):
        print(f"Unknown nationality {word!r} ({count} player(s)): add it to COUNTRIES.")
    for idplayer, error in report["failed"]:
        print(f"FAILED {idplayer}: {error}")


if __name__ == "__main__":
    main()
