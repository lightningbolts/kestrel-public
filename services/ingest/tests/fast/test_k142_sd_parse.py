"""K-142 South Dakota parser on fixtures recorded once from sdlegislature.gov (rule 14).

The fixtures (tests/fixtures/sd_legislature) were written by
`python -m kestrel_ingest.adapters.sd_legislature.record` on 2026-11-26: the Sessions list, the
2026 session's whole BillStatus payload (SessionId 71, 666 bills), and eight bills' details,
versions and roll calls. No test calls the site.
"""

from __future__ import annotations

import gzip
import json
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.sd_legislature import parse as p
from kestrel_ingest.adapters.sd_legislature.record import fixture_name
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.stage import final_stage

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "sd_legislature"
RECORDED = ["HB 1001", "HB 1077", "HC 8001", "HR 7001", "SB 3", "SB 6", "SCR 601", "SJR 501"]


def body(url: str) -> bytes:
    return gzip.decompress((FIXTURES / fixture_name(url)).read_bytes())


def status() -> list[dict[str, Any]]:
    return p.parse_bill_status(body(p.bill_status_url(71)))


def snapshot(key: str, bills: dict[str, dict[str, Any]] | None = None) -> Any:
    bills = bills or {p.bill_key(b): b for b in status()}
    bill = bills[key]
    bill_id = int(bill["BillId"])
    votes = {v: p.parse_vote(body(p.vote_url(v))) for v in p.vote_ids(bill)}
    return p.build_snapshot(
        bill,
        p.parse_detail(body(p.bill_url(bill_id))),
        p.parse_versions(body(p.versions_url(bill_id))),
        votes,
        session_identifier="2026",
    )


def test_the_current_session_is_2026() -> None:
    sessions = p.parse_sessions(body(p.sessions_url()))
    current = p.current_session(sessions)
    assert (current.session_id, current.identifier, current.special) == (71, "2026", False)
    assert current.start_on == date(2026, 1, 13)
    special = next(s for s in sessions if s.identifier == "2025s")
    assert special.special and special.session_id == 173


def test_every_bill_and_action_of_the_session_parses() -> None:
    bills = status()
    assert len(bills) == 666
    assert sum(len(b["ActionLogs"]) for b in bills) == 5599
    types = Counter(b["BillType"] for b in bills)
    assert types["HB"] == 326 and types["SB"] == 245
    for bill in bills:
        stub_votes = {
            v: {"VoteId": v, "RollCalls": [], "Yeas": 0, "Nays": 0, "Excused": 0, "Absent": 0}
            for v in p.vote_ids(bill)
        }
        snap = p.build_snapshot(
            bill,
            {"BillId": bill["BillId"], "BillSponsor": []},
            [],
            stub_votes,
            session_identifier="2026",
        )
        assert snap.identifier == p.bill_key(bill)
        assert len(snap.actions) == len(bill["ActionLogs"])


def test_hb_1001_as_the_legislature_published_it() -> None:
    snap = snapshot("HB 1001")
    assert snap.source == "sd-legislature" and snap.source_key == "2026/HB 1001"
    assert snap.jurisdiction_id == "ocd-jurisdiction/country:us/state:sd/government"
    assert (snap.session_identifier, snap.bill_type, snap.base_number) == ("2026", "HB", 1001)
    assert snap.origin_chamber_id == "sd-lower"
    assert snap.title.startswith("provide for prescribed burning of state-owned land")
    first = snap.actions[0]
    assert (first.acted_on, first.chamber_id, first.description) == (
        date(2026, 1, 13),
        "sd-lower",
        "First read in House and referred to",
    )
    assert first.classification == ("introduction", "reading-1", "referral-committee")
    signed = next(a for a in snap.actions if a.description == "Signed by the Governor")
    assert signed.chamber_id is None and signed.actor == "executive"
    assert signed.classification == ("executive-signature",)
    committee = snap.actions[3]
    assert committee.actor == "committee" and committee.committee_ref == (
        "Agriculture and Natural Resources"
    )
    assert committee.classification == ("committee-passage-favorable",)
    # A committee's bill: the committee and the agency that asked for it.
    assert [(s.name_raw, s.kind) for s in snap.sponsors] == [
        ("Agriculture and Natural Resources", "primary"),
        ("the Department of Public Safety", "requester"),
    ]
    assert [v.version_label for v in snap.versions] == [
        "Introduced",
        "House Agriculture and Natural Resources Engrossed",
        "Enrolled",
    ]
    assert snap.versions[0].url == "https://mylrc.sdlegislature.gov/api/Documents/291304.pdf"
    assert snap.versions[0].version_date == date(2025, 12, 19)
    assert "Property" in snap.subjects
    assert final_stage(snap.origin_chamber_id, snap.actions) == "enacted"
    hearing = next(h for h in snap.hearings if h.source_key == "sd-legislature/agenda/300659")
    assert hearing.chamber_id == "sd-lower"
    assert hearing.committee_name == "House Agriculture and Natural Resources"
    assert hearing.starts_at.isoformat() == "2026-02-05T07:45:00-06:00"


