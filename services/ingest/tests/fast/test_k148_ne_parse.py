"""K-148 Nebraska Legislature parser on fixtures recorded once from nebraskalegislature.gov
(tests/fixtures/ne_legislature, rule 14). No test calls the live site.

Checked here: the calendar lists (with the empty-agenda page and a changed shape), bill identity
as the Open States reader has it (decision 0144), each bill's actions and stages, every recorded
vote's casts against its totals, and the legislature calendar.
"""

from __future__ import annotations

import gzip
import json
from datetime import date
from pathlib import Path

import pytest
from kestrel_ingest.adapters.ne_legislature.parse import (
    CHAMBER,
    NE,
    ShapeChanged,
    agenda_url,
    bill_url,
    classify,
    convening_day,
    document,
    first_year,
    introduced_url,
    legislature_name,
    legislature_of,
    parse_bill,
    parse_bill_page,
    parse_list,
    parse_vote_page,
    summary_url,
    vote_url,
)
from kestrel_ingest.openstates.identifiers import parse_openstates_identifier

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ne_legislature"
MANIFEST: dict[str, str] = json.loads((FIXTURES / "manifest.json").read_text())

# Document IDs of the recorded bills.
BILLS = {
    "LB737": 63128,  # enacted
    "LB1237A": 65234,  # became law without the governor's signature
    "LB878": 63092,  # vetoed, override failed
    "LB1050": 63185,  # cloture failed, then indefinitely postponed
    "LR508": 65816,  # a simple resolution, adopted
    "LR5CA": 59576,  # a constitutional amendment, indefinitely postponed
}


def recorded(url: str) -> bytes:
    return gzip.decompress((FIXTURES / MANIFEST[url]).read_bytes())


def bill(name: str) -> bytes:
    return recorded(bill_url(BILLS[name]))


def votes_of(name: str) -> dict[int, bytes]:
    return {k: recorded(vote_url(k)) for k in parse_bill_page(bill(name)).vote_keys}


# --- lists ----------------------------------------------------------------------------------


def test_agenda_lists_its_bills_once_each() -> None:
    rows = parse_list(recorded(agenda_url(date(2026, 4, 9))))
    names = [r.document for r in rows]
    assert names[0] == "LB737" and rows[0].document_id == 63128
    assert len(names) == len(set(names)) == 55


def test_introduced_and_summary_lists() -> None:
    assert [(r.document, r.document_id) for r in parse_list(
        recorded(introduced_url(date(2026, 4, 9)))
    )] == [("LR508", 65816)]  # fmt: skip
    assert [r.document for r in parse_list(recorded(introduced_url(date(2026, 3, 6))))] == [
        "LB1237A"
    ]
    jan10 = {r.document: r.document_id for r in parse_list(
        recorded(introduced_url(date(2025, 1, 10)))
    )}  # fmt: skip
    assert jan10["LR5CA"] == 59576
    summary = parse_list(recorded(summary_url(date(2026, 4, 17))))
    assert len(summary) > 1000 and {"LB1050", "LR508", "LR5CA"} <= {r.document for r in summary}


def test_empty_days() -> None:
    # A header-only CSV, and the agenda page the CSV print falls back to on a day off.
    assert parse_list(recorded(introduced_url(date(2026, 11, 27)))) == []
    assert parse_list(recorded(summary_url(date(2026, 11, 27)))) == []
    assert parse_list(recorded(agenda_url(date(2026, 11, 27)))) == []
    assert parse_list(recorded(agenda_url(date(2026, 4, 16)))) == []
    assert parse_list(b"") == []


def test_changed_list_shape_raises() -> None:
    with pytest.raises(ShapeChanged):
        parse_list(b"\nBill,Number\nLB1,1\n")
    with pytest.raises(ShapeChanged):
        parse_list(b"<html><title>Error</title></html>")
    page = recorded(agenda_url(date(2026, 11, 27))).replace(
        b"</body>", b"<a href='/bills/view_bill.php?DocumentID=1'>LB1</a></body>"
    )
    with pytest.raises(ShapeChanged):
        parse_list(page)  # an agenda page that names a bill is not an empty list


