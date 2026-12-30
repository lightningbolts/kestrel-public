"""K-153 Rhode Island parsers, on fixtures recorded once from the legislature's own hosts
(decision 0187, rule 14).

tests/fixtures/ri_rilegislature was recorded on 2026-11-27 with
`python -m kestrel_ingest.adapters.ri_rilegislature.record`: both chambers' 2026 session day
lists; the House day of March 3 and the Senate days of March 3, April 14 and November 5 with
every report they link to; two House reports of June 11 whose bill reference the page cuts
short; and the 2026 House and Senate text indexes. No test calls the source.
"""

from __future__ import annotations

import gzip
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from kestrel_ingest.adapters.ri_rilegislature.live import Roster, doc_from
from kestrel_ingest.adapters.ri_rilegislature.parse import (
    POSITIONS,
    BillRef,
    ShapeChanged,
    bill_ref,
    motion_kind,
    parse_day,
    parse_days,
    parse_report,
    parse_text_index,
    surname,
    version_label,
    version_snap,
    vote_snap,
)
from kestrel_ingest.adapters.ri_rilegislature.urls import text_index_url
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.precedence import doc_name

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ri_rilegislature"
EASTERN = ZoneInfo("America/New_York")


def body(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.html.gz").read_bytes())


def reports() -> list[tuple[str, int]]:
    out = []
    for f in sorted(FIXTURES.glob("report-*.html.gz")):
        _, house, rid = f.name.split(".")[0].split("-")
        out.append((house, int(rid)))
    return out


def test_session_day_lists() -> None:
    house = parse_days(body("list-House"))["House"]
    senate = parse_days(body("list-Senate"))["Senate"]
    assert (len(house), house[0], house[-1]) == (45, date(2026, 1, 6), date(2026, 6, 11))
    # The Senate sat once in November 2026, after the regular session.
    assert (len(senate), senate[-1]) == (44, date(2026, 11, 5))
    with pytest.raises(ShapeChanged):
        parse_days(b"<html>maintenance</html>")


def test_day_cards() -> None:
    cards = parse_day(body("day-Senate-20260414"), "Senate")
    assert [c.report_id for c in cards] == [17422, 17423, 17424, 17425, 17426, 17427]
    assert [c.calendar for c in cards[:3]] == ["ROLL CALL", "CONSENT CALENDAR", "CALENDAR"]
    assert [c.bill for c in cards[:2]] == [None, None]  # attendance and the consent calendar
    first = cards[2]
    assert first.bill == BillRef(2026, "S", 2955) and first.item == "ITEM 1 2026-S 2955"
    assert first.title == "RELATING TO CRIMINAL OFFENSES -- SEXUAL ASSAULT"
    assert first.motion == "Passage" and first.chamber_id == "ri-upper"
    house = parse_day(body("day-House-20260303"), "House")
    assert [(c.report_id, c.bill) for c in house] == [
        (22412, None),
        (22413, BillRef(2026, "H", 7373)),
    ]
    with pytest.raises(ShapeChanged):
        parse_day(body("day-House-20260303"), "Senate")  # a House card on a Senate page


def test_a_reference_the_page_cut_short_names_no_bill() -> None:
    # 'ITEM 14 2525 SUB A as amended': the year and chamber fell off a long reference, on the
    # day page and on the report alike, so Kestrel does not guess the chamber.
    assert bill_ref("ITEM 14 2525 SUB A as amended") is None
    assert bill_ref("ITEM 30 7532 SUB B as amended") is None
    assert bill_ref("ITEM 16 2026-S 2906 SUB A") == BillRef(2026, "S", 2906)
    assert bill_ref("ITEM 26 2026-H 7437 as amended") == BillRef(2026, "H", 7437)


@pytest.mark.parametrize(("house", "report_id"), reports())
def test_every_report_adds_up(house: str, report_id: int) -> None:
    """Vote sums (AGENTS.md section 6): the casts by position equal the printed tallies."""
    report = parse_report(body(f"report-{house}-{report_id}"), house, report_id)
    assert len(report.casts) == (75 if house == "House" else 38)
    card = parse_day(body("day-Senate-20260414"), "Senate")[2]
    snap = vote_snap(card, report, {})
    assert counts_match(snap) is True
    assert {c.position for c in snap.casts} <= set(POSITIONS.values())


def test_a_report() -> None:
    report = parse_report(body("report-Senate-17424"), "Senate", 17424)
    assert report.sequence == 104
    assert report.voted_at == datetime(2026, 4, 14, 16, 19, 34, tzinfo=EASTERN)
    assert report.tallies == {"aye": 31, "nay": 0, "not_voting": 6, "present": 1}
    codes = dict(report.casts)
    assert codes["Bissaillon"] == "R"  # recused: present, not voting (decision 0187)
    assert codes["Madam President"] == "Y"
    card = parse_day(body("day-Senate-20260414"), "Senate")[2]
    snap = vote_snap(card, report, {"LaMountain": "p-1"})
    assert snap.source_key == "ri-rilegislature:S:17424"
    assert snap.voted_on == date(2026, 4, 14) and snap.motion == "Passage ITEM 1 2026-S 2955"
    assert (snap.motion_kind, snap.direction, snap.threshold, snap.result) == (
        "passage",
        1,
        "other",
        None,
    )
    assert Counter(c.position for c in snap.casts)["present"] == 1
    assert [c.person_id for c in snap.casts if c.name_raw == "LaMountain"] == ["p-1"]
    with pytest.raises(ShapeChanged):
        parse_report(body("report-Senate-17424"), "House", 17424)


def test_the_date_is_rhode_islands_own() -> None:
    """Rule 7: a roll call at 6:08 PM Eastern on June 11 is June 11, not June 12 in UTC."""
    report = parse_report(body("report-House-23042"), "House", 23042)
    assert report.voted_at.utcoffset() is not None
    assert report.voted_on == date(2026, 6, 11)
    assert report.voted_at.astimezone(ZoneInfo("UTC")).date() == date(2026, 6, 11)


def test_motion_kinds() -> None:
    assert motion_kind("PASSAGE IN CONCURRENCE") == "passage"
    assert motion_kind("PASSAGE PASSAGE OF AMENDMENT") == "amendment"
    assert motion_kind("PASSAGE AS AMENDED") == "passage"
    assert motion_kind("MOTION TO RECONSIDER") == "reconsider"
    assert motion_kind("VETO OVERRIDE") == "override"
    assert motion_kind("") == "other"


def test_names() -> None:
    assert surname("Appollonio, Jr.") == "appollonio"
    assert surname("O'Brien") == "obrien"
    assert surname("de la Cruz") == "delacruz"
    on = date(2026, 4, 14)
    roster = Roster(
        [
            ("p-1", "lamountain", "ri-upper", date(2025, 1, 7), None),
            ("p-2", "fogarty", "ri-lower", date(2025, 1, 7), None),
            ("p-3", "fogarty", "ri-lower", date(2025, 1, 7), None),
            ("p-4", "bell", "ri-upper", date(2019, 1, 1), date(2025, 1, 7)),
        ]
    )
    assert roster.by_name("LaMountain", "ri-upper", on) == "p-1"
    assert roster.by_name("LaMountain", "ri-lower", on) is None
    assert roster.by_name("Fogarty", "ri-lower", on) is None  # two: neither is matched
    assert roster.by_name("Bell", "ri-upper", on) is None  # no longer serving
    assert roster.by_name("Madam President", "ri-upper", on) is None


def test_text_indexes() -> None:
    house = parse_text_index(body("text-House-2026"), "House", 2026)
    senate = parse_text_index(body("text-Senate-2026"), "Senate", 2026)
    assert (len(house), len(senate)) == (1798, 1585)
    labels = Counter(version_label(d.suffix) for d in senate)
    assert labels == {
        "Introduced": 1376,
        "Sub A": 151,
        "Sub A As Amended": 27,
        "As Amended": 17,
        "Sub B": 12,
        "Sub B As Amended": 2,
    }
    sub = next(d for d in house if d.stem == "H7008A")
    assert sub.url == "https://webserver.rilegislature.gov/BillText26/HouseText26/H7008A.pdf"
    assert senate[0].url.startswith("https://webserver.rilegislature.gov/Billtext26/SenateText26/")
    snap = version_snap(sub)
    assert (snap.source_version_key, snap.version_label, snap.media_type) == (
        "H7008A",
        "Sub A",
        "application/pdf",
    )
    assert len({d.stem for d in house}) == len(house)
    assert doc_from("H7008Aaa", sub.url).stem == "H7008Aaa"
    with pytest.raises(ShapeChanged):
        parse_text_index(body("text-House-2026"), "Senate", 2026)
    with pytest.raises(ShapeChanged):
        version_label("Z9")


def test_urls_and_documents() -> None:
    assert text_index_url("Senate", 2027) == (
        "https://webserver.rilegislature.gov/Billtext27/SenateText27/SenateText27.html"
    )
    # One document under two hosts and schemes is one document.
    assert doc_name("http://webserver.rilin.state.ri.us/BillText26/HouseText26/H7008A.pdf") == (
        doc_name("https://webserver.rilegislature.gov/BillText26/HouseText26/H7008A.pdf")
    )