def test_votes_say_aye_and_nay_and_the_names_add_up() -> None:
    """Rule 9 and the vote-sum test: every recorded roll call's casts by position equal the
    counts the roll call reports."""
    bills = {p.bill_key(b): b for b in status()}
    checked = 0
    for key in RECORDED:
        for vote in snapshot(key, bills).votes:
            assert counts_match(vote) is True, (key, vote.source_key)
            assert {c.position for c in vote.casts} <= {"aye", "nay", "excused", "absent"}
            checked += 1
    assert checked == 25
    floor = snapshot("HB 1001", bills).votes[1]
    assert floor.source_key == "sd-legislature/vote/83468"
    assert floor.day_seq == 83468
    assert (floor.chamber_id, floor.motion, floor.motion_kind) == (
        "sd-lower",
        "Do Pass Amended",
        "passage",
    )
    # BillStatus says 0 excused; the roll call itself names 5 (the parser keeps its counts).
    assert floor.reported_counts == {"yea": 65, "nay": 0, "excused": 5, "absent": 0}
    assert floor.result == "pass"
    committee = snapshot("HB 1001", bills).votes[0]
    assert committee.motion_kind == "committee"
    assert committee.motion == "House Agriculture and Natural Resources: Do Pass Amended"


def test_the_stage_of_each_recorded_bill() -> None:
    bills = {p.bill_key(b): b for b in status()}
    stages = {}
    for key in RECORDED:
        snap = snapshot(key, bills)
        stages[key] = final_stage(
            snap.origin_chamber_id, snap.actions, simple_resolution=snap.simple_resolution
        )
    assert stages == {
        "HB 1001": "enacted",
        "HB 1077": "vetoed",  # the override failed in the House
        "HC 8001": "introduced",
        "HR 7001": "passed_origin",  # a House resolution, final in the House
        "SB 3": "enacted",
        "SB 6": "dead",
        "SCR 601": "dead",
        "SJR 501": "dead",  # deferred to the 41st legislative day
    }


def test_a_late_meeting_keeps_its_own_day() -> None:
    """Rule 7: the legislative day in Pierre, not the UTC day."""
    assert p.local_date("2026-02-11T23:30:00-06:00") == date(2026, 2, 11)
    assert p.local_date("2026-02-12T05:30:00+00:00") == date(2026, 2, 11)


@pytest.mark.parametrize(
    "payload",
    [
        b"<html>maintenance</html>",
        json.dumps({"bills": []}).encode(),
        json.dumps([{"BillId": 1, "BillType": "HB", "Title": "x", "ActionLogs": []}]).encode(),
    ],
)
def test_an_unknown_shape_stops_instead_of_writing(payload: bytes) -> None:
    with pytest.raises(p.ShapeError):
        p.parse_bill_status(payload)


def test_an_unknown_vote_position_stops() -> None:
    bills = {p.bill_key(b): b for b in status()}
    bill = bills["HB 1001"]
    votes = {v: p.parse_vote(body(p.vote_url(v))) for v in p.vote_ids(bill)}
    first = next(iter(votes.values()))
    first["RollCalls"][0]["Vote1"] = "Maybe"
    with pytest.raises(p.ShapeError, match="unknown position"):
        p.build_snapshot(
            bill,
            p.parse_detail(body(p.bill_url(26699))),
            [],
            votes,
            session_identifier="2026",
        )
