"""K-154 Illinois parsers on fixtures recorded once from ilga.gov and ftp.ilga.gov (decision 0188).

tests/fixtures/il_ilga holds what `kestrel_ingest.adapters.il_ilga.record` fetched on 2026-11-27:
the Status of Bills reports of Monday November 23, Tuesday November 24 and Thursday November 26
(a day with no actions), the status page and BillStatus XML of each bill those reports list and
of HB 1016, HB 1026 and HB 4950, the XML and text directory listings, `/Legislation`, and the
www.ilga.gov robots.txt. No test calls ilga.gov (rule 14).
"""

from __future__ import annotations

import gzip
import json
import ssl
from datetime import date, datetime
from pathlib import Path

import pytest
from kestrel_ingest.adapters.il_ilga import parse
from kestrel_ingest.adapters.il_ilga.live import convenes, report_days
from kestrel_ingest.http import crawl_delay
from kestrel_ingest.pipeline.normalize import action_hash
from kestrel_ingest.tls import context_for

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
IL = FIXTURES / "il_ilga"
OS_ROWS = FIXTURES / "openstates" / "il_104th_sponsors.json"
GA = parse.Assembly(104, 18, 114)
UA = "Kestrel/0.1 (+https://kestrel.joinclick.co/bot; bot@kestrel.joinclick.co)"


def fixture(name: str) -> bytes:
    return gzip.decompress((IL / f"{name}.gz").read_bytes())


# --- the report ----------------------------------------------------------------------------------


def test_monday_report_rows() -> None:
    r = parse.report(fixture("report-Monday.pdf"))
    assert r.day == date(2026, 11, 23)
    assert r.generated == datetime(2026, 11, 23, 23, 0, 5)
    assert r.skipped == 1  # one appointment message (AM 1040604)
    assert [(x.bill.code, x.chamber_id, x.action) for x in r.rows] == [
        ("SB4242", "il-upper", "Referred to Assignments"),
        ("SB4243", "il-upper", "Referred to Assignments"),
        ("SB4244", "il-upper", "Referred to Assignments"),
        ("SB4245", "il-upper", "Referred to Assignments"),
        ("HR1103", "il-lower", "Filed with the Clerk by Rep. Ryan Spain"),
        ("HR1104", "il-lower", "Filed with the Clerk by Rep. Jay Hoffman"),
        ("HR1105", "il-lower", "Filed with the Clerk by Rep. Joyce Mason"),
        ("HR1106", "il-lower", "Filed with the Clerk by Rep. Joyce Mason"),
        ("SR1000", "il-upper", "Referred to Resolutions Consent Calendar"),
    ]
    assert {x.acted_on for x in r.rows} == {date(2026, 11, 23)}
    # A description that wraps onto a second line is read whole, in order.
    assert r.rows[3].description == "SURGERY CENTER ON-SITE INSPECT"
    assert r.rows[8].description == "MEMORIAL-TROOPER KEVIN HOWELL"
    assert r.rows[0].sponsor == "Chapin Rose"


def test_tuesday_and_an_empty_day() -> None:
    tue = parse.report(fixture("report-Tuesday.pdf"))
    assert tue.day == date(2026, 11, 24)
    assert [(x.bill.code, x.action) for x in tue.rows] == [
        ("HR1107", "Filed with the Clerk by Rep. La Shawn K. Ford"),
        ("HR1108", "Filed with the Clerk by Rep. Anthony DeLuca"),
    ]
    thu = parse.report(fixture("report-Thursday.pdf"))  # Thanksgiving: "NO DATA FOUND"
    assert thu.day == date(2026, 11, 26) and thu.rows == ()


def test_a_row_digest_changes_only_with_the_last_action() -> None:
    row = parse.report(fixture("report-Tuesday.pdf")).rows[0]
    same = parse.ReportRow(
        row.bill, "Someone Else", "OTHER", row.action, row.acted_on, row.chamber_id
    )
    later = parse.ReportRow(row.bill, row.sponsor, row.description, "Referred to Rules Committee",
                            row.acted_on, row.chamber_id)  # fmt: skip
    assert same.digest() == row.digest()
    assert later.digest() != row.digest()


