"""K-126 Missouri parsers on fixtures recorded once from the real sources (rule 14).

The fixtures are the Senate's action lists of May 13 and 14, 2026 (the last full week of the 2026
regular session), every bill on the May 14 list (Senate pages or House XML), the Senate and House
bill lists, and the House calendar (the September 16 veto session) and hearing list (empty out of
session). See tests/fixtures/mo_legislature/README.md. No test calls a live source.
"""

from __future__ import annotations

import gzip
from collections import Counter
from datetime import date
from pathlib import Path

import pytest
from kestrel_ingest.adapters.mo_legislature import endpoints as ep
from kestrel_ingest.adapters.mo_legislature.parse import (
    BillRef,
    NotFound,
    ShapeChanged,
    bill_ref,
    classify,
    house_chamber,
    parse_calendar,
    parse_daily,
    parse_hearings,
    parse_house_bill,
    parse_house_list,
    parse_senate_bill,
    parse_senate_list,
    person_name,
    senate_actions,
    senate_chamber,
)
from kestrel_ingest.openstates.identifiers import openstates_bill_key
from kestrel_ingest.pipeline.stage import bill_state

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "mo_legislature"
MAY13 = date(2026, 5, 13)
MAY14 = date(2026, 5, 14)


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def senate(bill: str) -> tuple[bytes, bytes, bytes]:
    return tuple(fixture(f"senate-{bill}-{p}") for p in ("page", "actions", "text"))  # type: ignore[return-value]


def name(ref: BillRef) -> str:
    return f"{ref.bill_type}{ref.number}"


# --- the change list ----------------------------------------------------------------------------


def test_the_senate_day_list_names_every_bill_acted_on_that_day() -> None:
    cards = parse_daily(fixture("daily-20260514"))
    assert len(cards) == 39  # the page's own "39 Bills"
    assert Counter(c.ref.bill_type for c in cards) == {
        "SB": 26,
        "HB": 10,
        "SCR": 1,
        "SJR": 1,
        "SRM": 1,
    }
    sb835 = cards[0]
    assert sb835.ref == BillRef("SB", 835) and sb835.senate_id == 417
    assert sb835.actions == (
        "S distributes CCR (5285S11.1SR)",
        "S distributes CCS (5285S.11S)",
        "H distributes CCR/CCS",
    )
    # A House bill on the Senate list links to house.mo.gov, which is never fetched: no id.
    hb1740 = next(c for c in cards if c.ref == BillRef("HB", 1740))
    assert hb1740.senate_id is None
    assert len(parse_daily(fixture("daily-20260513"))) == 29


def test_each_senate_card_lists_exactly_that_days_actions_on_the_bill_page() -> None:
    """The change list and the bill page agree, so a changed card always means a changed
    bill, and an unchanged card an unchanged day."""
    for day, raw in ((MAY14, "daily-20260514"), (MAY13, "daily-20260513")):
        for card in parse_daily(fixture(raw)):
            if (
                not card.ref.senate
                or not (FIXTURES / f"senate-{name(card.ref)}-actions.gz").exists()
            ):
                continue
            page = senate_actions(fixture(f"senate-{name(card.ref)}-actions"))
            assert Counter(card.actions) == Counter(
                a.description for a in page if a.acted_on == day
            ), card.ref


def test_a_changed_day_page_stops_the_parser() -> None:
    page = fixture("daily-20260514")
    with pytest.raises(ShapeChanged, match="day count"):
        parse_daily(page.replace(b">39 Bills<", b">40 Bills<"))
    with pytest.raises(ShapeChanged, match="actions, page says"):
        parse_daily(page.replace(b">3 Actions<", b">4 Actions<", 1))
    with pytest.raises(ShapeChanged, match="heading"):
        parse_daily(page.replace(b"Senate Action - 2026", b"Senate Activity"))


# --- bills ---------------------------------------------------------------------------------------


def test_a_senate_bill_snapshot() -> None:
    snap = parse_senate_bill(2026, BillRef("SB", 835), *senate("SB835"))
    assert (snap.source, snap.source_key, snap.jurisdiction_id) == (
        "mo-legislature",
        "2026/SB 835",
        ep.MO,
    )
    assert (snap.session_identifier, snap.bill_type, snap.base_number, snap.identifier) == (
        "2026",
        "SB",
        835,
        "SB 835",
    )
    assert snap.origin_chamber_id == "mo-upper"
    assert snap.title == "Modifies provisions relating to court procedures"
    assert snap.classification == ("bill",) and not snap.simple_resolution
    assert [(s.name_raw, s.kind, s.chamber_id) for s in snap.sponsors] == [
        ("Sandy Crawford", "primary", "mo-upper")
    ]
    assert len(snap.actions) == 46
    first, last = snap.actions[0], snap.actions[-1]
    assert (first.acted_on, first.chamber_id, first.classification) == (
        date(2025, 12, 1),
        "mo-upper",
        ("filing",),
    )
    assert (last.acted_on, last.description, last.chamber_id, last.actor) == (
        date(2026, 7, 13),
        "Signed by Governor",
        None,
        "executive",
    )
    assert [(v.source_version_key, v.version_label) for v in snap.versions] == [
        ("5285S.11T", "Truly Agreed to and Finally Passed"),
        ("5285H.07C", "House Committee Substitute"),
        ("5285S.05P", "Perfected"),
        ("5285S.04C", "Senate Committee Substitute"),
        ("5285S.02I", "Introduced"),
    ]
    assert all(v.media_type == "application/pdf" for v in snap.versions)
    assert bill_state(snap, date(2026, 11, 26)).stage == "enacted"


