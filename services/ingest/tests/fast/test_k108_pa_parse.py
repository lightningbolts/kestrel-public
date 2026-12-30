"""K-108 parser fixtures (decision 0225): Pennsylvania's Bill History XML, votes feeds, roll call
pages, and House Daily Session Updates, from files recorded once from palegis.us
(tests/fixtures/pa_palegis, rule 14), and the Pennsylvania wording `floor_kind` reads. No
database, no network."""

from __future__ import annotations

import gzip
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from kestrel_ingest.adapters.pa_palegis.parse import (
    ShapeChanged,
    bill_snapshot,
    history_bills,
    history_url,
    parse_roll_call,
    parse_session_report,
    report_day,
    rss_items,
    session_code,
    session_identifier,
    unzip_history,
    vote_items,
    vote_snap,
    zip_stamp,
)
from kestrel_ingest.http import PoliteClient
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.early import FloorKind, floor_kind

PA_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "pa_palegis"
EASTERN = ZoneInfo("America/New_York")


def read(name: str) -> bytes:
    body = (PA_FIXTURES / name).read_bytes()
    return gzip.decompress(body) if name.endswith(".gz") else body


def bills() -> dict[str, object]:
    out = {}
    for b in history_bills(unzip_history(read("history.zip"))):
        snap = bill_snapshot(b)
        out[snap.identifier] = snap
    return out


def test_sessions_and_urls() -> None:
    assert session_code(date(2026, 11, 26)) == "2025_0"
    assert session_code(date(2027, 1, 5)) == "2027_0"
    assert session_identifier("2025_0") == "2025-2026"
    assert history_url("2025_0") == (
        "https://www.palegis.us/data/file?documentType=BillHistoryData&session=2025_0"
    )
    assert (
        zip_stamp("Attachment;filename=PA-Bill-History-2025-RegularSession-202611261932.zip")
        == "202611261932"
    )
    assert zip_stamp(None) is None


def test_robots_txt_allows_a_generic_agent() -> None:
    """palegis.us has rules only for the UserWay scanner (decision 0225)."""
    import urllib.robotparser

    rules = urllib.robotparser.RobotFileParser()
    rules.parse(read("robots.txt").decode().splitlines())
    agent = "Kestrel/0.1 (+https://kestrel.joinclick.co/bot; bot@kestrel.joinclick.co)"
    for url in (
        history_url("2025_0"),
        "https://www.palegis.us/house/rss/session/votes",
        "https://www.palegis.us/legislation/bills/text/PDF/2025/0/SB0481/PN2020",
    ):
        assert rules.can_fetch(agent, url)
    assert PoliteClient  # the runner's client reads the same file live


def test_the_history_export_parses_every_fixture_bill() -> None:
    found = bills()
    assert sorted(found) == [
        "HB 17", "HB 1827", "HB 69", "HR 138", "HR 654", "HR 659", "SB 1273", "SB 481",
    ]  # fmt: skip


def test_a_bill_to_the_governor() -> None:
    snap = bills()["SB 481"]
    assert snap.source == "pa-palegis"  # type: ignore[attr-defined]
    assert snap.source_key == "2025-2026/SB 481"  # type: ignore[attr-defined]
    assert (snap.bill_type, snap.base_number, snap.origin_chamber_id) == ("SB", 481, "pa-upper")  # type: ignore[attr-defined]
    assert snap.session_identifier == "2025-2026"  # type: ignore[attr-defined]
    assert snap.introduced_on == date(2025, 3, 20)  # type: ignore[attr-defined]
    assert [(v.version_label, v.version_date) for v in snap.versions] == [  # type: ignore[attr-defined]
        ("PN 439", date(2025, 3, 20)),
        ("PN 1819", date(2026, 6, 16)),
        ("PN 2020", date(2026, 10, 7)),
    ]
    assert snap.versions[-1].url.endswith("/2025/0/SB0481/PN2020")  # type: ignore[attr-defined]
    first, *_ = snap.sponsors  # type: ignore[attr-defined]
    assert (first.name_raw, first.kind, first.chamber_id) == ("J. WARD", "primary", "pa-upper")
    tail = [
        (a.acted_on, a.chamber_id, a.actor, a.classification, a.description)
        for a in snap.actions[-6:]  # type: ignore[attr-defined]
    ]
    assert tail == [
        (date(2026, 11, 17), "pa-upper", "chamber", ("concurrence",),
         "Senate concurred in House amendments, Nov. 17, 2026 (48-0)"),
        (date(2026, 11, 17), "pa-upper", "chamber", (), "Signed in Senate, Nov. 17, 2026"),
        (date(2026, 11, 19), "pa-lower", "chamber", (), "Signed in House, Nov. 19, 2026"),
        (date(2026, 11, 19), None, "executive", ("executive-receipt",),
         "Presented to the Governor, Nov. 19, 2026"),
        (date(2026, 11, 23), None, "executive", ("executive-signature",),
         "Approved by the Governor, Nov. 23, 2026"),
        (date(2026, 11, 23), None, "executive", ("became-law",),
         "Act No. 119 of 2026, Nov. 23, 2026"),
    ]  # fmt: skip
    # Committee actions name their committee; the committer matches the name (decision 0118).
    referral = snap.actions[0]  # type: ignore[attr-defined]
    assert (referral.classification, referral.committee_ref) == (
        ("referral-committee",),
        "Transportation",
    )