def test_not_a_report_is_a_shape_change() -> None:
    with pytest.raises(parse.ShapeChanged):
        parse.report(b"<html>maintenance</html>")


# --- the status page and the XML -----------------------------------------------------------------


def test_status_page_hb4950() -> None:
    page = parse.status_page(fixture("status-HB4950.html"))
    assert page.title == "REAL ESTATE-VARIOUS"
    assert page.synopsis is not None and page.synopsis.startswith("Amends the State Finance Act.")
    assert len(page.actions) == 56
    assert page.actions[0] == parse.PageAction(
        date(2026, 2, 4), "il-lower", "Filed with the Clerk by Rep. Jay Hoffman"
    )
    # A committee link inside the text keeps the text as printed: no space before the ';'.
    assert page.actions[4].description == (
        "Do Pass / Short Debate State Government Administration Committee; 009-000-000"
    )
    assert page.actions[-1] == parse.PageAction(
        date(2026, 11, 23), "il-upper", "Added as Alternate Co-Sponsor Sen. Meg Loughran Cappel"
    )
    chiefs = [(s.name, s.chamber_id, s.member_id) for s in page.sponsors if s.chief]
    assert chiefs == [
        ("Jay Hoffman", "il-lower", "3306"),
        ("Michael E. Hastings", "il-upper", "3293"),
    ]


def test_page_and_xml_give_the_same_actions() -> None:
    for code in ("HB4950", "SB4242", "HR1107", "SR1000"):
        page = parse.status_page(fixture(f"status-{code}.html"))
        xml = parse.bill_xml_actions(fixture(f"xml-{code}.xml"))
        assert parse.actions_digest(page.actions) == parse.actions_digest(xml), code
    # The XML can name a member differently ('Dan Ugaste'): the digests differ, and the nightly
    # check then reads the page once more, which is the safe direction.
    page = parse.status_page(fixture("status-HB1016.html"))
    xml = parse.bill_xml_actions(fixture("xml-HB1016.xml"))
    assert parse.actions_digest(page.actions) != parse.actions_digest(xml)


def test_page_actions_hash_like_open_states() -> None:
    """Open States reads the same page, so each of its HB 1016 and HB 1026 actions has the same
    rule 8 hash as this adapter's: the takeover rewrites them without announcing them again."""
    rows = json.loads(OS_ROWS.read_text())
    ids = {b["identifier"].replace(" ", ""): b["id"] for b in rows["opencivicdata_bill"]}
    for code, bill_id in ids.items():
        theirs = sorted(
            action_hash(
                date.fromisoformat(a["date"]), "il-lower", " ".join(a["description"].split())
            )
            for a in rows["opencivicdata_billaction"]
            if a["bill_id"] == bill_id
        )
        page = parse.status_page(fixture(f"status-{code}.html"))
        ours = sorted(action_hash(a.acted_on, a.chamber_id, a.description) for a in page.actions)
        assert ours == theirs, code


def test_a_page_without_actions_is_a_shape_change() -> None:
    body = fixture("status-SB4242.html").replace(
        b'<h2 class="fw-bold h5 pb-3 mb-3 border-bottom">Actions</h2>', b""
    )
    with pytest.raises(parse.ShapeChanged):
        parse.status_page(body)


# --- listings, sessions, versions ----------------------------------------------------------------


def test_assembly_from_legislation_page() -> None:
    ga = parse.assembly(fixture("legislation.html"))
    assert ga == GA and ga.identifier == "104th"
    assert parse.status_url(ga, parse.bill_ref("HB1016")) == (
        "https://www.ilga.gov/Legislation/BillStatus?GAID=18&DocNum=1016&DocTypeID=HB&SessionID=114"
    )
    assert convenes(104) == date(2025, 1, 8)
    assert convenes(105) == date(2027, 1, 13)


def test_xml_listing() -> None:
    listed = parse.listing(fixture("xml-listing.html"))
    assert len(listed) == 13198
    assert listed["10400SB4242.xml"] == "11/23/2026 11:20 PM"
    bills = [b for b in (parse.xml_bill(GA, n) for n in listed) if b is not None]
    assert parse.bill_ref("HB4950") in bills
    assert parse.xml_bill(GA, "10400AM1030246.xml") is None  # an appointment