# --- identity -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "bill_type", "number", "identifier"),
    [
        ("LB737", "LB", 737, "LB 737"),
        ("LB1237A", "LBA", 1237, "LB 1237A"),
        ("LR508", "LR", 508, "LR 508"),
        ("LR5CA", "LRCA", 5, "LR 5CA"),
        (" lb 737* ", "LB", 737, "LB 737"),
    ],
)
def test_identity_matches_openstates(
    raw: str, bill_type: str, number: int, identifier: str
) -> None:
    doc = document(raw)
    assert (doc.bill_type, doc.number, doc.identifier) == (bill_type, number, identifier)
    os = parse_openstates_identifier("ne", identifier, "109")
    assert (os.bill_type, os.base_number, os.identifier) == (bill_type, number, identifier)


def test_bad_document_raises() -> None:
    for raw in ("LB0", "HB 5", "LR5B", ""):
        with pytest.raises(ValueError):
            document(raw)


def test_bill_identity_and_session() -> None:
    snap = parse_bill(bill("LB1237A"), votes_of("LB1237A"), 109)
    assert (snap.jurisdiction_id, snap.session_identifier, snap.source_key) == (
        NE,
        "109",
        "109/LB1237A",
    )
    assert (snap.bill_type, snap.base_number, snap.identifier) == ("LBA", 1237, "LB 1237A")
    assert snap.origin_chamber_id == CHAMBER and snap.unicameral
    assert snap.classification == ("bill",)
    lr = parse_bill(bill("LR508"), {}, 109)
    assert lr.classification == ("resolution",)
    ca = parse_bill(bill("LR5CA"), {}, 109)
    assert ca.classification == ("constitutional amendment",)
    # As the Open States reader stores them: one house, and no simple_resolution flag.
    assert all(s.unicameral and not s.simple_resolution for s in (snap, lr, ca))


# --- bill pages -------------------------------------------------------------------------------


def test_lb737_page() -> None:
    page = parse_bill_page(bill("LB737"))
    assert page.document.name == "LB737"
    assert page.introduced_on == date(2026, 1, 7)
    assert page.introducers and all(page.introducers)
    assert page.history[0].description == "Date of introduction"
    assert [(r.acted_on, r.description, r.vote_key) for r in page.history[-4:]] == [
        (date(2026, 4, 9), "Passed on Final Reading 47-1*-1", 14126),
        (date(2026, 4, 10), "President/Speaker signed", None),
        (date(2026, 4, 10), "Presented to Governor on April 10, 2026", None),
        (date(2026, 4, 17), "Approved by Governor on April 14, 2026", None),
    ]
    assert page.vote_keys == [13854, 14001, 14126]
    assert page.versions and all(v.url.endswith(".pdf") for v in page.versions)
    assert {v.url.split("/")[-2] for v in page.versions} <= {"Intro", "Engrossed", "Final", "Slip"}


def test_every_action_carries_the_one_house() -> None:
    for name in BILLS:
        snap = parse_bill(bill(name), votes_of(name), 109)
        assert snap.actions and {a.chamber_id for a in snap.actions} == {CHAMBER}
        assert snap.actions[0].classification == ("introduction",)


def classes(name: str) -> list[str]:
    snap = parse_bill(bill(name), votes_of(name), 109)
    return [c for a in snap.actions for c in a.classification]