def test_senate_resolutions() -> None:
    srm = parse_senate_bill(2026, BillRef("SRM", 1), *senate("SRM1"))
    assert srm.classification == ("resolution",) and srm.simple_resolution
    scr = parse_senate_bill(2026, BillRef("SCR", 21), *senate("SCR21"))
    assert scr.classification == ("concurrent resolution",) and not scr.simple_resolution
    sjr = parse_senate_bill(2026, BillRef("SJR", 87), *senate("SJR87"))
    assert sjr.classification == ("joint resolution",)


def test_every_recorded_senate_bill_parses() -> None:
    for ref, _ in parse_senate_list(fixture("senate-list")):
        if (FIXTURES / f"senate-{name(ref)}-page.gz").exists():
            snap = parse_senate_bill(2026, ref, *senate(name(ref)))
            assert snap.actions and snap.versions and snap.sponsors, ref
            assert all(a.chamber_id in ("mo-upper", "mo-lower", None) for a in snap.actions)


def test_a_senate_page_for_another_bill_is_refused() -> None:
    with pytest.raises(ShapeChanged, match="the page is SB 835"):
        parse_senate_bill(2026, BillRef("SB", 889), *senate("SB835"))


def test_a_house_bill_snapshot() -> None:
    snap = parse_house_bill(2026, BillRef("HB", 1740), fixture("house-HB1740"))
    assert (snap.source_key, snap.identifier, snap.origin_chamber_id) == (
        "2026/HB 1740",
        "HB 1740",
        "mo-lower",
    )
    assert snap.title == "Modifies provisions relating to driving while intoxicated"
    assert snap.short_title == "DRIVING WHILE INTOXICATED"
    assert snap.subjects[:2] == ("CIVIL PENALTIES", "COURTS")
    assert snap.sponsors[0].name_raw == "Dave Griffith" and snap.sponsors[0].kind == "primary"
    assert len(snap.sponsors) == 17
    assert [v.source_version_key for v in snap.versions] == [
        "5381H.01I",
        "5381H.01P",
        "5381S.05C",
        "5381S.06F",
        "5381S.06T",
    ]
    by_text = {a.description: a for a in snap.actions}
    # A roll call's totals join the text, as the Open States path stores it (rule 8 parity).
    senate_passage = by_text["Third Read and Passed (S) - AYES: 32 NOES: 0 PRESENT: 0"]
    assert senate_passage.chamber_id == "mo-upper"
    assert senate_passage.classification == ("passage",)
    # Comments join the text with " - ".
    assert by_text["Reported to the House with... (H) - SS SCS"].chamber_id == "mo-lower"
    approved = by_text["Approved by Governor (G)"]
    assert (approved.chamber_id, approved.actor, approved.classification) == (
        "mo-lower",
        "executive",
        ("executive-signature",),
    )
    assert by_text["Delivered to Governor"].chamber_id is None
    assert bill_state(snap, date(2026, 11, 26)).stage == "enacted"


def test_every_recorded_house_bill_parses() -> None:
    for path in sorted(FIXTURES.glob("house-HB*.gz")):
        ref = bill_ref(path.name.removeprefix("house-").removesuffix(".gz"))
        snap = parse_house_bill(2026, ref, fixture(path.name.removesuffix(".gz")))
        assert snap.actions and snap.versions, ref


def test_the_house_error_page_is_not_found_and_a_wrong_file_is_refused() -> None:
    error = b"<!DOCTYPE html PUBLIC '-//W3C//DTD XHTML 1.0'>\n<html><title>Error</title></html>"
    with pytest.raises(NotFound):
        parse_house_bill(2026, BillRef("HB", 1), error)
    with pytest.raises(ShapeChanged, match="the file is HB 1740"):
        parse_house_bill(2026, BillRef("HB", 2097), fixture("house-HB1740"))


# --- lists ---------------------------------------------------------------------------------------


def test_the_bill_lists() -> None:
    listed = parse_senate_list(fixture("senate-list"))
    assert len(listed) == 1060  # three more entries have no page of their own
    assert listed[1] == (BillRef("SB", 835), 417)
    house, other = parse_house_list(fixture("house-list"))
    assert len(house) == 2100 and other == ["HC1"]
    assert Counter(r.bill_type for r in house) == {"HB": 1939, "HJR": 98, "HCR": 33, "HR": 30}


