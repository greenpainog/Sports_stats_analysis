"""Bookmakers' odds: matching a page's teams to our game, keeping odds local, and pricing them against the model.

Uses the hand-made league of tests/test_projections.py. Its game P90 is Lower (home) vs Strong
on 2025-04-08. No real bookmaker page is needed here: a stand-in reader returns what a reader would.
"""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

import analysis.odds as odds
from analysis.odds import OddsError, ParsedPage, Price, bookmaker_for, name_score, store_page, transliterate
from api.main import app
from tests.test_projections import league  # noqa: F401  (the fixture)

URL = "https://www.stoiximan.gr/apodoseis/lower-strong/123/"
NOW = datetime(2025, 4, 7, 12, tzinfo=timezone.utc)


@pytest.fixture
def local_odds(tmp_path, monkeypatch):
    monkeypatch.setattr(odds, "ODDS_DB", tmp_path / "odds" / "odds.db")
    monkeypatch.setattr(odds, "RAW_DIR", tmp_path / "raw" / "odds")
    monkeypatch.delenv("SPORTS_API_KEY", raising=False)
    return tmp_path


def _reader(page):
    return lambda text: page


def test_greek_names_are_transliterated_and_matched():
    assert transliterate("Κολοσσός Ρόδου") == "kolossos rodou"
    assert transliterate("Ολυμπιακός") == "olympiakos" and transliterate("Μπάρτσα") == "bartsa"
    assert name_score("Ολυμπιακός", ["Olympiacos Piraeus"]) > 0.8
    assert name_score("Άρης", ["Aris Thessaloniki"]) > 0.6
    assert name_score("Άρης", ["Panathinaikos AKTOR Athens"]) < 0.6


def test_only_bookmaker_pages_are_taken():
    assert bookmaker_for("https://www.stoiximan.gr/live/") == "stoiximan"
    assert bookmaker_for("https://superbet.gr/odds/x") == "superbet"
    assert bookmaker_for("https://www.bet365.gr/#/AC/") == "bet365"
    with pytest.raises(OddsError):
        bookmaker_for("https://stoiximan.gr.example.com/")
    with pytest.raises(OddsError):
        bookmaker_for("https://basketnews.com/")


def test_without_a_reader_the_page_is_only_saved(league, local_odds, monkeypatch):  # noqa: F811
    monkeypatch.setattr(odds, "READERS", {})
    result = store_page(URL, "Lower - Strong\nΧάντικαπ ...", now=NOW)
    assert result.status == "saved" and result.offer is None and "can't read Stoiximan" in result.message
    saved = list((local_odds / "raw" / "odds" / "stoiximan").iterdir())
    assert len(saved) == 1 and saved[0].read_text(encoding="utf-8").startswith(URL + "\n")
    assert not (local_odds / "odds" / "odds.db").exists()


def test_odds_are_matched_stored_and_priced(league, local_odds, monkeypatch):  # noqa: F811
    # The bookmaker lists Strong first: its "home" prices are our away team's.
    page = ParsedPage("Strong", "Lower", None, [
        Price("game", "handicap", "home", -6.5, 1.85), Price("game", "handicap", "away", 6.5, 1.95),
        Price("game", "total", "over", 150.5, 1.90), Price("game", "total", "under", 150.5, 1.90),
        Price("game", "winner", "home", None, 1.08)])
    monkeypatch.setattr(odds, "READERS", {"stoiximan": _reader(page)})
    result = store_page(URL, "page text", now=NOW)
    assert result.status == "stored" and result.offer.source_game_id == "P90"
    assert result.offer.home_name == "Lower" and result.offer.away_name == "Strong"

    body = TestClient(app).get("/previews/euroleague/P90/projection", params={"handicap": 6.5}).json()
    (offer,) = body["offers"]
    assert offer["bookmaker"] == "Stoiximan" and offer["source_url"] == URL
    by_text = {line["text"]: line for line in offer["lines"]}
    assert set(by_text) == {"Strong -6.5", "Lower +6.5", "Over 150.5", "Under 150.5", "Strong to win"}
    # The same chance as checking the line by hand.
    check = {s["text"]: s["probability"] for s in body["line_checks"][0]["sides"]}
    assert by_text["Lower +6.5"]["probability"] == pytest.approx(check["Lower +6.5"], abs=0.001)
    assert by_text["Strong -6.5"]["implied"] == pytest.approx(1 / 1.85, abs=0.001)
    probabilities = [line["probability"] for line in offer["lines"]]
    assert probabilities == sorted(probabilities, reverse=True)
    assert by_text["Strong to win"]["likely"] is False  # 1.08: the obvious bet the user skips

    # A newer page from the same bookmaker replaces the older odds.
    monkeypatch.setattr(odds, "READERS", {"stoiximan": _reader(ParsedPage("Lower", "Strong", None, [
        Price("game", "handicap", "away", -7.5, 2.0)]))})
    store_page(URL, "newer page text", now=NOW)
    (offer,) = TestClient(app).get("/previews/euroleague/P90/projection").json()["offers"]
    assert [line["text"] for line in offer["lines"]] == ["Strong -7.5"]


