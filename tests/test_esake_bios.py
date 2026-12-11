"""Greek-only players' bios from their esake pages (ingestion/esake_bios.py), on hand-made HTML."""
import pytest

import database.db as db
from database.repositories import save_game_bundle
from database.schema import create_tables
from ingestion import esake, esake_bios

PAGE = """<img src="/skn/player_tile.png" style="background:url('/dat/esakeplayer/ABC123/photo_new_1F2E3D.png') 50% 50%;" />
<table class="player-path-info">
<tr><td class="player-path-number hidden-xs">7</td><td class="player-path-name"><SPAN>DOE</SPAN><BR/>JOHN</td></tr>
</table>
<table>
<tr><td>ΟΜΑΔΑ</td><td>ΔΟΞΑ ΛΕΥΚΑΔΑΣ</td></tr>
<tr><td>ΘΕΣΗ</td><td>{position}</td></tr>
<tr><td>ΗΜ. ΓΕΝΝΗΣΗΣ</td><td>{born}</td></tr>
<tr class="hidden-md"><td>ΧΩΡΑ</td><td>{country}</td></tr>
<tr class="hidden-md"><td>ΥΨΟΣ</td><td>{height}</td></tr>
</table>"""


def page(position="SG", born="22-01-2001", country="ΗΠΑ", height="1,86 μ."):
    return PAGE.format(position=position, born=born, country=country, height=height)


def test_parse_bio():
    assert esake_bios.parse_bio(page()) == {
        "position": "Guard", "jersey": "7", "birth_date": "2001-01-22", "height_cm": 186,
        "country": "United States of America",
        "photo_url": "https://www.esake.gr/dat/esakeplayer/ABC123/photo_new_1F2E3D.png"}


def test_parse_bio_odd_values():
    found = esake_bios.parse_bio(page(position="PF/C", born="31-02-2000", country="ΑΤΛΑΝΤΙΔΑ", height="-"))
    assert found["position"] == "Forward"
    assert "birth_date" not in found and "height_cm" not in found and "country" not in found
    assert found["_country_text"] == "ΑΤΛΑΝΤΙΔΑ"  # reported, so it can be added to COUNTRIES
    assert esake_bios.parse_bio(page(position="C", country="Ελλάδα"))["country"] == "Greece"
    assert "birth_date" not in esake_bios.parse_bio(page(born="24-09-2026"))  # a slip on the page
    assert esake_bios.parse_bio(page(born="01-05-2010"), today=esake_bios.date(2026, 12, 11))["birth_date"] == "2010-05-01"
    assert esake_bios.parse_bio(page(country="Η.Π.Α."))["country"] == "United States of America"


@pytest.fixture()
def league(tmp_path):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path / "bios.db")
    create_tables()
    team = lambda name: {"name": name, "source_team_id": name.upper()}
    for idgame, day in (("G1", "2026-10-01"), ("G2", "2026-11-01")):
        save_game_bundle({
            "source": esake.SOURCE, "source_game_id": idgame, "competition": esake.COMPETITION,
            "season": {"name": "2026-27"}, "home_team": team("Doxa"), "away_team": team("Kolossos"),
            "start_time": f"{day}T17:00:00Z", "home_score": 80, "away_score": 70, "status": "finished",
            "appearances": [{"team": "home", "player": {"name": "John Doe", "source_player_id": "ABC123"}}],
            "stats": [],
        })
    raw = tmp_path / "raw"
    raw.mkdir()
    link = '<a href="/el/action/EsakeplayerView?idplayer=ABC123&mode=1&idteam={t}&idchampionship=99">Doe</a>'
    (raw / "game_G1_mode3.html").write_text(link.format(t="OLD"), encoding="utf-8")
    (raw / "game_G2_mode3.html").write_text(link.format(t="NEW"), encoding="utf-8")
    yield raw
    db.DATABASE_FILE = original


def test_links_come_from_the_latest_game(league):
    conn = db.get_connection()
    assert list(esake_bios.player_links(conn, league).values()) == [("ABC123", "NEW", "99")]
    conn.close()


class FakeEsake:
    """Stands in for requests.get: answers with a page whose number is the team's."""

    def __init__(self):
        self.calls = []

    def __call__(self, url, params, timeout):
        self.calls.append((params["idteam"], params["idchampionship"]))
        number = {"OLD": "7", "NEW": "12", "NEXT": "4"}[params["idteam"]]
        content = page().replace(">7<", f">{number}<").encode("utf-8")
        return type("Response", (), {"content": content, "raise_for_status": lambda self: None})()


def test_fill_downloads_each_page_once(league, monkeypatch):
    fake = FakeEsake()
    monkeypatch.setattr(esake_bios.requests, "get", fake)
    monkeypatch.setattr(esake, "SECONDS_BETWEEN_REQUESTS", 0)
    conn = db.get_connection()
    report = esake_bios.fill_esake_bios(conn, raw_dir=league)
    assert (report["downloaded"], report["filled"], report["failed"]) == (1, 1, [])
    assert fake.calls == [("NEW", "99")]  # his latest box score's team and season
    row = conn.execute("SELECT position, jersey, height_cm, birth_date, country FROM players").fetchone()
    assert row == ("Guard", "12", 186, "2001-01-22", "United States of America")
    again = esake_bios.fill_esake_bios(conn, raw_dir=league)
    assert (again["downloaded"], again["filled"]) == (0, 0)  # saved, nothing changed: no request
    assert len(fake.calls) == 1
    conn.close()


def test_a_new_club_or_season_fetches_once_more(league, monkeypatch):
    fake = FakeEsake()
    monkeypatch.setattr(esake_bios.requests, "get", fake)
    monkeypatch.setattr(esake, "SECONDS_BETWEEN_REQUESTS", 0)
    conn = db.get_connection()
    esake_bios.fill_esake_bios(conn, raw_dir=league)
    # Next season he plays for another club: his latest box score links the new page.
    save_game_bundle({
        "source": esake.SOURCE, "source_game_id": "G3", "competition": esake.COMPETITION,
        "season": {"name": "2027-28"}, "home_team": {"name": "Kolossos", "source_team_id": "KOLOSSOS"},
        "away_team": {"name": "Doxa", "source_team_id": "DOXA"}, "start_time": "2027-10-01T17:00:00Z",
        "home_score": 75, "away_score": 70, "status": "finished",
        "appearances": [{"team": "home", "player": {"name": "John Doe", "source_player_id": "ABC123"}}], "stats": []})
    (league / "game_G3_mode3.html").write_text(
        '<a href="/el/action/EsakeplayerView?idplayer=ABC123&amp;mode=1&amp;idteam=NEXT&amp;idchampionship=100">',
        encoding="utf-8")
    report = esake_bios.fill_esake_bios(conn, raw_dir=league)
    assert (report["downloaded"], report["filled"]) == (1, 1)
    assert fake.calls == [("NEW", "99"), ("NEXT", "100")]
    assert conn.execute("SELECT jersey FROM players").fetchone() == ("4",)  # the newest page wins
    conn.close()


def test_no_download_reads_only_saved_pages(league, monkeypatch):
    monkeypatch.setattr(esake_bios.requests, "get", lambda *a, **k: pytest.fail("no request expected"))
    conn = db.get_connection()
    report = esake_bios.fill_esake_bios(conn, download=False, raw_dir=league)
    assert (report["downloaded"], report["filled"]) == (0, 0)
    conn.close()