def test_the_calendar_and_hearings() -> None:
    calendar = parse_calendar(fixture("house-calendar"))
    assert [name(r) for r in calendar][:3] == ["HB2002", "HB2003", "HB2004"]
    assert len(calendar) == 12
    assert parse_hearings(fixture("house-hearings"), {MAY14}) == []  # out of session: empty


def test_hearings_on_the_day_only() -> None:
    """The recorded hearing list is empty out of session (the House keeps no past hearings), so
    this one is written from the House's documented format (XMLHearingExports.html). The live
    check waits for January."""
    body = (
        b"<ROOT><HearingInfo><CommitteeName>General Laws</CommitteeName>"
        b"<HearingDate>01/20/2027</HearingDate><HearingBills><HearingBill>"
        b"<CurrentBillString>HCS HB 1</CurrentBillString><BillType>HB</BillType>"
        b"<BillNumber>1</BillNumber></HearingBill><HearingBill><BillType>SB</BillType>"
        b"<BillNumber>5</BillNumber></HearingBill></HearingBills></HearingInfo>"
        b"<HearingInfo><HearingDate>01/21/2027</HearingDate><HearingBills><HearingBill>"
        b"<BillType>HB</BillType><BillNumber>2</BillNumber></HearingBill></HearingBills>"
        b"</HearingInfo></ROOT>"
    )
    assert parse_hearings(body, {date(2027, 1, 20)}) == [BillRef("HB", 1), BillRef("SB", 5)]


# --- identity and rules --------------------------------------------------------------------------


def test_bill_identity_matches_the_open_states_path() -> None:
    """Rule 6 and decision 0144: a Missouri substitute keys to the bill it names, so the fast
    adapter's SB 914 and Open States' 'SS SB 914' are one bill."""
    for raw, ref in (
        ("SB 835", BillRef("SB", 835)),
        ("SS SB 914", BillRef("SB", 914)),
        ("HCS SS# 2 SB 1233", BillRef("SB", 1233)),
        ("SS SJR 87", BillRef("SJR", 87)),
        ("HB 1740", BillRef("HB", 1740)),
    ):
        key, _ = openstates_bill_key(ep.MO, "mo", "2026", ref.chamber_id, raw)
        assert (key.bill_type, key.base_number, key.chamber_id) == (
            ref.bill_type,
            ref.number,
            ref.chamber_id,
        ), raw
    assert bill_ref("HB1740") == bill_ref("HB 1740") == BillRef("HB", 1740)
    with pytest.raises(ShapeChanged):
        bill_ref("HC1")


def test_action_chambers_follow_the_text() -> None:
    assert senate_chamber("S First Read") == "mo-upper"
    assert senate_chamber("H Informal Calendar Senate Bills for Third Reading (HCS)") == "mo-lower"
    assert senate_chamber("Signed by House Speaker") == "mo-lower"
    assert senate_chamber("Signed by Senate President Pro Tem") == "mo-upper"
    assert senate_chamber("Delivered to Governor") is None
    assert house_chamber("Read First Time (H)") == "mo-lower"
    assert house_chamber("Reported to the Senate and First Read (S)") == "mo-upper"
    assert house_chamber("Truly Agreed To and Finally Passed") == "mo-lower"
    assert house_chamber("Delivered to Governor") is None


def test_classification_and_names() -> None:
    assert classify("Third Read and Passed (S)") == ("passage",)
    assert classify("Referred: General Laws(H)") == ("referral-committee",)
    assert classify("Vetoed in Part by Governor (G)") == ("executive-veto-line-item",)
    assert classify("Vetoed by Governor (G)") == ("executive-veto",)
    assert person_name("Coleman, Mary Elizabeth") == "Mary Elizabeth Coleman"
    assert person_name("Gregory (21)") == "Gregory"


def test_dates_are_the_legislatures_own_days() -> None:
    """Rule 7: a Missouri action date is the date the source prints, with no time zone shift.
    The session year moves to the next year on December 1 (prefiling)."""
    snap = parse_house_bill(2026, BillRef("HB", 1740), fixture("house-HB1740"))
    assert snap.actions[0].acted_on == date(2025, 12, 1)
    assert ep.session_year(date(2025, 12, 1)) == 2026
    assert ep.session_year(date(2026, 11, 30)) == 2026
    assert ep.house_code(2026) == "261"
    assert ep.house_bill_url(2026, "HB", 1740).endswith("/xml/261-HB1740.xml")


def test_no_endpoint_is_on_house_mo_gov() -> None:
    """`house.mo.gov` has a 120 second Crawl-delay and disallows `/*?`: never fetched."""
    from urllib.parse import urlsplit

    urls = [
        ep.daily_actions_url(MAY14, 2026),
        ep.senate_list_url(2026),
        ep.senate_bill_url(2026, 417),
        ep.senate_actions_url(2026, 417, "SB", 835),
        ep.senate_text_url(2026, 417),
        ep.house_list_url(2026),
        ep.house_calendar_url(2026),
        ep.house_hearings_url(2026),
        ep.house_bill_url(2026, "HB", 1),
    ]
    assert {urlsplit(u).hostname for u in urls} == {"www.senate.mo.gov", "documents.house.mo.gov"}
