"""K-353: Wisconsin committee roll calls get their members' names (decision 0424).

In production most Wisconsin roll calls had counts and no casts. They are the committee votes
the bill history prints ("Report passage recommended by Committee on Education, Ayes 8, Noes
5"): Open States turns each such line into a chamber roll call with only its counts. The
Legislature names every member's aye and nay in the committee's Record of Committee
Proceedings (ROCP), which the proposal page links. These tests parse the recorded ROCPs
(tests/fixtures/wi_legis/rocp-*.html.gz, recorded once on 2026-12-01) and never call the site
(rule 14).
"""

from __future__ import annotations

import gzip
import re
from collections import Counter
from datetime import date
from pathlib import Path

import pytest
from kestrel_ingest.adapters.wi_legis import parse

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "wi_legis"


def raw(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def page(code: str) -> parse.Page:
    bill = parse.bill_ref(code)
    assert bill is not None
    return parse.proposal_page(raw(f"{code}.html"), bill)


def snapshot(code: str) -> object:
    p = page(code)
    rolls = {v: raw(f"roll-{v}.html") for row in p.history for v in row.votes}
    records = {r.doc_id: raw(f"rocp-{r.doc_id}.html") for r in p.records}
    return parse.snapshot(2025, p, rolls, records)


def tally(vote: object) -> Counter[str]:
    return Counter(c.position for c in vote.casts)  # type: ignore[attr-defined]


def test_the_proposal_page_lists_its_committee_records() -> None:
    records = page("ab3").records
    assert [(r.doc_id, r.house, r.reported_on) for r in records] == [
        ("1900584", "assembly", date(2025, 2, 17)),
        ("1991863", "senate", None),
    ]
    assert parse.record_url(records[0]) == (
        "https://docs.legis.wisconsin.gov/2025/related/records/assembly/education/1900584"
    )


def test_a_committee_record_names_each_members_aye_and_nay() -> None:
    record = parse.committee_record("1900584", raw("rocp-1900584.html"))
    assert record.committee == "Committee on Education"
    assert len(record.motions) == 1
    motion = record.motions[0]
    assert (motion.ayes, motion.noes) == (8, 5)
    assert motion.aye_names == (
        "Kitchens",
        "Mursau",
        "Duchow",
        "Snyder",
        "Dittrich",
        "Penterman",
        "Melotik",
        "Brill",
    )
    assert motion.no_names == ("Goeben", "Hong", "Cruz", "Phelps", "Sheehan")
    assert motion.result == "PASSAGE RECOMMENDED"


def test_a_record_with_no_executive_session_has_no_motions() -> None:
    record = parse.committee_record("1985357", raw("rocp-1985357.html"))
    assert record.committee == "Committee on Senate Organization"
    assert record.motions == ()


def test_the_committee_vote_that_stored_no_casts_now_has_them() -> None:
    """AB 3's Assembly Education vote of 8 to 5, stored before with counts only."""
    snap = snapshot("ab3")
    committee = [v for v in snap.votes if v.motion_kind == "committee"]  # type: ignore[attr-defined]
    assert len(committee) == 1
    vote = committee[0]
    assert vote.source_key == "rocp1900584.1"
    assert vote.chamber_id == "wi-lower"
    # Dated as the bill history and the journal print the report, so it is the same roll call
    # as the counts-only copy another source stored (decision 0424).
    assert vote.voted_on == date(2025, 2, 17)
    assert vote.motion == "Report passage recommended by Committee on Education"
    assert vote.record_kind == "roll_call" and vote.threshold == "majority_committee"
    assert vote.result == "pass"
    assert vote.reported_counts == {"aye": 8, "nay": 5}
    assert tally(vote) == Counter({"aye": 8, "nay": 5})
    assert not vote.count_failed


def test_the_floor_roll_call_still_parses() -> None:
    snap = snapshot("ab3")
    floor = [v for v in snap.votes if v.motion_kind != "committee"]  # type: ignore[attr-defined]
    assert [v.source_key for v in floor] == ["av0007"]
    assert floor[0].reported_counts == {"aye": 51, "nay": 46, "not voting": 2}
    assert tally(floor[0]) == Counter({"aye": 51, "nay": 46, "not_voting": 2})


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        # Ways and Means and the Joint Committee on Finance, two motions each.
        (
            "ab670",
            [
                ("rocp1963188.1", "wi-lower", date(2026, 1, 21), 9, 1),
                ("rocp1963188.2", "wi-lower", date(2026, 1, 21), 9, 1),
                ("rocp1970268.1", "wi-lower", date(2026, 2, 4), 15, 0),
                ("rocp1970268.2", "wi-lower", date(2026, 2, 4), 15, 0),
            ],
        ),
        # A Senate committee: an amendment and the bill, the same tally on the same day.
        (
            "sb628",
            [
                ("rocp1960946.1", "wi-upper", date(2026, 2, 19), 4, 1),
                ("rocp1960946.2", "wi-upper", date(2026, 2, 19), 4, 1),
            ],
        ),
        # An Assembly bill in an Assembly and a Senate committee.
        (
            "ab759",
            [
                ("rocp1964407.1", "wi-lower", date(2026, 1, 15), 7, 0),
                ("rocp1978005.1", "wi-upper", date(2026, 3, 11), 5, 0),
            ],
        ),
    ],
)
def test_every_reported_committee_vote_adds_up(
    code: str, expected: list[tuple[str, str, date, int, int]]
) -> None:
    snap = snapshot(code)
    committee = [v for v in snap.votes if v.motion_kind == "committee"]  # type: ignore[attr-defined]
    got = [
        (v.source_key, v.chamber_id, v.voted_on, v.reported_counts["aye"], v.reported_counts["nay"])
        for v in committee
    ]
    assert got == expected
    for v in committee:
        assert tally(v) == Counter(
            {
                k: n
                for k, n in (("aye", v.reported_counts["aye"]), ("nay", v.reported_counts["nay"]))
                if n
            }
        )


