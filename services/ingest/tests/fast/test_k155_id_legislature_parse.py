"""K-155 Idaho parser on pages recorded once from the Legislature (rule 14, decision 0245).

The fixtures are in tests/fixtures/id_legislature (README.md there). No test calls the site.
"""

from __future__ import annotations

import gzip
from datetime import date
from pathlib import Path

import pytest
from kestrel_ingest.adapters.id_legislature.live import row_digest, table_digest
from kestrel_ingest.adapters.id_legislature.parse import (
    HOUSE,
    ID,
    SENATE,
    ShapeChanged,
    classify,
    parse_bill,
    parse_list,
)
from kestrel_ingest.adapters.id_legislature.record import BILLS
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.stage import final_stage
from kestrel_ingest.snapshot import BillSnapshot

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "id_legislature"


def page(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.html.gz").read_bytes())


def bill(number: str) -> BillSnapshot:
    return parse_bill(page(f"bill-{number}"), 2026, number)


def stage(snap: BillSnapshot) -> str:
    return final_stage(
        snap.origin_chamber_id, snap.actions, simple_resolution=snap.simple_resolution
    )


def test_the_list_page_has_every_2026_measure() -> None:
    rows = parse_list(page("list-2026"))
    assert len(rows) == 763
    by = {r.number: r for r in rows}
    assert set(BILLS) <= set(by)
    assert by["H0500"].title == "Electric-assisted bicycles"
    assert (by["H0500"].status, by["H0500"].mark) == ("LAW", "+")
    assert by["S1441"].status == "S 14th Ord"
    assert by["H0674"].status == "VETOED"
    assert by["SCR114"].status == "H Held at Desk"
    # The 2026 session's House bills start where 2025's ended (H 488).
    assert (
        min(int(r.number[1:]) for r in rows if r.number[:1] == "H" and r.number[1].isdigit()) == 489
    )


def test_the_list_digest_ignores_the_page_frame() -> None:
    body = page("list-2026")
    # WordPress writes a fresh nonce and time into each response; the measure table is the same.
    reframed = body.replace(b'"ajaxNonce":"', b'"ajaxNonce":"x').replace(
        b"2026-11-27T", b"2026-11-28T"
    )
    assert reframed != body and table_digest(reframed) == table_digest(body)
    moved = body.replace(b">LAW<", b">VETOED<", 1)
    assert table_digest(moved) != table_digest(body)
    changed = [
        (a.number, a.status, b.status)
        for a, b in zip(parse_list(body), parse_list(moved), strict=True)
        if row_digest(a) != row_digest(b)
    ]
    assert len(changed) == 1 and changed[0][1:] == ("LAW", "VETOED")


def test_an_enacted_house_bill() -> None:
    snap = bill("H0500")
    assert (snap.jurisdiction_id, snap.session_identifier) == (ID, "2026")
    assert (snap.bill_type, snap.base_number, snap.identifier) == ("H", 500, "H 500")
    assert snap.origin_chamber_id == HOUSE and snap.classification == ("bill",)
    assert snap.title.startswith("MOTOR VEHICLES – Amends existing law")
    assert [s.name_raw for s in snap.sponsors if s.kind == "primary"] == [
        "JUDICIARY, RULES AND ADMINISTRATION COMMITTEE"
    ]
    # The members who carried it on each floor (K-364, decision 0434).
    assert [(s.name_raw, s.chamber_id) for s in snap.sponsors if s.kind == "floor"] == [
        ("Mathias", HOUSE),
        ("Ricks", SENATE),
    ]
    assert snap.introduced_on == date(2026, 1, 20)
    assert snap.session_law_cite == "2026 Idaho Session Laws, chapter 24"
    assert snap.effective_on == date(2026, 7, 1)
    assert [v.url for v in snap.versions] == [
        "https://legislature.idaho.gov/wp-content/uploads/sessioninfo/2026/legislation/H0500.pdf"
    ]
    assert stage(snap) == "enacted"
    # The chamber follows the bill: to the Senate after House passage, and back for enrolling.
    chambers = [(a.acted_on.isoformat(), a.chamber_id) for a in snap.actions]
    assert chambers[4] == ("2026-02-09", HOUSE)
    assert chambers[5] == ("2026-02-10", SENATE)  # "Received from the House passed"
    assert chambers[6] == ("2026-02-10", SENATE)  # a row with no date is the day above it
    assert chambers[10] == ("2026-03-10", HOUSE)  # "Returned from Senate Passed"
    assert chambers[12] == ("2026-03-12", SENATE)
    assert chambers[14] == ("2026-03-13", HOUSE)
    referral = snap.actions[1]
    assert referral.classification == ("referral-committee",)
    assert referral.committee_ref == "Transportation & Defense"
    # The roll call names are kept out of the description and stored as casts.
    third = snap.actions[4]
    assert third.description == "Read Third Time in Full – PASSED - 68-0-2 Title apvd - to Senate"
    assert third.classification == ("reading-3", "passage")


def test_roll_calls_add_up() -> None:
    for number in BILLS:
        for vote in bill(number).votes:
            assert counts_match(vote) is True, (number, vote.source_key)
    house, senate = bill("H0500").votes
    assert (house.day_seq, senate.day_seq) == (5, 10)
    assert (house.chamber_id, house.voted_on, house.result) == (HOUSE, date(2026, 2, 9), "pass")
    assert house.reported_counts == {"aye": 68, "nay": 0, "absent": 2}
    names = [c.name_raw for c in house.casts]
    assert "Crane(12)" in names and "Mr. Speaker" in names and "Vander Woude" in names
    assert {c.name_raw for c in house.casts if c.position == "absent"} == {"Burgoyne", "Wisniewski"}
    assert senate.motion == "Read third time in full"
    # "Absent and excused" counts as absent; an acting member keeps its brackets.
    assert [c.name_raw for c in senate.casts if c.position == "absent"] == ["Semmelroth"]
    assert "Coho(Lenney)" in [c.name_raw for c in senate.casts]
    failed = bill("H0569").votes[0]
    assert failed.result == "fail" and failed.reported_counts == {"aye": 31, "nay": 38, "absent": 1}


def test_unnamed_counts_and_voice_votes_write_no_vote() -> None:
    hcr = bill("HCR020")  # two voice votes, under suspended rules
    assert hcr.votes == ()
    assert [s.name_raw for s in hcr.sponsors if s.kind == "primary"] == ["MONKS", "RUBEL"]
    approp = bill("H0968")  # "Rules Suspended: Ayes 65 Nays 0 Abs/Excd 5" has no names
    assert [v.reported_counts["aye"] for v in approp.votes] == [53, 28]


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        ("H0500", "enacted"),
        ("S1221", "enacted"),
        ("H0968", "enacted"),  # signed with line item vetoes
        ("H0674", "vetoed"),
        ("H0569", "dead"),
        ("H0610", "dead"),  # passed the House, failed in the Senate
        ("H0526", "in_second_chamber"),
        ("S1441", "passed_committee"),
        ("SCR114", "in_second_chamber"),
        ("H0746", "passed_committee"),
        ("S1422", "passed_committee"),
        ("H0589", "introduced"),
        ("H0834", "passed_committee"),
        ("HCR020", "passed_both"),  # concurrent resolutions go to the Secretary of State
        ("HJM009", "passed_both"),
    ],
)
def test_stages(number: str, expected: str) -> None:
    assert stage(bill(number)) == expected


