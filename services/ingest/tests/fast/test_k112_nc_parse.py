"""K-112 North Carolina parsers on the payloads recorded once from ncleg.gov (rule 14).

Each feed, page, and transcript in tests/fixtures/nc_ncleg parses into the values the site
shows for it; the expected values below were read off the same pages by hand.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from kestrel_ingest.adapters.nc_ncleg import parse
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.snapshot import BillSnapshot

from fast import nc_fixtures as nc

ET = ZoneInfo("America/New_York")


def snapshot(code: str) -> BillSnapshot:
    page = nc.raw(f"page-{code}.html")
    transcripts = {
        parse.roll_call_url(nc.YEAR, r.letter, r.number): nc.raw(f"roll-{r.letter}-{r.number}.html")
        for r in parse.bill_page(page).votes
    }
    return parse.snapshot(nc.YEAR, nc.ref(code), nc.raw(f"history-{code}.xml"), page, transcripts)


def test_the_chamber_action_feed_names_bills_by_link_and_actions_by_guid() -> None:
    actions = parse.chamber_actions(nc.raw("actions-S-06-22-2026-06-25-2026.xml"))
    assert len(actions) == 174
    first = actions[0]
    assert first == parse.FeedAction(
        parse.BillRef("H", 34), "H34_155540", date(2026, 6, 22), "Reptd Fav"
    )
    # The titles carry a .NET type name, never a bill title; the parser does not read them.
    assert b"AnonymousDelegate" in nc.raw("actions-S-06-22-2026-06-25-2026.xml")
    assert len({a.action_id for a in actions}) == len(actions)
    assert {a.acted_on for a in actions} <= {date(2026, 6, d) for d in range(22, 26)}


def test_the_listing_has_every_bill_of_the_session() -> None:
    bills = parse.listing(nc.raw("listing-2025.xml"))
    assert len(bills) == 2342
    assert Counter(b.letter for b in bills) == {"H": 1249, "S": 1093}
    assert parse.BillRef("H", 1) in bills  # HR 1, House Temporary Rules


def test_a_bill_snapshot_from_its_history_page_and_roll_calls() -> None:
    snap = snapshot("H34")
    assert (snap.source, snap.source_key, snap.session_identifier) == (
        "nc-ncleg",
        "2025/H34",
        "2025",
    )
    assert (snap.bill_type, snap.base_number, snap.identifier) == ("HB", 34, "HB 34")
    assert snap.origin_chamber_id == "nc-lower"
    assert snap.title == "Strengthen Medicaid Provider Controls."
    assert snap.introduced_on == date(2025, 2, 3)
    assert not snap.simple_resolution
    assert len(snap.actions) == 29
    filed, *_ = snap.actions
    assert (filed.acted_on, filed.chamber_id, filed.description, filed.classification) == (
        date(2025, 2, 3),
        "nc-lower",
        "Filed",
        ("filing",),
    )
    by_text = {a.description: a for a in snap.actions}
    referral = by_text[
        "Re-ref to the Com on Judiciary 2, if favorable,"
        " Rules, Calendar, and Operations of the House"
    ]
    assert referral.classification == ("referral-committee",)
    assert referral.committee_ref == "Judiciary 2"
    third = [a for a in snap.actions if a.description == "Passed 3rd Reading"]
    assert [(a.acted_on, a.chamber_id) for a in third] == [
        (date(2025, 3, 4), "nc-lower"),
        (date(2026, 6, 23), "nc-upper"),
    ]
    assert all(a.classification == ("reading-3", "passage") for a in third)

    assert [(s.name_raw, s.kind, s.ordinal) for s in snap.sponsors[:5]] == [
        ("Lambeth", "primary", 1),
        ("Zenger", "primary", 2),
        ("K. Hall", "primary", 3),
        ("Cotham", "primary", 4),
        ("Balkcom", "cosponsor", 1),
    ]
    assert len(snap.sponsors) == 28
    assert snap.sponsors[0].source_member_id == "H/646"
    assert [(v.source_version_key, v.version_label) for v in snap.versions] == [
        ("H34v0", "Filed"),
        ("H34v1", "Edition 1"),
        ("H34v2", "Edition 2"),
        ("H34v3", "Edition 3"),
        ("H34v4", "Edition 4"),
    ]
    assert snap.versions[0].url == "https://www.ncleg.gov/Sessions/2025/Bills/House/PDF/H34v0.pdf"

    second = {v.source_key: v for v in snap.votes}["nc-ncleg/2025/S/607"]
    assert second.chamber_id == "nc-upper"
    assert second.voted_at == datetime(2026, 6, 23, 16, 25, tzinfo=ET)
    assert second.voted_on == date(2026, 6, 23)
    assert (second.motion, second.motion_kind, second.result) == (
        "Second Reading",
        "passage",
        "pass",
    )
    assert second.reported_counts == {
        "aye": 45,
        "nay": 0,
        "not_voting": 0,
        "absent": 5,
        "excused": 0,
    }
    casts = {c.name_raw: c.position for c in second.casts}
    assert casts["Adcock"] == "aye" and casts["B. Newton"] == "aye"
    assert casts["Batch"] == "absent" and casts["Moffitt"] == "absent"


def test_the_executive_actions_and_session_law() -> None:
    snap = snapshot("H83")
    by_text = {a.description: a for a in snap.actions}
    assert by_text["Pres. To Gov. 6/25/2026"].classification == ("executive-receipt",)
    signed = by_text["Signed by Gov. 7/2/2026"]
    assert (signed.classification, signed.actor) == (("executive-signature",), "executive")
    assert by_text["Ch. SL 2026-34"].classification == ("became-law",)
    assert [v.version_label for v in snap.versions][-2:] == ["Ratified", "SL 2026-34"]
    assert [s.name_raw for s in snap.sponsors if s.kind == "primary"] == ["Torbett"]


@pytest.mark.parametrize("code", nc.BILLS)
def test_every_recorded_roll_call_adds_up(code: str) -> None:
    """Vote sums (AGENTS.md section 6): casts by position equal the printed counts."""
    snap = snapshot(code)
    assert snap.votes
    for vote in snap.votes:
        assert counts_match(vote) is True, vote.source_key
        assert vote.reported_counts["aye"] + vote.reported_counts["nay"] > 0


def test_motion_kinds_of_recorded_subjects() -> None:
    kinds = {v.motion: v.motion_kind for code in nc.BILLS for v in snapshot(code).votes}
    assert kinds == {
        "Second Reading": "passage",
        "Amendment 1": "amendment",
        "Amendment 3": "amendment",
        "M11 Concur": "concurrence",
        "Amendment 4 Motion 1 To Table": "procedural",
        "Amendment 1 Motion 1 To Table": "procedural",
        "Conference Rpt Third Reading": "passage",
        "Conference Rpt Second Reading": "passage",
        "R3 Ruled Mat'l C RPT Adoption": "passage",
        "R2 Ruled Mat'l C RPT Adoption": "passage",
        "R2 Ruled Mat'l C RPT Adoption M4 Previous Question": "procedural",
        "Motion 9 To Concur": "concurrence",
        "A1 Warren Second Reading": "amendment",
    }
    assert parse.motion_kind("Override Veto") == "override"


def test_a_failed_concurrence_vote_is_a_fail() -> None:
    vote = {v.source_key: v for v in snapshot("S876").votes}["nc-ncleg/2025/S/593"]
    assert (vote.result, vote.reported_counts["aye"], vote.reported_counts["nay"]) == (
        "fail",
        0,
        42,
    )
    assert Counter(c.position for c in vote.casts) == {"nay": 42, "absent": 8}


def test_a_changed_page_stops_with_a_clear_error() -> None:
    page = nc.raw("page-H34.html").replace(b'fw-bold pe-0">RCS#:', b'fw-bold pe-0">Roll:')
    with pytest.raises(parse.ShapeChanged, match="have no row"):
        parse.bill_page(page)
    with pytest.raises(parse.ShapeChanged):
        parse.bill_page(b"<html>maintenance</html>")
    with pytest.raises(parse.ShapeChanged):
        parse.chamber_actions(b"<html/>")
    transcript = nc.raw("roll-S-607.html").replace(b"Ayes (Democrat)", b"Yeas (Democrat)")
    with pytest.raises(parse.ShapeChanged, match="position"):
        parse.transcript(transcript)


def test_a_transcript_whose_names_do_not_add_up_keeps_counts_and_is_marked() -> None:
    page = nc.raw("page-H34.html")
    row = next(r for r in parse.bill_page(page).votes if r.key == "S/607")
    body = nc.raw("roll-S-607.html").replace(b"Adcock; ", b"")
    vote = parse.vote_snap(nc.YEAR, row, body)
    assert vote.count_failed and vote.casts == () and vote.reported_counts["aye"] == 45
    assert counts_match(vote) is False


def test_the_session_year_is_the_bienniums_first() -> None:
    assert parse.session_year(date(2025, 3, 1)) == 2025
    assert parse.session_year(date(2026, 11, 26)) == 2025
    assert parse.session_year(date(2027, 1, 14)) == 2027


def test_an_action_dated_at_midnight_eastern_keeps_its_day() -> None:
    """Rule 7: the feed's midnight pubDate is the Eastern legislative day, not the UTC one."""
    actions = parse.chamber_actions(nc.raw("actions-H-06-22-2026-06-25-2026.xml"))
    assert min(a.acted_on for a in actions) == date(2026, 6, 22)