def test_a_joint_committee_names_members_of_both_houses() -> None:
    record = parse.committee_record("1970268", raw("rocp-1970268.html"))
    assert record.committee == "Joint Committee on Finance"
    names = record.motions[0].aye_names
    assert names is not None and len(names) == 15
    assert names[:3] == ("Marklein", "Born", "Testin")
    assert "L. Johnson" in names


def test_a_tally_no_record_names_stays_out() -> None:
    """Senate Organization's hearing waiver (Ayes 3, Noes 2) links no record: no vote here."""
    snap = snapshot("ab604")
    committee = [v for v in snap.votes if v.motion_kind == "committee"]  # type: ignore[attr-defined]
    assert [(v.source_key, v.voted_on) for v in committee] == [("rocp1952172.1", date(2026, 2, 4))]


def test_names_that_do_not_add_up_are_left_out() -> None:
    """A record whose names miss its count keeps the counts and fails the vote-sum check."""
    p = page("ab3")
    body = raw("rocp-1900584.html").replace(b"Brill.", b"Brill, Novak.", 1)
    rolls = {"av0007": raw("roll-av0007.html")}
    snap = parse.snapshot(2025, p, rolls, {"1900584": body, "1991863": raw("rocp-1991863.html")})
    vote = next(v for v in snap.votes if v.motion_kind == "committee")
    assert vote.reported_counts == {"aye": 8, "nay": 5}
    assert vote.casts == () and vote.count_failed


def test_a_record_not_read_leaves_the_bill_whole() -> None:
    """A record that could not be fetched adds no vote; the floor roll call is kept."""
    p = page("ab3")
    snap = parse.snapshot(2025, p, {"av0007": raw("roll-av0007.html")}, {})
    assert [v.source_key for v in snap.votes] == ["av0007"]


def test_a_motion_whose_counts_disagree_keeps_the_printed_tally_without_names() -> None:
    body, n = re.subn(rb"Ayes:([^(<]*)\(8\)", rb"Ayes:\1(9)", raw("rocp-1900584.html"), count=1)
    assert n == 1
    motion = parse.committee_record("1900584", body).motions[0]
    assert (motion.ayes, motion.noes) == (8, 5)
    assert motion.aye_names is None and motion.no_names is None
