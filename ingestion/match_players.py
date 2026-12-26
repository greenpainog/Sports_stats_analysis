"""Find the Greek league's players among the Euroleague's and EuroCup's.

esake.gr writes most names in Greek letters, foreign ones by ear ('ΤΖΕΪΜΣ ΝΑΝΑΛΙ' is James
Nunnally), so names alone don't decide. Each pair is judged on:

- how alike the two names sound (sound_key: Kiontre Kenenti and Keondre Kennedy are the same);
- the birth date: esake's player pages (ingestion/esake_bios.py) and the Euroleague's people lists;
- a season both sources have him at the same club.

match() returns the pairs that are certain enough to link, and those a person should look at.
Reads only the database and saved files.
"""
import collections
import difflib
import re

from database.aliases import normalize_name
from ingestion import bios, esake, esake_bios, euroleague
from ingestion.images import _seasons

# Spellings that sound the same, applied in this order to a normalized name.
_SOUNDS = (("ch", "x"), ("gk", "g"), ("gg", "g"), ("mp", "b"), ("nt", "d"), ("ts", "c"), ("tz", "j"), ("ou", "u"),
           ("ei", "i"), ("oi", "i"), ("ai", "e"), ("ph", "f"), ("th", "t"), ("ck", "k"), ("w", "u"), ("y", "i"),
           ("j", "g"), ("h", ""), ("v", "b"), ("c", "k"), ("q", "k"), ("z", "s"))
# Greek first names that both sources shorten in their own way.
_FIRST_NAMES = {"giannis": "ioannis", "giorgos": "georgios", "kostas": "konstantinos", "dimitris": "dimitrios",
                "nikos": "nikolaos", "michalis": "michail", "vaggelis": "evangelos", "vangelis": "evangelos",
                "thanasis": "athanasios", "thodoris": "theodoros", "manolis": "emmanouil", "stelios": "stylianos",
                "vasilis": "vasileios", "vassilis": "vasileios", "lefteris": "eleftherios", "panos": "panagiotis",
                "stavros": "stavros", "alexis": "alexandros", "alekos": "alexandros", "stratos": "efstratios",
                "stathis": "efstathios", "pantelis": "panteleimon", "sakis": "athanasios", "makis": "gerasimos"}

ALIKE = 0.62  # enough with the very same birth date (checked by hand: 1 of 126 weak pairs was wrong, see NOT_THE_SAME_PLAYER)
CLOSE_NAME = 0.80
CLUB_NAME = 0.88  # enough with the same club in the same season
SAME_NAME = 0.93


def sound_key(name):
    words = normalize_name(name).split()
    text = " ".join(_FIRST_NAMES.get(word, word) for word in words)
    for spelling, sound in _SOUNDS:
        text = text.replace(spelling, sound)
    return re.sub(r"(.)\1", r"\1", text)


def name_likeness(a, b):
    """0-1, on the sound keys: the whole names, or the surnames alone (esake's first names vary more)."""
    a, b = a.split(), b.split()
    whole = difflib.SequenceMatcher(None, " ".join(a), " ".join(b)).ratio()
    swapped = difflib.SequenceMatcher(None, " ".join(sorted(a)), " ".join(sorted(b))).ratio()
    return max(whole, swapped)


def compare_birth_dates(a, b):
    """'same', 'near' (only the year, or only the day and month: the sources mistype and swap parts),
    'different', or None when one is unknown."""
    if not a or not b:
        return None
    if a == b:
        return "same"
    return "near" if a[:4] == b[:4] or a[5:] == b[5:] else "different"


def esake_birth_dates(raw_dir=None):
    """{esake player id: birth date} from the saved player pages, newest page last."""
    found = {}
    folder = (raw_dir or esake.RAW_DIR) / "players"
    for path in sorted(folder.glob("player_*.html"), key=lambda p: p.stat().st_mtime):
        born = esake_bios.parse_bio(path.read_text(encoding="utf-8")).get("birth_date")
        if born:
            found[path.stem.split("_")[1]] = born
    return found