def test_an_action_is_dated_by_its_own_text_not_by_its_entry() -> None:
    """Rule 7: the export's <date> is the day the line was entered. "(Remarks see ... Journal
    Page" lines point at the journal and are left out."""
    for snap in bills().values():
        for a in snap.actions:  # type: ignore[attr-defined]
            assert not a.description.startswith("(Remarks see")
    sb481 = bills()["SB 481"]
    passage = [a for a in sb481.actions if "final passage" in a.description]  # type: ignore[attr-defined]
    assert [(a.acted_on, a.chamber_id) for a in passage] == [
        (date(2025, 5, 7), "pa-upper"),
        (date(2026, 10, 19), "pa-lower"),
    ]


def test_resolutions_and_bills_are_classified() -> None:
    found = bills()
    assert found["HR 654"].simple_resolution  # type: ignore[attr-defined]
    assert found["HR 654"].classification == ("resolution",)  # type: ignore[attr-defined]
    assert not found["SB 481"].simple_resolution  # type: ignore[attr-defined]
    assert found["SB 481"].classification == ("bill",)  # type: ignore[attr-defined]


def test_the_same_bytes_give_the_same_snapshot() -> None:
    assert bills() == bills()


def test_a_changed_shape_stops_the_parse() -> None:
    with pytest.raises(ShapeChanged):
        history_bills(b"<export><bill id='x'/></export>")
    with pytest.raises(ShapeChanged):
        rss_items(b"<feed/>")
    with pytest.raises(ShapeChanged):
        parse_roll_call(b"<html><body>Not a roll call</body></html>")
    with pytest.raises(ShapeChanged):
        parse_session_report(b"<html><body>Nothing</body></html>")


# --- the votes feeds and roll call pages --------------------------------------------------------


def test_the_votes_feeds() -> None:
    house = vote_items(read("votes-h.xml"), "H")
    senate = vote_items(read("votes-s.xml"), "S")
    by_key = {i.key: i for i in house + senate}
    hr654 = by_key["2025_0/H/1625"]
    assert (hr654.bill_type, hr654.base_number, hr654.motion) == ("HR", 654, "")
    assert hr654.url == (
        "https://www.palegis.us/house/roll-calls/summary?sessYr=2025&sessInd=0&rcNum=1625"
    )
    sb481 = by_key["2025_0/S/618"]
    assert (sb481.bill_type, sb481.base_number, sb481.motion) == (
        "SB",
        481,
        "Concur in House Amendments",
    )
    assert by_key["2025_0/H/1624"].bill_type is None  # the master roll call
    assert by_key["2025_0/S/617"].bill_type is None  # a journal


def test_a_house_roll_call_page() -> None:
    roll = parse_roll_call(read("roll-calls/H-1625.html.gz"))
    assert roll.number == 1625
    assert roll.voted_at == datetime(2026, 11, 10, 12, 7, tzinfo=EASTERN)
    assert (roll.bill_type, roll.base_number, roll.printers_number) == ("HR", 654, "4051")
    assert roll.counts == {"yea": 200, "nay": 2, "not voting": 0, "excused": 1}
    assert Counter(c[2] for c in roll.casts) == {"aye": 200, "nay": 2, "excused": 1}
    assert roll.casts[0] == ("Aerion Abney", "1933", "aye", "19")
    # The prime sponsor's block has a member link and no vote: not a cast.
    assert len(roll.casts) == 203


def test_a_senate_roll_call_page() -> None:
    roll = parse_roll_call(read("roll-calls/S-618.html.gz"))
    assert (roll.number, roll.action) == (618, "Concur in House Amendments")
    assert roll.counts == {"yea": 48, "nay": 0, "not voting": 2}
    assert len(roll.casts) == 50


def test_every_recorded_roll_call_adds_up() -> None:
    """Vote sums (AGENTS.md section 6): casts by position equal the reported counts."""
    items = {
        i.key: i
        for i in vote_items(read("votes-h.xml"), "H") + vote_items(read("votes-s.xml"), "S")
    }
    pages = sorted((PA_FIXTURES / "roll-calls").glob("*.html.gz"))
    assert len(pages) == 12
    for page in pages:
        chamber, number = page.name.removesuffix(".html.gz").split("-")
        item = items[f"2025_0/{chamber}/{number}"]
        roll = parse_roll_call(read(f"roll-calls/{page.name}"))
        assert (roll.bill_type, roll.base_number) == (item.bill_type, item.base_number)
        snap = vote_snap(item, roll, {})
        assert counts_match(snap) is True, page.name


