"""K-111 Michigan fast adapter: the parser, on fixtures recorded once (fixtures/mi_legislature).

No database and no live source (rule 14). Checked here: the feed, the two introduced-bill
listings, every recorded bill's snapshot, the stage the snapshot reaches, bill identity (rule 6),
the legislative date (rule 7), and that a changed payload shape stops with a clear error.
"""

from __future__ import annotations

import gzip
from datetime import date
from pathlib import Path

import pytest
from kestrel_ingest.adapters.mi_legislature.parse import (
    LOWER,
    MI,
    OPS,
    UPPER,
    BillName,
    NotABill,
    ShapeChanged,
    biennium_of,
    classify,
    parse_bill,
    parse_feed,
    parse_listing,
    service_url,
)
from kestrel_ingest.identity import BillKey
from kestrel_ingest.pipeline.stage import bill_state

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "mi_legislature"
FEED_BILLS = [
    "2025-HB-4135",
    "2025-HB-4961",
    "2026-SB-1126",
    "2026-SB-1218",
    "2026-SB-1225",
    "2026-SB-1226",
    "2026-SB-1227",
    "2026-SB-1228",
    "2026-SB-1229",
    "2026-SB-1230",
    "2026-SB-1231",
    "2026-SB-1232",
    "2026-SB-1233",
    "2026-SB-1234",
]
# Recorded on 2026-11-29 (K-253): the API pads a bill number under 1000 to four digits
# ('2025-SB-0001'), and lists HB 6376's one document twice.
PADDED_BILLS = ["2025-SB-1", "2025-SB-42"]
LISTED_TWICE = "2026-HB-6376"
ALL_BILLS = [*FEED_BILLS, "2026-HB-6489", *PADDED_BILLS, LISTED_TWICE]