def european_birth_dates(conn):
    found = {}
    for competition, season in _seasons(conn):
        for code, values in bios.euroleague_bios(competition, season).items():
            if values.get("birth_date"):
                found[code] = values["birth_date"]
    return found


def _club_seasons(conn, source):
    """{player row id: {(season, club row id)}}."""
    found = collections.defaultdict(set)
    for player, season, team in conn.execute(
            """SELECT DISTINCT a.player_id, s.name, a.team_id FROM game_appearances a
               JOIN players p ON p.id = a.player_id JOIN games g ON g.id = a.game_id
               JOIN seasons s ON s.id = g.season_id WHERE p.source = ?""", (source,)):
        found[player].add((season, team))
    return found


def judge(likeness, dates, together):
    """'link', 'look' or None for one pair: how alike the names sound, compare_birth_dates(), same club and season."""
    if dates == "same":
        return "link" if likeness >= ALIKE else None
    if dates == "different":
        return "look" if together and likeness >= SAME_NAME else None
    if together and likeness >= CLOSE_NAME:
        return "link" if likeness >= CLUB_NAME or dates == "near" else "look"
    if likeness >= SAME_NAME:
        return "link" if dates == "near" else "look"
    return None


def match(conn, greek_born=None, european_born=None):
    """(links, looks): lists of dicts with greek_id, esake_id, greek_name, european_id, code, european_name,
    likeness, born (esake, Euroleague) and together. A Greek player whose best two pairs are equally good is a look."""
    greek_born = esake_birth_dates() if greek_born is None else greek_born
    european_born = european_birth_dates(conn) if european_born is None else european_born
    greek_clubs, european_clubs = _club_seasons(conn, esake.SOURCE), _club_seasons(conn, euroleague.SOURCE)
    european = [(i, code, name, sound_key(name)) for i, code, name in conn.execute(
        "SELECT id, source_player_id, name FROM players WHERE source = ?", (euroleague.SOURCE,))]
    by_date = collections.defaultdict(list)
    for entry in european:
        by_date[european_born.get(entry[1])].append(entry)
    links, looks = [], []
    for greek_id, esake_id, name in conn.execute(
            "SELECT id, source_player_id, name FROM players WHERE source = ? ORDER BY id", (esake.SOURCE,)).fetchall():
        if esake_id in esake.NOT_THE_SAME_PLAYER:
            continue
        key, born = sound_key(name), greek_born.get(esake_id)
        same_day = {e[0] for e in by_date.get(born, [])} if born else set()
        found = []
        matcher = difflib.SequenceMatcher(None, "", " ".join(sorted(key.split())))
        for european_id, code, european_name, european_key in european:
            if european_id not in same_day:  # the quick checks are upper bounds, so nothing is lost
                matcher.set_seq1(" ".join(sorted(european_key.split())))
                if matcher.real_quick_ratio() < CLOSE_NAME or matcher.quick_ratio() < CLOSE_NAME:
                    continue
            likeness = name_likeness(key, european_key)
            dates = compare_birth_dates(born, european_born.get(code))
            together = bool(greek_clubs[greek_id] & european_clubs[european_id])
            verdict = judge(likeness, dates, together)
            if verdict:
                found.append((verdict, (dates == "same", together, dates == "near", likeness), dict(
                    greek_id=greek_id, esake_id=esake_id, greek_name=name, european_id=european_id, code=code,
                    european_name=european_name, likeness=round(likeness, 2),
                    born=(born, european_born.get(code)), together=together)))
        if not found:
            continue
        found.sort(key=lambda f: f[1], reverse=True)
        best = found[0]
        tied = len(found) > 1 and found[1][1][:3] == best[1][:3] and found[1][1][3] > best[1][3] - 0.05
        (links if best[0] == "link" and not tied else looks).append(best[2] | {"others": [
            f"{f[2]['european_name']} ({f[2]['code']})" for f in found[1:3]]})
    return links, looks