def test_a_roll_call_as_a_vote() -> None:
    items = {i.key: i for i in vote_items(read("votes-h.xml"), "H")}
    adoption = vote_snap(
        items["2025_0/H/1625"], parse_roll_call(read("roll-calls/H-1625.html.gz")), {}
    )
    assert (adoption.motion, adoption.motion_kind, adoption.threshold) == (
        "Adoption",
        "passage",
        "majority_voting",  # the art. III majority binds bills, not resolutions
    )
    assert adoption.source_key == "pa-palegis-votes:2025_0/H/1625"
    assert adoption.voted_on == date(2026, 11, 10)
    suspend = vote_snap(
        items["2025_0/H/1620"], parse_roll_call(read("roll-calls/H-1620.html.gz")), {}
    )
    assert (suspend.motion, suspend.motion_kind) == ("MOTION TO SUSPEND RULES", "procedural")
    amendment = vote_snap(
        items["2025_0/H/1469"], parse_roll_call(read("roll-calls/H-1469.html.gz")), {}
    )
    assert amendment.motion_kind == "amendment"
    concur = vote_snap(
        items["2025_0/H/1608"], parse_roll_call(read("roll-calls/H-1608.html.gz")), {}
    )
    assert (concur.motion_kind, concur.threshold) == ("concurrence", "majority_elected")
    # A member matched by district carries the person; every cast keeps the member id.
    linked = vote_snap(
        items["2025_0/H/1625"], parse_roll_call(read("roll-calls/H-1625.html.gz")), {"1933": "p1"}
    )
    assert (linked.casts[0].person_id, linked.casts[0].source_member_id) == ("p1", "1933")


# --- the House Daily Session Update -------------------------------------------------------------


def test_the_reports_feed() -> None:
    items = rss_items(read("reports.xml"))
    assert [report_day(i) for i in items] == [
        date(2026, 11, 19), date(2026, 11, 10), date(2026, 10, 21),
        date(2026, 10, 19), date(2026, 10, 15), date(2026, 10, 7),
    ]  # fmt: skip


def test_the_october_21_report() -> None:
    report = parse_session_report(read("reports/20261021.html.gz"))
    assert report.day == date(2026, 10, 21)
    brief = {
        (r.bill_type, r.base_number): (r.family, r.prevailed, r.yeas, r.nays)
        for r in report.results
    }
    assert brief[("HB", 69)] == ("concur", True, 203, 0)
    assert brief[("HB", 1827)] == ("final", True, 148, 55)
    assert brief[("SB", 116)] == ("final", True, 203, 0)
    assert brief[("HR", 138)] == ("final", True, 197, 6)
    # A failed amendment under a resolution is not the resolution's result.
    assert brief[("HR", 563)] == ("final", True, 118, 85)
    assert len(report.results) == 45


def test_a_report_with_one_resolution_and_one_with_none() -> None:
    nov10 = parse_session_report(read("reports/20261110.html.gz"))
    assert [(r.bill_type, r.base_number, r.family, r.yeas) for r in nov10.results] == [
        ("HR", 654, "final", 202)
    ]
    nov19 = parse_session_report(read("reports/20261119.html.gz"))
    assert (nov19.day, nov19.results) == (date(2026, 11, 19), ())


def test_floor_kind_reads_pennsylvania_text() -> None:
    def kind(text: str) -> FloorKind | None:
        return floor_kind(text, (), "pa-lower")

    assert kind("Third consideration and final passage, Oct. 21, 2026 (148-55)") == FloorKind(
        "final", True, 148, 55
    )
    assert kind("Third consideration and defeated on final passage, Sept. 30, 2025 (101-102)") == (
        FloorKind("final", False, 101, 102)
    )
    assert kind("House concurred in Senate amendments, Oct. 21, 2026 (203-0)") == FloorKind(
        "concur", True, 203, 0
    )
    assert kind("Adopted, Nov. 10, 2026 (202-0)") == FloorKind("final", True, 202, 0)
    assert kind("Final passage, Aug. 12, 2025 (27-22)") == FloorKind("final", True, 27, 22)
    assert kind("Second consideration, Oct. 7, 2026") is None
    assert kind("Re-reported on concurrence, as committed, Oct. 21, 2026") is None
    # Federal text keeps its own patterns.
    assert floor_kind("Adopted, Nov. 10, 2026 (202-0)", (), "us-lower") is None
