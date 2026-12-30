"""K-138 New Hampshire dump parser, on the files recorded once from `gc.nh.gov/dynamicdatadump/`
(tests/fixtures/nh_gencourt, 2026-11-27, by `kestrel_ingest.adapters.nh_gencourt.record`). No
test calls the General Court (rule 14).

Checked here: every bill of the year parses; one bill's whole record (HB 1369: a veto both
chambers overrode, with roll call totals and positions); the roll call sums; action dates (the
journal's day, a notice's entry day, and the 11:30 PM boundary of rule 7); a retained bill's
key; House Rule 47; and a changed file shape stops the parse.
"""

from __future__ import annotations

import gzip
from collections import Counter
from datetime import date, datetime
from functools import cache
from pathlib import Path

import pytest
from kestrel_ingest.adapters.nh_gencourt.parse import (
    FILES,
    NH,
    SOURCE,
    DocketRow,
    Dump,
    ShapeChanged,
    acted_on,
    classify,
    committee_ref,
    docket_rows,
    journal_days,
    parse_dump,
    rows,
)
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.snapshot import BillSnapshot

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "nh_gencourt"


@cache
def recorded() -> dict[str, bytes]:
    return {n: gzip.decompress((FIXTURES / f"{f}.gz").read_bytes()) for n, f in FILES.items()}


@cache
def snapshots() -> dict[str, BillSnapshot]:
    skipped: list[str] = []
    snaps = parse_dump(Dump(recorded()), skipped)
    assert skipped == []
    return {s.identifier: s for s in snaps}


def test_every_bill_of_the_year_parses() -> None:
    snaps = snapshots()
    assert len(snaps) == 1386  # every 2026 bill with Docket rows; all are in the LSR table
    assert {s.session_identifier for s in snaps.values()} == {"2025-2026"}  # the term
    assert {s.jurisdiction_id for s in snaps.values()} == {NH}
    assert {s.source for s in snaps.values()} == {SOURCE}
    types = Counter(s.bill_type for s in snaps.values())
    assert set(types) <= {"HB", "SB", "HR", "SR", "HCR", "SCR", "HJR", "SJR", "CACR"}
    assert all(s.title for s in snaps.values())
    assert all(s.origin_chamber_id in ("nh-lower", "nh-upper") for s in snaps.values())


def test_a_veto_both_chambers_overrode() -> None:
    s = snapshots()["HB 1369"]
    assert s.source_key == "2026/HB1369"
    assert (s.bill_type, s.base_number, s.origin_chamber_id) == ("HB", 1369, "nh-lower")
    assert s.title.startswith("(New Title) relative to the manner of posting the warrant")
    assert s.introduced_on == date(2026, 1, 7)
    assert s.sponsors[0].kind == "primary" and s.sponsors[0].source_member_id
    assert all(p.kind == "cosponsor" for p in s.sponsors[1:])

    intro = next(a for a in s.actions if a.description.startswith("Introduced 01/07/2026"))
    # Entered on 12/2/2025, ahead of the day; the journal (HJ 1) gives the day.
    assert intro.acted_on == date(2026, 1, 7)
    assert intro.classification == ("introduction", "referral-committee")
    assert intro.committee_ref == "Municipal and County Government"
    veto = next(a for a in s.actions if a.description.startswith("Vetoed by Governor"))
    assert (veto.acted_on, veto.chamber_id, veto.actor) == (date(2026, 6, 19), None, "executive")
    assert veto.classification == ("executive-veto",)
    overrides = [a for a in s.actions if "veto-override-passage" in a.classification]
    assert [(a.acted_on, a.chamber_id) for a in overrides] == [
        (date(2026, 8, 19), "nh-lower"),
        (date(2026, 8, 19), "nh-upper"),  # the journal (SJ 15) is not the recessed June day
    ]
    assert s.actions[-1].classification == ("became-law",)

    house, senate = sorted(s.votes, key=lambda v: v.chamber_id)
    assert house.source_key == "2026/H/HB1369/20260819/305-12"
    assert house.reported_counts == {"yea": 305, "nay": 12}
    assert (house.motion_kind, house.threshold, house.result) == (
        "override",
        "two_thirds_present",
        "pass",
    )
    assert house.voted_at is not None and house.voted_at.hour == 11  # the summary's own time
    assert len(house.casts) == 384 and counts_match(house) is True
    assert senate.source_key == "2026/S/HB1369/20260819/24-0"
    assert (house.day_seq, senate.day_seq) == (314, 88)
    assert senate.reported_counts == {"yea": 24, "nay": 0}
    assert senate.voted_at is None  # the Senate summary gives the day only
    assert len(senate.casts) == 24 and counts_match(senate) is True


def test_every_roll_call_adds_up_or_waits_for_review() -> None:
    """Section 6, vote sums: casts by position equal the reported counts, or the casts are
    left out and the vote fails the check (count_failed) for review."""
    votes = [(s.identifier, v) for s in snapshots().values() for v in s.votes]
    # 440: three House "Special Order" roll calls the Docket dated as notices are one vote
    # each with their summary row's names, no longer a second copy with totals only (K-356,
    # decision 0427).
    assert len(votes) == 440
    with_casts = [v for _, v in votes if v.casts]
    assert len(with_casts) == 402
    assert all(counts_match(v) is True for v in with_casts)
    # One Senate roll call whose positions the dump lists with one yea too few.
    assert [(b, v.source_key) for b, v in votes if v.count_failed] == [
        ("HB 1793", "2026/S/HB1793/20260514/14-8")
    ]
    # The rest give totals only: first-year roll calls of retained bills (the roll call files
    # hold the current year), and motions the summary lists under no bill.
    totals_only = [v for _, v in votes if not v.casts and not v.count_failed]
    assert all(v.reported_counts for v in totals_only)
    assert len({v.source_key for _, v in votes}) == len(votes)


