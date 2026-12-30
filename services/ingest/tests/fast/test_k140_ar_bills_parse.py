"""K-140 Arkansas bill pages and the Recent Activities list, parsed from fixtures recorded once
(tests/fixtures/ar_arkleg_bills, rule 14). No test calls the site."""

from __future__ import annotations

import gzip
from datetime import date
from pathlib import Path

import pytest
from kestrel_ingest.adapters.ar_arkleg.bills import (
    PageChanged,
    changed_refs,
    classify,
    detail_url,
    parse_detail,
    parse_recent,
    recent_url,
    session_of,
    snapshot,
    text_url,
)
from kestrel_ingest.adapters.ar_arkleg.parse import session_code
from kestrel_ingest.pipeline.stage import final_stage

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ar_arkleg_bills"
CODE = "2025/2025R"


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


def bill(name: str) -> bytes:
    return fixture(f"2025_2025R/{name}.html.gz")


def test_urls_and_session_codes() -> None:
    assert recent_url(date(2025, 2, 12)) == (
        "https://arkleg.state.ar.us/Bills/RecentActivities?date=2025-02-12"
    )
    assert detail_url("HB1220", CODE) == (
        "https://arkleg.state.ar.us/Bills/Detail?id=HB1220&ddBienniumSession=2025%2F2025R"
    )
    for identifier in ("2025", "2024F", "2026S1", "2023S2"):
        assert session_of(session_code(identifier)) == identifier
    assert session_of("2025%2F2025R") == "2025"
    with pytest.raises(PageChanged):
        session_of("2025-2026")


def test_text_urls_follow_open_states() -> None:
    """The bill text URL Open States stores, so the takeover keeps one version row."""
    assert text_url("HB1220", "2025") == (
        "https://www.arkleg.state.ar.us/assembly/2025/2025R/Bills/HB1220.pdf"
    )
    assert text_url("HB1001", "2024F") == (
        "https://www.arkleg.state.ar.us/assembly/2023/2024F/Bills/HB1001.pdf"
    )
    assert text_url("HB1001", "2026S1") == (
        "https://www.arkleg.state.ar.us/Bills/FTPDocument?path=%2FBills%2F2026S1%2FPublic%2FHB1001.pdf"
    )


def test_a_session_day_lists_every_line() -> None:
    rows = parse_recent(fixture("recent-2025-02-12.html.gz"))
    assert len(rows) == 297  # the page's own row count, less the header
    hb1220 = [r for r in rows if r.bill == "HB1220"]
    assert [(r.chamber, r.action) for r in hb1220] == [
        ("House", "TO BE ENROLLED"),
        ("House", "Senate amendment # 1 read and concurred in."),
    ]
    assert hb1220[0].code == CODE and hb1220[0].ref == "2025/2025R/HB1220"
    # Times are the legislature's own, Central (rule 7).
    assert hb1220[0].acted_at.isoformat() == "2025-02-12T13:49:36-06:00"
    refs = changed_refs(rows)
    assert refs["2025/2025R/SB16"] == [
        "Senate|2025-02-12T13:35:45-06:00|Notification that SB16 is now Act 27"
    ]
    assert {r.code for r in rows} == {CODE}


def test_a_day_with_no_activity_is_empty() -> None:
    assert parse_recent(fixture("recent-2026-11-25.html.gz")) == []


def test_a_changed_list_page_stops_the_run() -> None:
    page = fixture("recent-2025-02-12.html.gz")
    with pytest.raises(PageChanged):
        parse_recent(b"<html><h1>Something else</h1></html>")
    # One row the parser cannot read: the count no longer matches, so nothing is used.
    broken = page.replace(b'aria-colindex="2" role="gridcell">', b"", 1)
    with pytest.raises(PageChanged):
        parse_recent(broken)
    with pytest.raises(PageChanged):
        parse_detail(b"<html><h1>Bills</h1></html>")


def test_the_bill_page() -> None:
    page = parse_detail(bill("HB1220"))
    assert page.bill == "HB1220" and page.origin == "House"
    assert page.title == (
        "TO AMEND THE MEMBERSHIP OF THE ARKANSAS NATURAL AND CULTURAL RESOURCES COUNCIL."
    )
    assert page.lead == (("Steele", "steele"),)
    assert page.other_primary == (("G. Leding", "g. leding"),)
    assert page.act is not None and page.act[0] == "102"
    assert [(a.number, a.introduced_on) for a in page.amendments] == [("S1", date(2025, 2, 6))]
    assert len(page.history) == 17
    assert page.history[0].action == "Filed"  # oldest first
    assert page.history[-1].action == "Notification that HB1220 is now Act 102"


