"""K-132 Utah fast adapter: the parser on fixtures recorded once from le.utah.gov (rule 14).

tests/fixtures/ut_legislature/README.md lists the files. No test calls the site.
"""

from __future__ import annotations

import gzip
import json
from datetime import date
from pathlib import Path

import pytest
from kestrel_ingest.adapters.ut_legislature.parse import (
    SEATS,
    ShapeChanged,
    action_description,
    bill_code,
    general_session,
    hints,
    parse_bill,
    parse_glen_billlist,
    parse_listing,
    session_identifier,
    split_number,
    vote_counts,
)
from kestrel_ingest.pipeline.normalize import action_hash
from kestrel_ingest.pipeline.stage import bill_state

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ut_legislature"
BILLS = ["HB0001", "HB0003", "HB0005", "SB0037", "SB0296", "HJR001", "HR0001", "HCR001"]
AFTER = date(2026, 11, 26)


def body(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def bill(number: str, today: date = AFTER):  # type: ignore[no-untyped-def]
    return parse_bill(body(f"{number}.json"), today=today)


def test_manifest_lists_every_fixture_with_its_hash() -> None:
    import hashlib

    manifest = json.loads((FIXTURES / "manifest.json").read_text())
    assert manifest["session"] == "2026GS"
    assert set(manifest["files"]) == {"listing.html", *(f"{n}.json" for n in BILLS)}
    for name, f in manifest["files"].items():
        assert hashlib.sha256(body(name)).hexdigest() == f["sha256"]
        # Each bill JSON comes with an ETag for the conditional GET; billlist.jsp is a page
        # built per request, with none.
        assert bool(f["etag"]) == name.endswith(".json"), name


def test_bill_numbers_and_sessions() -> None:
    assert split_number("HB0001") == ("HB", 1)
    assert split_number("HJR001") == ("HJR", 1)
    assert bill_code("HJR", 1) == "HJR001" and bill_code("SB", 296) == "SB0296"
    with pytest.raises(ShapeChanged):
        split_number("XB0001")
    assert session_identifier("2026GS") == "2026"  # as Open States writes it
    assert session_identifier("2025S1") == "2025S1"
    assert general_session(date(2026, 11, 26)) == "2026GS"
    assert general_session(date(2026, 12, 1)) == "2027GS"  # prefiled bills are numbered in December


def test_listing_names_every_numbered_bill() -> None:
    listed = parse_listing(body("listing.html"))
    assert len(listed) == 1016
    counts: dict[str, int] = {}
    for n in listed:
        t, _ = split_number(n)
        counts[t] = counts.get(t, 0) + 1
    assert counts == {
        "HB": 603, "SB": 328, "HJR": 30, "SJR": 18, "HCR": 14, "SCR": 11, "HR": 8, "SR": 4
    }  # fmt: skip
    assert listed["HB0001"] == "Mon, 19 Jan 2026 11:07 -0700"
    assert set(BILLS) <= set(listed)


def test_hb1_snapshot() -> None:
    snap = bill("HB0001")
    assert (snap.source, snap.source_key, snap.session_identifier) == (
        "ut-legislature",
        "2026GS/HB0001",
        "2026",
    )
    assert (snap.bill_type, snap.base_number, snap.identifier) == ("HB", 1, "HB 1")
    assert snap.origin_chamber_id == "ut-lower"
    assert snap.title == "Public Education Base Budget Amendments"
    assert snap.introduced_on == date(2026, 1, 20)
    assert len(snap.actions) == 33
    assert [s.name_raw for s in snap.sponsors] == ["Whyte, Stephen L.", "Balderree, Heidi"]
    assert [s.kind for s in snap.sponsors] == ["primary", "floor"]  # K-364, decision 0434
    assert [v.version_label for v in snap.versions] == ["Introduced", "Enrolled"]
    assert "School Finance" in snap.subjects
    state = bill_state(snap, AFTER)
    assert (state.stage, state.executive_action, state.enacted_on) == (
        "enacted",
        "signed",
        date(2026, 1, 31),
    )
    # Voice votes (circled, uncircled) are not stored; the two roll calls are.
    assert [(v.chamber_id, v.motion, v.reported_counts) for v in snap.votes] == [
        ("ut-lower", "House/ passed 3rd reading", {"aye": 71, "nay": 0, "absent": 4}),
        (
            "ut-upper",
            "Senate/ passed 2nd & 3rd readings/ suspension",
            {"aye": 28, "nay": 0, "absent": 1},
        ),
    ]
    assert snap.votes[0].voted_at is not None and snap.votes[0].voted_at.isoformat() == (
        "2026-01-28T11:31:08.713000-07:00"
    )


def test_stages_of_every_fixture_bill() -> None:
    stages = {n: bill_state(bill(n), AFTER) for n in BILLS}
    assert {n: (s.stage, s.executive_action) for n, s in stages.items()} == {
        "HB0001": ("enacted", "signed"),
        "HB0003": ("enacted", "partial_veto"),  # Governor Line Item Veto
        "HB0005": ("enacted", "signed"),
        "SB0037": ("dead", None),  # the House struck the enacting clause
        "SB0296": ("enacted", "signed"),
        "HJR001": ("passed_both", None),  # a joint resolution does not go to the governor
        "HR0001": ("passed_origin", None),  # a simple resolution is final in its chamber
        "HCR001": ("enacted", "signed"),
    }


def test_floor_vote_sums_equal_the_chamber() -> None:
    """Vote sums (AGENTS.md section 6): the JSON gives counts and no names, so each floor roll
    call's ayes, nays and absent must add up to the chamber's seats."""
    floor = 0
    for n in BILLS:
        for v in bill(n).votes:
            if v.committee_source_key is None:
                floor += 1
                assert sum(v.reported_counts.values()) == SEATS[v.chamber_id], (n, v.motion)
            assert v.casts == ()  # positions are only on the disallowed svotes.jsp
    assert floor == 21


def test_committee_votes_and_hearings() -> None:
    snap = bill("SB0296")
    committee = [v for v in snap.votes if v.committee_source_key]
    assert [
        (v.committee_source_key, v.voted_on, v.reported_counts, v.result) for v in committee
    ] == [
        ("ut-legislature/SSTEDW", date(2026, 2, 23), {"aye": 4, "nay": 1, "absent": 1}, "pass"),
        ("ut-legislature/HSTEDU", date(2026, 3, 4), {"aye": 10, "nay": 0, "absent": 5}, "pass"),
    ]
    assert all(
        v.motion_kind == "committee" and v.threshold == "majority_committee" for v in committee
    )
    assert {c.source_key for c in snap.committees} == {
        "ut-legislature/SSTEDW",
        "ut-legislature/HSTEDU",
    }
    assert [(h.source_key, h.starts_at.isoformat(), h.location) for h in snap.hearings] == [
        ("ut-legislature/meeting/20563", "2026-02-23T08:30:00-07:00", "215 Senate Building"),
        ("ut-legislature/meeting/20573", "2026-03-04T13:30:00-07:00", "120 Senate Building"),
    ]
    concur = next(v for v in snap.votes if v.motion_kind == "concurrence")
    assert concur.reported_counts == {"aye": 27, "nay": 0, "absent": 2}


def test_actions_hash_as_open_states_writes_them() -> None:
    """Open States' Utah scraper reads this same JSON and adds the owner in brackets when the
    description names a committee or the rules, so both sources give one rule 8 hash."""
    raw = {
        "description": "Senate/ to standing committee",
        "owner": "Senate Transportation, Public Utilities, Energy, and Technology Committee",
        "actionClass": "S",
    }
    assert action_description(raw) == (
        "Senate/ to standing committee [Senate Transportation, Public Utilities, Energy, and"
        " Technology Committee]"
    )
    snap = bill("SB0037")
    referral = next(a for a in snap.actions if "referral-committee" in a.classification)
    assert action_hash(referral.acted_on, referral.chamber_id, referral.description) == action_hash(
        date(2026, 1, 20), "ut-upper", action_description(raw)
    )
    governor = next(a for a in bill("HB0001").actions if a.description == "Governor Signed")
    assert (governor.chamber_id, governor.actor) == (None, "executive")


def test_session_end_kills_only_unfinished_bills() -> None:
    during = bill("SB0037", today=date(2026, 3, 6))
    assert not during.session_ended
    assert bill("SB0037").session_ended


def test_hints_for_the_watch_set() -> None:
    h = hints(body("SB0037.json"))
    assert h.last_action_at == "2026-03-06 23:59:59.000"
    assert not h.on_calendar  # filed: "Senate file for bills not passed"
    assert h.meetings == ("2026-01-22",)


def test_vote_counts_and_shape_checks() -> None:
    assert vote_counts("71-0-4") == {"aye": 71, "nay": 0, "absent": 4}
    with pytest.raises(ShapeChanged):
        vote_counts("71 to 0")
    with pytest.raises(ShapeChanged):
        parse_bill(b'{"billNumber": "HB0001"}', today=AFTER)
    with pytest.raises(ShapeChanged):
        parse_bill(b"<html>maintenance</html>", today=AFTER)


def test_glen_billlist_accepts_plain_shapes_and_stops_on_others() -> None:
    """No glen payload has been recorded (no key yet, decision 0167): these bodies are written
    by hand to pin what the parser accepts, not a record of the source."""
    assert parse_glen_billlist(b'[{"number": "HB0001", "updatetime": "2026-01-31 23:18:35"}]') == {
        "HB0001": "2026-01-31 23:18:35"
    }
    assert parse_glen_billlist(b'{"bills": [{"billNumber": "HJR001", "lastUpdate": "x"}]}') == {
        "HJR001": "x"
    }
    for bad in (b'{"a": [], "b": []}', b'[{"number": "HB0001"}]', b"[1]", b"not json"):
        with pytest.raises(ShapeChanged):
            parse_glen_billlist(bad)