def test_a_retained_bill_keeps_its_number_under_the_second_year() -> None:
    """Rule 6 and decision 0189: HB 561 of 2025 was retained in committee. The dump files its
    rows, 2025's included, under 2026, as Open States does; both sources key it to the 2025-2026
    term (decision 0389)."""
    s = snapshots()["HB 561"]
    assert (s.session_identifier, s.source_key) == ("2025-2026", "2026/HB561")
    assert s.actions[0].acted_on == date(2025, 1, 9)  # "Introduced (in recess of) 01/09/2025"


def _row(text: str, entered: str, edited: str | None = None) -> DocketRow:
    at = datetime.strptime(entered, "%Y-%m-%d %H:%M")
    return DocketRow(
        "2026",
        "0001",
        at,
        "HB1",
        "H",
        text,
        datetime.strptime(edited, "%Y-%m-%d %H:%M") if edited else at,
    )


def test_action_dates() -> None:
    # A notice cites the meeting to come: the action is the notice, on its entry day.
    notice = _row("Public Hearing: 02/04/2026 10:00 am LOB 201", "2026-01-29 10:05")
    assert acted_on(notice) == date(2026, 1, 29)
    # A row entered later than the day it cites.
    late = _row(
        " Committee Report: Inexpedient to Legislate  10/22/2026 (Vote 14-0;)", "2026-10-23 09:26"
    )
    assert acted_on(late) == date(2026, 10, 22)
    # A cited day after the last edit is not a past action's day.
    ahead = _row("Special Order to 03/12/2026, Without Objection, MA", "2026-03-05 11:00")
    assert acted_on(ahead) == date(2026, 3, 5)
    # Rule 7: an action entered at 11:30 PM Eastern stays on that day.
    night = _row("Retained in Committee", "2026-03-12 23:30")
    assert acted_on(night) == date(2026, 3, 12)


def test_a_journal_gives_its_rows_one_day() -> None:
    rows_ = [
        _row("Ought to Pass: MA VV 03/12/2026  HJ 8  P. 3", "2026-03-12 15:00"),
        _row("Ought to Pass: MA VV 03/12/2026  HJ 8  P. 4", "2026-03-12 15:10"),
        _row("Ought to Pass: MA VV 03/13/2026  HJ 8  P. 5", "2026-03-13 09:00"),  # a slip
        _row("Enrolled Adopted, VV, (In recess 03/05/2026); SJ 8", "2026-03-12 16:00"),
    ]
    journals = journal_days(rows_)
    assert journals[("HJ", 8, 2026)] == date(2026, 3, 12)
    assert ("SJ", 8, 2026) not in journals  # a recess row cites the day the session began
    assert acted_on(rows_[2], journals) == date(2026, 3, 12)


def test_classes() -> None:
    assert classify("Signed by Governor Ayotte 07/15/2026; Chapter 0101; eff. 01/01/2027") == (
        "executive-signature",
    )
    assert classify("Ought to Pass with Amendment 2026-0321h: MA VV 03/05/2026  HJ 6") == (
        "amendment-passage",
        "passage",
    )
    assert classify("Ought to Pass: MA, VV; Refer to Finance Rule 4-5; 01/30/2026; SJ 3") == ()
    assert classify("Inexpedient to Legislate: MA VV 01/08/2026  HJ 2  P. 9") == ("failure",)
    assert classify("Introduced and Adopted VV 12/04/2024  HJ 1") == ("introduction", "passage")
    assert classify("Committee Report: Referred to Interim Study, 02/05/2026; Vote 5-0; CC") == ()
    assert classify("Lay HB1002 on Table (Rep. Guthrie): MA RC 187-157 02/12/2026  HJ 4") == (
        "deferral",
    )
    assert committee_ref("Introduced 01/08/2025 and Referred to Judiciary; SJ 2") == "Judiciary"
    assert committee_ref("Referred to Finance 03/12/2026  HJ 8  P. 22") == "Finance"
    assert committee_ref("Rereferred to Committee, MA, VV; 03/13/2025; SJ 7") is None


def test_house_rule_47_holds_passage_for_finance() -> None:
    """An Ought to Pass vote on a bill then referred to Finance is not passage: HB 54 of 2025."""
    s = snapshots()["HB 54"]
    otp = next(a for a in s.actions if a.description.startswith("Ought to Pass: MA RC 358-14"))
    assert "passage" not in otp.classification
    assert any("passage" in a.classification and a.chamber_id == "nh-lower" for a in s.actions)


def test_a_changed_shape_stops_the_parse() -> None:
    body = recorded()["docket"]
    first = body.decode("utf-8-sig").splitlines()[0]
    with pytest.raises(ShapeChanged, match="Docket.txt line 1: 8 columns, expected 7"):
        rows("docket", (first + "|extra\r\n").encode())
    assert len(docket_rows(body)) == 25512