def read(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


def parts(object_name: str) -> dict[str, bytes]:
    return {p: read(f"{object_name}-{p}.xml.gz") for p in OPS}


def bill(object_name: str):  # type: ignore[no-untyped-def]
    name = BillName.parse(object_name)
    assert name is not None
    return parse_bill(parts(object_name), name)


def test_the_feed_names_the_bills_of_its_last_build() -> None:
    feed = parse_feed(read("feed.xml.gz"))
    assert feed.built == "Wed, 25 Nov 2026 10:58:48 GMT"
    assert sorted(n.object_name for n in feed.items) == FEED_BILLS
    assert feed.skipped == 0
    text = feed.items[BillName(2026, "SB", 1229)]
    assert "secs. 2 & 3 of 2000 PA 261" in text  # escaped twice at the source
    assert text.endswith(
        "Last Action: 11/12/2026 - REFERRED TO COMMITTEE ON FINANCE, INSURANCE,"
        " AND CONSUMER PROTECTION"
    )


def test_the_listings_hold_every_bill_of_the_biennium() -> None:
    house = parse_listing(read("listing-House.html.gz"))
    senate = parse_listing(read("listing-Senate.html.gz"))
    assert len(house) == 2489 and len(senate) == 1234
    assert {n.number for n in house} == set(range(4001, 6490))
    assert {n.number for n in senate} == set(range(1, 1235))
    assert {n.bill_type for n in house} == {"HB"} and {n.bill_type for n in senate} == {"SB"}
    assert BillName(2025, "HB", 4961) in house and BillName(2026, "SB", 1218) in senate
    assert {n.biennium for n in house | senate} == {"2025-2026"}


# What each recorded bill parses to: (actions, versions, sponsors, stage, introduced on).
EXPECTED = {
    "2025-HB-4135": (29, 6, 1, "enacted", date(2025, 2, 26)),
    "2025-HB-4961": (39, 6, 1, "enacted", date(2025, 9, 16)),
    "2026-SB-1126": (2, 1, 1, "in_committee", date(2026, 7, 29)),
    "2026-SB-1218": (2, 1, 3, "in_committee", date(2026, 11, 5)),
    "2026-HB-6489": (4, 1, 1, "in_committee", date(2026, 11, 12)),
}


@pytest.mark.parametrize("object_name", ALL_BILLS)
def test_every_recorded_bill_parses(object_name: str) -> None:
    snap = bill(object_name)
    name = BillName.parse(object_name)
    assert name is not None
    assert snap.source == "mi-legislature" and snap.source_key == object_name
    assert snap.jurisdiction_id == MI and snap.session_identifier == "2025-2026"
    assert (snap.bill_type, snap.base_number) == (name.bill_type, name.number)
    assert snap.origin_chamber_id == (LOWER if name.bill_type == "HB" else UPPER)
    assert snap.title and snap.actions and snap.versions and snap.sponsors
    assert snap.sponsors[0].kind == "primary"
    assert all(s.kind == "cosponsor" for s in snap.sponsors[1:])
    assert all(
        v.url.startswith("https://legislature.mi.gov/documents/2025-2026/") for v in snap.versions
    )
    assert "introduction" in snap.actions[0].classification
    if object_name in EXPECTED:
        n_actions, n_versions, n_sponsors, stage, introduced = EXPECTED[object_name]
        assert len(snap.actions) == n_actions
        assert len(snap.versions) == n_versions
        assert len(snap.sponsors) == n_sponsors
        assert bill_state(snap, date(2026, 11, 26)).stage == stage
        assert snap.introduced_on == introduced


def test_an_enacted_bill() -> None:
    snap = bill("2025-HB-4961")
    assert snap.identifier == "HB 4961"
    assert snap.title.startswith("Individual income tax: income; treatment of certain provisions")
    assert "695 & 805 of 1967 PA 281" in snap.title and "HB 4183'25" in snap.title
    assert snap.session_law_cite == "PA 24 of 2025"
    assert [(s.name_raw, s.chamber_id) for s in snap.sponsors] == [("A. Bollin", LOWER)]
    assert [v.version_label for v in snap.versions] == [
        "Introduced",
        "As Passed by the House",
        "As Passed by the Senate",
        "As Concurred by House",
        "Enrolled",
        "Public Act",
    ]
    public_act = snap.versions[-1]
    assert public_act.source_version_key == "2025-PA-0024"
    assert public_act.url.endswith("/billPublic%20Act/House/pdf/2025-PA-0024.pdf")
    assert public_act.media_type == "application/pdf" and public_act.version_date is None
    by_text = {a.description: a for a in snap.actions}
    referral = by_text["referred to Committee on Finance"]
    assert (referral.chamber_id, referral.committee_ref) == (LOWER, "Finance")
    assert referral.classification == ("referral-committee",)
    house_passage = next(a for a in snap.actions if a.description.startswith("passed; given"))
    assert house_passage.classification == ("passage",) and house_passage.chamber_id == LOWER
    # The Senate's part of the history opens with its message that the House passed the bill.
    receipt = by_text["PASSED BY HOUSE WITH IMMEDIATE EFFECT"]
    assert (receipt.chamber_id, receipt.classification) == (UPPER, ("receipt",))
    senate_passage = next(a for a in snap.actions if a.description.startswith("PASSED; GIVEN"))
    assert senate_passage.classification == ("passage",) and senate_passage.chamber_id == UPPER
    # The Committee of the Whole is the floor, not a committee.
    whole = by_text["REFERRED TO COMMITTEE OF THE WHOLE"]
    assert whole.classification == () and whole.committee_ref is None
    signed = by_text["approved by the Governor 10/07/2025 12:18 PM"]
    assert (signed.chamber_id, signed.actor, signed.classification) == (
        None,
        "executive",
        ("executive-signature",),
    )
    filed = by_text["filed with Secretary of State 10/07/2025 01:34 PM"]
    assert (filed.chamber_id, filed.actor) == (None, "other")
    state = bill_state(snap, date(2026, 11, 26))
    assert state.enacted_on == date(2025, 10, 8)


def test_history_keeps_the_official_order_and_the_michigan_date() -> None:
    """Lines 35 and 36 of HB 4961 carry an earlier time than line 34 (2:11 AM against 11:40 AM
    on October 3): the sequence number orders them, not the time. A House line entered at
    2:02 AM after a late sitting keeps Michigan's own date (rule 7)."""
    snap = bill("2025-HB-4961")
    texts = [a.description for a in snap.actions]
    assert texts.index("full title agreed to") > texts.index(
        "roll call Roll Call #248 Yeas 102 Nays 7 Excused 0 Not Voting 1"
    )
    late = next(a for a in snap.actions if a.description.startswith("returned from Senate"))
    assert late.acted_on == date(2025, 10, 3)


def test_bill_identity() -> None:
    """Rule 6: the key is the biennium, the chamber, the type, and the number. A bill of 2025
    and one of 2026 share one Legislature's numbers; HB 4001 of 2027 is another bill."""

    def key(object_name: str) -> BillKey:
        snap = bill(object_name) if (FIXTURES / f"{object_name}-general.xml.gz").exists() else None
        name = BillName.parse(object_name)
        assert name is not None
        return BillKey(
            jurisdiction_id=MI,
            session_identifier=snap.session_identifier if snap else name.biennium,
            chamber_id=LOWER if name.bill_type == "HB" else UPPER,
            bill_type=name.bill_type,
            base_number=name.number,
        )

    assert key("2025-HB-4961").session_identifier == key("2026-HB-6489").session_identifier
    assert key("2025-HB-4001") != key("2027-HB-4001")
    assert biennium_of(2025) == biennium_of(2026) == "2025-2026"
    assert biennium_of(2027) == "2027-2028"
    assert BillName.parse("https://legislature.mi.gov/Bills/Bill?ObjectName=2026-SB-1218") == (
        BillName(2026, "SB", 1218)
    )
    assert BillName.parse("2026-HR-0101") is None  # resolutions stay with Open States


def test_a_zero_padded_number_is_the_same_bill() -> None:
    """K-253: the API now names SB 1 '2025-SB-0001'. The answer names the requested bill, and
    the stored key keeps the one unpadded form, so 0001 and 1 are one base number (rule 6)."""
    assert BillName.parse("2025-SB-0001") == BillName.parse("2025-SB-1") == BillName(2025, "SB", 1)
    for object_name in PADDED_BILLS:
        snap = bill(object_name)
        assert snap.source_key == object_name  # '2025-SB-1', never '2025-SB-0001'
    sb1 = bill("2025-SB-1")
    assert (sb1.base_number, sb1.identifier) == (1, "SB 1")
    assert (bill("2025-SB-42").base_number, bill("2025-SB-42").identifier) == (42, "SB 42")
    assert [v.url for v in sb1.versions] == [
        "https://legislature.mi.gov/documents/2025-2026/billIntroduced/Senate/pdf/2025-SIB-0001.pdf",
        "https://legislature.mi.gov/documents/2025-2026/billEngrossed/Senate/pdf/2025-SEBS-0001.pdf",
    ]
    assert service_url("GetBillGeneralInfo", BillName(2025, "SB", 1)).endswith(
        "BillYear=2025&BillType=SB&BillNumber=1"
    )
    # Another bill's name in the answer still stops the bill.
    other = read("2025-SB-42-general.xml.gz")
    with pytest.raises(ShapeChanged):
        parse_bill({**parts("2025-SB-1"), "general": other}, BillName(2025, "SB", 1))


def test_a_document_listed_twice_is_one_version() -> None:
    """K-253: GetDocumentsForBill lists HB 6376's introduced PDF twice, row for row. Two
    versions under one key broke core.bill_versions' unique (bill_id, source_version_key)."""
    snap = bill(LISTED_TWICE)
    assert [(v.source_version_key, v.version_label) for v in snap.versions] == [
        ("2026-HIB-6376", "Introduced")
    ]
    for object_name in ALL_BILLS:
        keys = [v.source_version_key for v in bill(object_name).versions]
        assert len(keys) == len(set(keys)), object_name


def test_classify() -> None:
    assert classify("introduced by Senator Sylvia Santana", True) == ("introduction",)
    assert classify("INTRODUCED BY SENATOR SYLVIA SANTANA", False) == ()
    assert classify("REPORTED FAVORABLY WITHOUT AMENDMENT 10/21/2025", False) == (
        "committee-passage",
    )
    assert classify("reported with recommendation with substitute (H-1)", False) == (
        "committee-passage",
    )
    assert classify("REPORTED BY COMMITTEE OF THE WHOLE FAVORABLY WITH AMENDMENT(S)", False) == ()
    assert classify("Senate amendment(s) concurred in", False) == ("concurrence",)
    assert classify("AMENDMENT(S) CONCURRED IN", False) == ()  # the Senate's own floor amendments
    assert classify("presented to the Governor 10/06/2025 03:06 PM", False) == (
        "executive-receipt",
    )
    assert classify("VETOED BY GOVERNOR 12/12/2026", False) == ("executive-veto",)
    assert classify("returned from Senate with amendment(s)", False) == ("receipt",)


def test_an_unknown_bill_is_not_a_bill() -> None:
    empty = (
        b'<?xml version="1.0" encoding="utf-8"?>\n'
        b'<string xmlns="http://www.legislature.mi.gov/LITWebServices/" />'
    )
    with pytest.raises(NotABill):
        parse_bill({**parts("2026-SB-1218"), "general": empty}, BillName(2026, "SB", 1218))


@pytest.mark.parametrize(
    "part, body",
    [
        ("general", b"<html><body>Service unavailable</body></html>"),
        (
            "history",
            b'<string xmlns="http://www.legislature.mi.gov/LITWebServices/">'
            b"&lt;root&gt;&lt;history&gt;&lt;Action&gt;x&lt;/Action&gt;&lt;/history&gt;&lt;/root&gt;"
            b"</string>",
        ),
        (
            "documents",
            b'<string xmlns="http://www.legislature.mi.gov/LITWebServices/">&lt;rows/&gt;</string>',
        ),
    ],
)
def test_a_changed_shape_stops_with_a_clear_error(part: str, body: bytes) -> None:
    with pytest.raises(ShapeChanged):
        parse_bill({**parts("2026-SB-1218"), part: body}, BillName(2026, "SB", 1218))


def test_a_changed_feed_or_listing_stops_with_a_clear_error() -> None:
    with pytest.raises(ShapeChanged):
        parse_feed(b"<feed><entry/></feed>")
    with pytest.raises(ShapeChanged):
        parse_listing(b"<html><body>Maintenance</body></html>")