def test_a_page_with_no_game_of_ours_is_refused(league, local_odds, monkeypatch):  # noqa: F811
    page = ParsedPage("Κολοσσός Ρόδου", "Άρης", None, [Price("game", "winner", "home", None, 3.7)])
    monkeypatch.setattr(odds, "READERS", {"stoiximan": _reader(page)})
    response = TestClient(app).post("/odds/page", json={"url": URL, "text": "page"})
    assert response.status_code == 400 and "No game of ours" in response.json()["detail"]


def test_odds_are_refused_on_azure(local_odds, monkeypatch):
    monkeypatch.setenv("SPORTS_API_KEY", "secret")
    response = TestClient(app).post("/odds/page", json={"url": URL, "text": "page"},
                                    headers={"X-API-Key": "secret"})
    assert response.status_code == 403
    assert not (local_odds / "raw").exists()


# --- The Stoiximan reader ------------------------------------------------------
# A made-up event in the shape of Stoiximan's page data (window["initial_state"].data.event),
# as seen on a saved Olympiacos - PAOK page: the top box repeats the main lines, the market
# list holds every alternative line in table rows, and unknown markets are skipped.

def _sel(name, price, handicap=0.0, team_id=None):
    return {"id": name, "name": name, "price": price, "handicap": handicap,
            **({"teamId": team_id} if team_id else {})}


STOIXIMAN_EVENT = {
    "participants": [{"name": "Ολυμπιακός", "id": "1"}, {"name": "ΠΑΟΚ", "id": "2"}],
    "startTime": 1797159600000,  # 2026-12-13T11:00:00Z
    "sixPackLayout": {"columns": [
        {"type": "H2HT", "selections": [_sel("Ολυμπιακός", 1.42, team_id="1"), _sel("ΠΑΟΚ", 2.85, team_id="2")]},
        {"type": "FHOT", "selections": [_sel("Ολυμπιακός -5.5", 1.88, -5.5, "1"), _sel("ΠΑΟΚ +5.5", 1.85, 5.5, "2")]},
        {"type": "FTPO", "selections": [_sel("Over 162.5", 1.9, 162.5), _sel("Under 162.5", 1.85, 162.5)]},
    ]},
    "markets": [
        {"type": "FHOT", "selections": [], "tableLayout": {"rows": [
            {"groupSelections": [{"selections": [_sel("Ολυμπιακός -5.5", 1.88, -5.5), _sel("ΠΑΟΚ +5.5", 1.85, 5.5)]}]},
            {"groupSelections": [{"selections": [_sel("Ολυμπιακός -20.5", 7.0, -20.5),
                                                 _sel("ΠΑΟΚ +20.5", 1.06, 20.5)]}]}]}},
        {"type": "OUAO", "selections": [_sel("Over 78.5", 1.85, 78.5), _sel("Under 78.5", 1.83, 78.5)]},
        {"type": "FAHT", "selections": [_sel("Ολυμπιακός -8.5", 3.05, -8.5), _sel("ΠΑΟΚ +8.5", 1.3, 8.5)]},
        {"type": "ARD1", "selections": [_sel("Ισοπαλία", 10.75)]},  # 3-way result: skipped
        {"type": "PLNP", "selections": [_sel("20+", 2.07)]},  # a player's points: skipped
    ],
}


def test_the_stoiximan_reader():
    import json

    from analysis.odds import page_url, read_stoiximan

    page = read_stoiximan(json.dumps({"stoiximan_event": STOIXIMAN_EVENT}))  # what the bookmark sends
    assert (page.home_name, page.away_name, page.start_time) == ("Ολυμπιακός", "ΠΑΟΚ", "2026-12-13T11:00:00Z")
    got = {(p.period, p.kind, p.side, p.line): p.price for p in page.prices}
    assert got == {
        ("game", "winner", "home", None): 1.42, ("game", "winner", "away", None): 2.85,
        ("game", "handicap", "home", -5.5): 1.88, ("game", "handicap", "away", 5.5): 1.85,  # once, not twice
        ("game", "handicap", "home", -20.5): 7.0, ("game", "handicap", "away", 20.5): 1.06,
        ("game", "total", "over", 162.5): 1.9, ("game", "total", "under", 162.5): 1.85,
        ("game", "team_total", "away_over", 78.5): 1.85, ("game", "team_total", "away_under", 78.5): 1.83,
        ("first_half", "handicap", "home", -8.5): 3.05, ("first_half", "handicap", "away", 8.5): 1.3,
    }

    # A page saved with Ctrl+S: the same data inside the HTML, and its own address.
    url = "https://www.stoiximan.gr/apodoseis/olybiakos-paok/96809677/"
    html = ('<html><script type="application/ld+json">{"@context":"http://schema.org","@type":"SportsEvent",'
            f'"name":"Ολυμπιακός - ΠΑΟΚ","url":"{url}"}}</script>'
            f'<script>window["initial_state"] = {json.dumps({"data": {"event": STOIXIMAN_EVENT}})}</script></html>')
    assert len(read_stoiximan(html).prices) == len(page.prices)
    assert page_url(html) == url
    assert read_stoiximan("just some text") is None