def test_the_executive_rows() -> None:
    assert classify("Delivered to Governor at 2:30 p.m. on March 13, 2026") == (
        "executive-receipt",
    )
    assert "executive-receipt" not in classify(
        "Reported signed by the Speaker & ordered delivered to Governor"
    )
    assert classify("Returned from Governor vetoed on April 28, 2026") == ("executive-veto",)
    line_item = bill("H0968").actions[-1]
    assert line_item.classification == ("executive-veto-line-item", "executive-signature")
    s1221 = bill("S1221")
    assert s1221.actions[-1].chamber_id == SENATE
    assert s1221.session_law_cite == "2026 Idaho Session Laws, chapter 10"


def test_a_senate_bill_moves_between_chambers() -> None:
    snap = bill("S1221")
    assert snap.origin_chamber_id == SENATE
    by_text = {a.description: a.chamber_id for a in snap.actions}
    assert by_text["Received from the Senate, Filed for First Reading"] == HOUSE
    assert by_text["Returned From House Passed; referred to enrolling"] == SENATE
    assert (
        by_text["Reported enrolled; signed by President; to House for signature of Speaker"]
        == SENATE
    )
    assert by_text["Received from Senate; Signed by Speaker; Returned to Senate"] == HOUSE
    assert by_text["Reported signed by the Speaker & ordered delivered to Governor"] == SENATE


def test_a_changed_page_shape_raises() -> None:
    body = page("bill-H0500")
    with pytest.raises(ShapeChanged, match="bill tables"):
        parse_bill(body.replace(b'class="bill-table"', b'class="other"', 1), 2026, "H0500")
    with pytest.raises(ShapeChanged, match="heading"):
        parse_bill(body, 2026, "H0501")
    with pytest.raises(ShapeChanged, match="not MM/DD"):
        parse_bill(body.replace(b"  01/20  ", b"  Jan 20  "), 2026, "H0500")
    with pytest.raises(ShapeChanged, match="Legislation by Bill Number"):
        parse_list(b"<html>maintenance</html>")