def test_final_actions() -> None:
    assert classes("LB737")[-3:] == ["passage", "executive-receipt", "executive-signature"]
    assert classes("LB1237A")[-3:] == ["passage", "executive-receipt", "became-law"]
    assert "executive-veto" in classes("LB878")
    assert classes("LB878")[-1] == "veto-override-failure"
    assert classes("LB1050")[-1] == "failure"
    assert classes("LR508")[-1] == "passage"
    assert classes("LR5CA")[-1] == "failure"


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("Referred to Judiciary Committee", (("referral-committee",), "chamber", "Judiciary")),
        ("Placed on General File", (("committee-passage",), "committee", None)),
        ("Raybould FA1189 lost", (("amendment-failure",), "chamber", None)),
        ("Hughes AM2986 adopted", (("amendment-passage",), "chamber", None)),
        ("Murman MO582 failed", ((), "chamber", None)),
        ("Notice of hearing for January 31, 2025", ((), "chamber", None)),
        ("Vetoed by Governor on April 14, 2026", (("executive-veto",), "executive", None)),
    ],
)
def test_classify(description: str, expected: tuple[object, ...]) -> None:
    assert classify(description) == expected


def test_changed_bill_page_raises() -> None:
    with pytest.raises(ShapeChanged):
        parse_bill_page(bill("LB737").replace(b'class="table history', b'class="table other'))
    with pytest.raises(KeyError):
        parse_bill(bill("LB737"), {}, 109)  # a linked vote not fetched
    with pytest.raises(ShapeChanged):
        parse_bill(
            bill("LB737"), {k: recorded(vote_url(14260)) for k in (13854, 14001, 14126)}, 109
        )


# --- votes ----------------------------------------------------------------------------------


def all_vote_keys() -> list[int]:
    return [int(u.rsplit("=", 1)[1]) for u in MANIFEST if "view_votes" in u]


@pytest.mark.parametrize("key", all_vote_keys())
def test_vote_sums(key: int) -> None:
    vote = parse_vote_page(key, recorded(vote_url(key)))
    by_position: dict[str, int] = {}
    for cast in vote.casts:
        by_position[cast.position] = by_position.get(cast.position, 0) + 1
    assert {p: n for p, n in vote.totals.items() if n} == by_position
    assert sum(vote.totals.values()) == 49  # every senator is listed once


def test_final_reading_vote() -> None:
    snap = parse_bill(bill("LB737"), votes_of("LB737"), 109)
    final = snap.votes[-1]
    assert final.source_key == "ne-legislature/vote/14126"
    assert final.day_seq == 14126
    assert final.voted_on == date(2026, 4, 9)
    assert final.motion_kind == "passage" and final.result == "pass" and final.direction == 1
    assert final.reported_counts == {"aye": 47, "nay": 1, "present": 0, "absent": 0, "excused": 1}
    assert {c.position for c in final.casts} == {"aye", "nay", "excused"}


def test_override_and_cloture_votes() -> None:
    lb878 = parse_bill(bill("LB878"), votes_of("LB878"), 109)
    override = [v for v in lb878.votes if v.motion_kind == "override"]
    assert len(override) == 1 and override[0].result == "fail"
    assert override[0].threshold == "three_fifths_elected"
    assert (override[0].reported_counts["aye"], override[0].reported_counts["nay"]) == (21, 27)
    lb1050 = parse_bill(bill("LB1050"), votes_of("LB1050"), 109)
    cloture = [v for v in lb1050.votes if v.motion_kind == "cloture"]
    assert cloture and cloture[-1].result == "fail"
    assert cloture[-1].threshold == "two_thirds_elected"


def test_changed_vote_page_raises() -> None:
    body = recorded(vote_url(14126))
    with pytest.raises(ShapeChanged):
        parse_vote_page(14126, body.replace(b'id="by_vote_viewport"', b'id="other"'))
    with pytest.raises(ShapeChanged):
        parse_vote_page(14126, body.replace(b"<b>Excused Not Voting:</b>", b"<b>Other:</b>"))


# --- the calendar -----------------------------------------------------------------------------


def test_legislature_calendar() -> None:
    assert legislature_of(date(2025, 1, 8)) == legislature_of(date(2026, 12, 31)) == 109
    assert legislature_of(date(2027, 1, 1)) == 110
    assert first_year(110) == 2027
    assert convening_day(2025) == date(2025, 1, 8)
    assert convening_day(2026) == date(2026, 1, 7)
    assert convening_day(2027) == date(2027, 1, 6)
    assert legislature_name(109) == "109th Legislature (2025-2026)"
