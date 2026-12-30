"""K-133 South Carolina parser on fixtures recorded once from scstatehouse.gov (rule 14).

The House and Senate status activity reports for May 5 to 7, 2026 (the session's last week),
an empty report from November 2026, and six bill pages (tests/fixtures/sc_statehouse).
"""

from __future__ import annotations

from datetime import date

import pytest
from kestrel_ingest.adapters.sc_statehouse import parse
from kestrel_ingest.adapters.sc_statehouse.live import convenes
from kestrel_ingest.adapters.sc_statehouse.parse import ReportAction, ReportSponsor

from fast import sc_fixtures as sc


def recorded(letter: str) -> list[parse.ReportBill]:
    return parse.report(sc.raw(f"report-{letter}-{sc.RECORDED}.html"), sc.YEAR)


def entry(code: str) -> parse.ReportBill:
    bill = parse.bill_ref(code)
    return next(b for b in recorded(bill.letter) if b.bill == bill)


def test_the_reports_parse_whole() -> None:
    house, senate = recorded("H"), recorded("S")
    # The reports' own counts ("133 bills found.") match the measures listed.
    assert (len(house), len(senate)) == (133, 106)
    assert {b.bill.letter for b in house} == {"H"} and {b.bill.letter for b in senate} == {"S"}
    assert sum(len(b.actions) for b in house + senate) == 3671
    # Every measure has a title, a sponsor, and a dated history.
    assert all(b.title and b.sponsors and b.actions for b in house + senate)
    # No journal page reference stays in a description (Open States leaves it out too).
    assert not any("Journal-page" in a.description for b in house + senate for a in b.actions)


def test_a_senate_bill_entry() -> None:
    s26 = entry("S26")
    assert s26.kind == "General Bill"
    assert s26.title.startswith("A BILL TO AMEND THE SOUTH CAROLINA CODE OF LAWS BY ADDING")
    assert s26.sponsors == (ReportSponsor("Hutto", "912499891", "sc-upper", False),)
    assert s26.actions == (
        ReportAction(date(2024, 12, 11), "Senate", "Prefiled"),
        ReportAction(
            date(2024, 12, 11), "Senate", "Referred to Committee on Fish, Game and Forestry"
        ),
        ReportAction(date(2025, 1, 14), "Senate", "Introduced and read first time"),
        ReportAction(
            date(2025, 1, 14), "Senate", "Referred to Committee on Fish, Game and Forestry"
        ),
        ReportAction(
            date(2025, 1, 29), "Senate", "Committee report: Favorable Fish, Game and Forestry"
        ),
        ReportAction(date(2026, 2, 3), "Senate", "Read second time"),
        ReportAction(date(2026, 2, 3), "Senate", "Roll call Ayes-24 Nays-19"),
        ReportAction(
            date(2026, 5, 7), "Senate", "Recommitted to Committee on Fish, Game and Forestry"
        ),
    )


def test_a_committee_can_sponsor_a_measure() -> None:
    assert entry("H5126").sponsors == (
        ReportSponsor("House Ways and Means", None, "sc-lower", True),
    )


def test_the_snapshot_of_an_enacted_bill() -> None:
    snap = parse.snapshot(sc.YEAR, entry("H5641"), sc.raw("page-H5641.html"))
    assert (snap.source, snap.source_key, snap.session_identifier) == (
        "sc-statehouse",
        "2025-2026/H5641",
        "2025-2026",
    )
    assert (snap.bill_type, snap.base_number, snap.identifier) == ("H", 5641, "H 5641")
    assert snap.origin_chamber_id == "sc-lower" and snap.classification == ("bill",)
    assert snap.short_title == "Florence Memorial Stadium Commission"
    assert snap.title.startswith("AN ACT TO REPEAL ACT 989 OF 1948")
    assert snap.introduced_on == date(2026, 4, 30)
    assert [(s.name_raw, s.kind, s.ordinal) for s in snap.sponsors] == [
        ("Jordan", "primary", 1),
        ("Lowe", "cosponsor", 1),
    ]
    assert [(v.source_version_key, v.version_date) for v in snap.versions] == [
        ("5641_20260430", date(2026, 4, 30)),
        ("5641_20260505", date(2026, 5, 5)),
        ("5641_20260507", date(2026, 5, 7)),
    ]
    assert snap.versions[0].url == (
        "https://www.scstatehouse.gov/sess126_2025-2026/prever/5641_20260430.htm"
    )
    assert [(a.acted_on, a.chamber_id, a.actor, a.classification) for a in snap.actions] == [
        (date(2026, 4, 30), "sc-lower", "chamber", ("introduction", "reading-1")),
        (date(2026, 4, 30), "sc-lower", "chamber", ("referral-committee",)),
        (
            date(2026, 5, 5),
            "sc-lower",
            "chamber",
            ("committee-passage", "committee-passage-favorable"),
        ),
        (date(2026, 5, 6), "sc-lower", "chamber", ("reading-2",)),
        (date(2026, 5, 6), "sc-lower", "chamber", ()),  # Roll call Yeas-106 Nays-0
        (date(2026, 5, 7), "sc-lower", "chamber", ("reading-3", "passage")),
        (date(2026, 5, 7), "sc-upper", "chamber", ("introduction", "reading-1")),
        (date(2026, 5, 13), "sc-upper", "chamber", ("reading-2",)),
        (date(2026, 5, 14), "sc-upper", "chamber", ("reading-3", "passage")),
        (date(2026, 5, 15), None, "executive", ("executive-receipt",)),  # Ratified R 262
        (date(2026, 5, 19), None, "executive", ("executive-signature",)),
        (date(2026, 6, 5), None, "other", ()),  # Effective date 05/19/26
        (date(2026, 8, 19), None, "executive", ("became-law",)),  # Act No. 270
    ]