def test_text_versions_match_open_states_links() -> None:
    names = list(parse.listing(fixture("text-listing-HB.html")))
    versions = parse.text_versions(GA, "HB", names)
    assert versions[1016] == ["", "ham001"]
    assert versions[4950] == ["", "ham001", "sam001", "sam002", "eng"]
    bill = parse.bill_ref("HB1016")
    urls = [parse.version_url(GA, bill, s) for s in versions[1016]]
    rows = json.loads(OS_ROWS.read_text())
    os_urls = {r["url"] for r in rows["opencivicdata_billversionlink"] if "HB1016" in r["url"]}
    assert set(urls) <= os_urls  # the PDFs Open States links, so the takeover matches by URL
    assert [parse.version_label(s) for s in versions[1016]] == ["Introduced", "House Amendment 001"]


def test_snapshot_and_takeover_cut() -> None:
    page = parse.status_page(fixture("status-HB4950.html"))
    bill = parse.bill_ref("HB4950")
    whole = parse.snapshot(GA, bill, page, ["", "eng"])
    cut = parse.snapshot(GA, bill, page, ["", "eng"], before=date(2026, 11, 23))
    assert len(whole.actions) == 56 and len(cut.actions) == 55
    assert whole.source_key == "104th/HB4950" and whole.identifier == "HB 4950"
    assert whole.origin_chamber_id == "il-lower" and whole.classification == ("bill",)
    assert [s.kind for s in whole.sponsors][:1] == ["primary"]
    assert sum(s.kind == "primary" for s in whole.sponsors) == 1  # the Senate's chief is not
    assert [v.version_label for v in whole.versions] == ["Introduced", "Engrossed"]
    assert whole.introduced_on == date(2026, 2, 4)


def test_classify() -> None:
    assert parse.classify("Third Reading - Short Debate - Passed 110-001-000") == (
        "reading-3",
        "passage",
    )
    assert parse.classify("Third Reading - Passed; 038-016-000") == ("reading-3", "passage")
    assert parse.classify("House Floor Amendment No. 1 Referred to Rules Committee") == (
        "amendment-introduction",
    )
    assert parse.classify("Rule 19(a) / Re-referred to Rules Committee") == ("referral-committee",)
    assert parse.classify("Arrive in Senate") == ("receipt",)
    assert parse.classify("Passed Both Houses") == ("passage",)
    assert parse.classify("Sent to the Governor") == ("executive-receipt",)
    assert parse.classify("Governor Approved") == ("executive-signature",)
    assert parse.classify("Public Act . . . . . . . . . 104-0123") == ("became-law",)
    assert parse.classify("Added Co-Sponsor Rep. Matt Hanson") == ()


# --- requests -------------------------------------------------------------------------------------


def test_crawl_delay_from_the_second_star_group() -> None:
    """ilga.gov's Crawl-delay is in a second `User-agent: *` group, which urllib.robotparser
    drops; the client still waits 10 seconds."""
    text = fixture("robots-www.txt").decode("utf-8")
    assert crawl_delay(text, UA) == 10.0
    assert crawl_delay("User-agent: Googlebot\nCrawl-delay: 99\n", UA) is None
    assert crawl_delay("User-agent: kestrel\nCrawl-delay: 3\n", UA) == 3.0


def test_ilga_hosts_get_the_missing_intermediate() -> None:
    ctx = context_for("www.ilga.gov")
    assert ctx is not None and ctx.verify_mode == ssl.CERT_REQUIRED
    assert not ctx.verify_flags & getattr(ssl, "VERIFY_X509_PARTIAL_CHAIN", 0)
    assert context_for("ftp.ilga.gov") is ctx or context_for("ftp.ilga.gov") is not None
    assert context_for("example.org") is None


def test_report_days() -> None:
    assert report_days(date(2026, 11, 24)) == [date(2026, 11, 24), date(2026, 11, 23)]  # Tue
    assert report_days(date(2026, 11, 23)) == [date(2026, 11, 23), date(2026, 11, 20)]  # Mon
    assert report_days(date(2026, 11, 28)) == [date(2026, 11, 27)]  # Saturday: Friday's
    assert report_days(date(2026, 11, 29)) == [date(2026, 11, 27)]  # Sunday