def test_the_snapshot_matches_the_open_states_copy() -> None:
    """Action text, chambers, dates and version keys as the Open States loader stores them."""
    snap = snapshot(parse_detail(bill("HB1220")), CODE)
    assert (snap.source, snap.source_key) == ("ar-arkleg-bills", "2025/2025R/HB1220")
    assert (snap.session_identifier, snap.bill_type, snap.base_number) == ("2025", "HB", 1220)
    assert snap.identifier == "HB 1220" and snap.origin_chamber_id == "ar-lower"
    assert snap.introduced_on == date(2025, 1, 24)
    concur = snap.actions[13]
    assert (concur.acted_on, concur.chamber_id, concur.description) == (
        date(2025, 2, 12),
        "ar-lower",
        "Senate amendment # 1 read and concurred in.",
    )
    assert "Governor's Office" in snap.actions[15].description  # the entity is decoded
    assert [(v.source_version_key, v.url) for v in snap.versions] == [
        (
            "Amendment S1|2025-02-06",
            "https://www.arkleg.state.ar.us/Home/FTPDocument?path=%2FAMEND%2F2025R%2FPublic%2FHB1220-S1.pdf",
        ),
        (
            "Act 102|",
            "https://www.arkleg.state.ar.us/Acts/FTPDocument?path=%2FACTS%2F2025R%2FPublic%2F&file=102.pdf&ddBienniumSession=2025%2F2025R",
        ),
        ("HB 1220|", "https://www.arkleg.state.ar.us/assembly/2025/2025R/Bills/HB1220.pdf"),
    ]
    assert [(s.name_raw, s.kind) for s in snap.sponsors] == [
        ("Steele", "primary"),
        ("G. Leding", "primary"),
    ]
    assert final_stage(snap.origin_chamber_id, snap.actions) == "enacted"


@pytest.mark.parametrize(
    ("name", "stage", "simple"),
    [
        ("SB16", "enacted", False),
        ("HB1560", "dead", False),  # failed on third reading, then died at sine die
        ("HB1464", "dead", False),  # died in committee
        ("HR1041", "passed_origin", True),  # a simple resolution, adopted
        ("SJR24", "dead", False),
    ],
)
def test_stages(name: str, stage: str, simple: bool) -> None:
    snap = snapshot(parse_detail(bill(name)), CODE)
    assert snap.simple_resolution is simple
    assert final_stage(snap.origin_chamber_id, snap.actions, simple_resolution=simple) == stage


@pytest.mark.parametrize(
    ("action", "classes"),
    [
        ("Filed", ("introduction",)),
        (
            "Read the first time, rules suspended, read the second time and referred to the"
            " Committee on REVENUE & TAXATION- HOUSE",
            ("reading-1", "reading-2", "referral-committee"),
        ),
        ("Returned by the Committee Do Pass", ("committee-passage-favorable",)),
        (
            "Returned by the Committee, with the recommendation that it Do Not Pass",
            ("committee-passage-unfavorable",),
        ),
        ("Read the third time and passed.", ("reading-3", "passage")),
        ("Read the third time and failed.", ("reading-3", "failure")),
        ("READ AND ADOPTED.", ("passage",)),
        ("RECEIVED FROM THE SENATE", ("receipt",)),
        ("Senate amendment # 1 read and concurred in.", ("concurrence",)),
        (
            "Amendment # 1 read the first time, rules suspended, read the second time and"
            " adopted, ordered engrossed.",
            ("amendment-passage",),
        ),
        ("DELIVERED TO GOVERNOR.", ("executive-receipt",)),
        (
            "Correctly enrolled and ordered transmitted to the Governor's Office.",
            ("executive-receipt",),
        ),
        ("Notification that HB1220 is now Act 102", ("became-law",)),
        ("Vetoed by the Governor.", ("executive-veto",)),
        (
            "Motion to Expunge the Vote by which HB1001 failed to pass. Motion Carried.",
            ("reconsideration",),
        ),
        ("WITHDRAWN BY AUTHOR", ("withdrawal",)),
        ("TO BE ENROLLED", ()),
        ("Died in House Committee at Sine Die adjournment.", ()),
    ],
)
def test_action_classes(action: str, classes: tuple[str, ...]) -> None:
    assert classify(action) == classes