def test_resolutions() -> None:
    house = parse.snapshot(sc.YEAR, entry("H5668"), sc.raw("page-H5668.html"))
    assert house.simple_resolution and house.classification == ("resolution",)
    assert [a.classification for a in house.actions] == [("introduction", "passage")]
    assert len(house.sponsors) == 124  # the whole House: 124 members
    concurrent = parse.snapshot(sc.YEAR, entry("H4086"), sc.raw("page-H4086.html"))
    assert not concurrent.simple_resolution
    assert concurrent.classification == ("concurrent resolution",)
    assert concurrent.actions[-1].classification == ("passage",)
    assert concurrent.actions[-1].chamber_id == "sc-upper"


def test_a_referral_names_its_committee() -> None:
    snap = parse.snapshot(sc.YEAR, entry("S26"), sc.raw("page-S26.html"))
    assert [a.committee_ref for a in snap.actions if a.committee_ref] == [
        "Fish, Game and Forestry"
    ] * 3


@pytest.mark.parametrize(
    ("description", "classes"),
    [
        ("Prefiled", ("filing",)),
        ("Introduced and read first time", ("introduction", "reading-1")),
        ("Introduced, adopted, sent to House", ("introduction", "passage")),
        ("Introduced", ("introduction",)),
        ("Pursuant to Rule 47.5, Referred to Committee on Judiciary", ("referral-committee",)),
        ("Referred to Charleston Delegation", ("referral-committee",)),
        (
            "Committee report: Favorable with amendment Judiciary",
            ("committee-passage", "committee-passage-favorable"),
        ),
        ("Committee report: Unfavorable Judiciary", ("committee-passage-unfavorable",)),
        ("Read third time and returned to House with amendments", ("reading-3", "passage")),
        ("Read third time", ("reading-3",)),
        ("Second Reading Failed", ("failure",)),
        ("Concurred in Senate amendment and enrolled", ("concurrence",)),
        ("Reconsidered vote whereby read third time", ("reconsideration",)),
        ("Ratified R 268", ("executive-receipt",)),
        ("Signed By Governor", ("executive-signature",)),
        ("Certain items vetoed by Governor", ("executive-veto-line-item",)),
        ("Vetoed by Governor", ("executive-veto",)),
        ("Veto overridden by originating body Ayes-40 Nays-3", ("veto-override-passage",)),
        ("Act No. 251", ("became-law",)),
        ("Roll call Ayes-24 Nays-19", ()),
        ("Conference report received and adopted", ()),
        ("Scrivener's error corrected", ()),
    ],
)
def test_classify(description: str, classes: tuple[str, ...]) -> None:
    assert parse.classify(description) == classes


def test_an_empty_report() -> None:
    assert parse.report(sc.empty_report("H"), sc.YEAR) == []
    assert parse.report(sc.empty_report("S"), sc.YEAR) == []


def test_a_changed_shape_stops_the_parse() -> None:
    body = sc.raw(f"report-S-{sc.RECORDED}.html").replace(b"106 bills found", b"107 bills found")
    with pytest.raises(parse.ShapeChanged):
        parse.report(body, sc.YEAR)
    body = sc.raw(f"report-S-{sc.RECORDED}.html").replace(
        b'class="actionitem col2"', b'class="actiontext col2"', 1
    )
    with pytest.raises(parse.ShapeChanged):
        parse.report(body, sc.YEAR)
    with pytest.raises(parse.ShapeChanged):
        parse.bill_page(b"<html>Service Unavailable</html>")


def test_urls_and_sessions() -> None:
    assert parse.session_year(date(2026, 5, 7)) == 2025
    assert parse.session_number(2025) == 126 and parse.session_number(2027) == 127
    assert parse.report_url(2025, "H", date(2026, 5, 5), date(2026, 5, 7)) == (
        "https://www.scstatehouse.gov/statusact.php?op=statusactivitysearch&action=search"
        "&session=126&datetype=0&begindate=05%2F05%2F2026&end_date=05%2F07%2F2026"
        "&statustype=H&summary=T"
    )
    assert parse.page_url(2025, parse.bill_ref("S26")) == (
        "https://www.scstatehouse.gov/sess126_2025-2026/bills/26.htm"
    )
    # The second Tuesday in January.
    assert convenes(2025) == date(2025, 1, 14) and convenes(2027) == date(2027, 1, 12)
