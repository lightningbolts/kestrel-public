"""K-139 Maine Bill Tracker parser, on fixtures recorded once from the backend (rule 14).

`snapshots.json` is what the recorded bills parse to. To refresh it after a deliberate parser
change, run this file with KESTREL_WRITE_SNAPSHOTS=1 and review the diff.
"""

from __future__ import annotations

import gzip
import json
import os
from pathlib import Path

import pytest
from kestrel_ingest.adapters.me_legislature import endpoints, parse
from kestrel_ingest.adapters.me_legislature.parse import ShapeChanged
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.snapshot import BillSnapshot

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "me_legislature"
SNAPSHOTS = FIXTURES / "snapshots.json"


def body(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.json.gz").read_bytes())


def parsed(name: str) -> list[BillSnapshot]:
    return list(
        parse.snapshots(
            body(name), parse.sessions(body("sessions")), parse.members(body("members"))
        )
    )


def test_the_recorded_bills_parse_to_the_stored_snapshots() -> None:
    got = {
        name: [s.model_dump(mode="json") for s in parsed(name)]
        for name in ("backfill-page", "items-live")
    }
    if os.environ.get("KESTREL_WRITE_SNAPSHOTS"):
        SNAPSHOTS.write_text(json.dumps(got, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    assert got == json.loads(SNAPSHOTS.read_text())


def test_bill_identity_is_the_legislature_the_chamber_and_the_ld() -> None:
    ld127, ld323 = parsed("items-live")
    assert (
        ld127.session_identifier,
        ld127.origin_chamber_id,
        ld127.bill_type,
        ld127.base_number,
    ) == (
        "132",
        "me-upper",  # SP 55: a Senate paper
        "LD",
        127,
    )
    assert ld127.identifier == "LD 127" and ld127.source_key == "132/LD 127"
    assert ld323.origin_chamber_id == "me-lower"  # an HP paper: a House paper


def test_the_governors_action_is_an_executive_action() -> None:
    ld323 = parsed("items-live")[1]
    last = ld323.actions[-1]
    assert (last.acted_on.isoformat(), last.chamber_id, last.actor) == (
        "2026-04-26",
        None,
        "executive",
    )
    assert last.description == "Became law without the Governor's signature"
    assert last.classification == ("became-law",)
    assert ld323.session_law_cite == "P.L. 2025, c. 773"
    # The backfill saw the bill before the Governor acted.
    before = parsed("backfill-page")[1]
    assert before.actions[-1].actor == "chamber" and before.session_law_cite is None


def test_stamps_are_dated_as_printed_and_ordered_by_date() -> None:
    ld127 = parsed("items-live")[0]
    dates = [a.acted_on for a in ld127.actions]
    assert dates == sorted(dates)
    # 2026-04-14 at 10:17 PM Maine time is still April 14 (rule 7).
    assert any(
        a.acted_on.isoformat() == "2026-04-14" and "RECONSIDERED" in a.description
        for a in ld127.actions
    )


def test_every_recorded_roll_call_adds_up_and_says_aye_and_nay() -> None:
    votes = [v for s in parsed("items-live") for v in s.votes]
    assert len(votes) == 6
    assert [v.day_seq for v in votes] == [900, 819, 820, 824, 825, 963]
    assert all(counts_match(v) is True for v in votes)
    assert {c.position for v in votes for c in v.casts} <= {"aye", "nay", "excused", "absent"}
    first = votes[0]
    assert first.casts[0].name_raw and first.casts[0].source_member_id


def test_stamp_markup_and_parts() -> None:
    raw = (
        "Report [B]READ[/B] and [B]ACCEPTED[/B].^^[B]READ ONCE[/B].^^"
        "The Bill was [B]PASSED TO BE ENGROSSED[/B]."
    )
    assert parse.stamp_text(raw) == (
        "Report READ and ACCEPTED. READ ONCE. The Bill was PASSED TO BE ENGROSSED."
    )
    assert parse.stamp_parts(raw) == [
        "Report READ and ACCEPTED.",
        "READ ONCE.",
        "The Bill was PASSED TO BE ENGROSSED.",
    ]
    assert parse.classify(raw) == ("committee-passage", "reading-1", "reading-3", "passage")


@pytest.mark.parametrize(
    ("raw", "classes"),
    [
        (
            "Received by the Secretary of the Senate on January 6, 2025 and[B] REFERRED [/B]to the"
            " Committee on [B][B]JUDICIARY[/B] [/B]pursuant to Joint Rule 308.2",
            ("introduction", "referral-committee"),
        ),
        (
            "Committee on [B]JUDICIARY[/B] suggested and ordered printed [B]REFERENCE[/B] to the"
            " Committee on [B]JUDICIARY[/B]^Ordered sent down forthwith for concurrence",
            ("introduction", "referral-committee"),
        ),
        ("[B]PASSED TO BE ENACTED[/B], in concurrence.", ("passage", "concurrence")),
        ("[B]FINALLY PASSED[/B]. Sent for concurrence.", ("passage",)),
        (
            "On motion of Representative X, the House [B]RECONSIDERED[/B] whereby the Bill was"
            " [B]PASSED TO BE ENGROSSED[/B].",
            ("reconsideration",),
        ),
        ("Motion to ACCEPT the Minority Ought to Pass Report FAILED", ()),
        (
            "Pursuant to Joint Rule 310.3 Placed in Legislative Files ([B]DEAD[/B])",
            ("failure",),
        ),
        ("[B]CARRIED OVER[/B], in the same posture, to the next special or regular session", ()),
    ],
)
def test_classify(raw: str, classes: tuple[str, ...]) -> None:
    assert parse.classify(raw) == classes


def test_committee_ref_is_the_capital_words_after_committee_on() -> None:
    assert (
        parse.committee_ref("REFERRED to the Committee on JUDICIARY pursuant to Joint Rule 308.2")
        == "Judiciary"
    )
    assert (
        parse.committee_ref(
            "The Bill was REFERRED to the Committee on HEALTH AND HUMAN SERVICES. In concurrence."
        )
        == "Health And Human Services"
    )
    assert parse.committee_ref("Unfinished Business") is None


def test_restricted_members_are_not_voting() -> None:
    # The House's "Restricted" code (a member barred from voting) is in no reported count.
    assert parse.POSITIONS["Z"] == "not_voting"


def test_a_missing_field_is_a_shape_change() -> None:
    rows = json.loads(body("stamps-live"))
    del rows[0]["StampID"]
    with pytest.raises(ShapeChanged, match="Stamp: field StampID is missing"):
        parse.stamp_feed(json.dumps(rows).encode())


def test_a_wrong_type_is_a_shape_change() -> None:
    rows = json.loads(body("rollcalls-live"))
    rows[0]["RollcallID"] = str(rows[0]["RollcallID"])
    with pytest.raises(ShapeChanged, match="RollcallID is str, expected int"):
        parse.rollcall_feed(json.dumps(rows).encode())


def test_an_object_instead_of_a_list_is_a_shape_change() -> None:
    with pytest.raises(ShapeChanged, match="expected a JSON array"):
        parse.stamp_feed(b'{"Results": []}')


def test_sessions_name_their_legislature() -> None:
    legislatures = parse.sessions(body("sessions"))
    assert legislatures[16] == parse.Legislature(132, 2025)
    assert legislatures[15] == parse.Legislature(131, 2023)
    assert 4 not in legislatures  # '2001-2002' names no legislature
    assert parse.default_session(body("sessions")) == 16


def test_feeds_read_ids_and_items() -> None:
    stamps = parse.stamp_feed(body("stamps-live"))
    assert [s.row_id for s in stamps] == sorted(s.row_id for s in stamps)
    assert min(s.row_id for s in stamps) > 339803
    assert {s.item_id for s in stamps} == {280095566, 280105255}
    assert [r.row_id for r in parse.rollcall_feed(body("rollcalls-live"))] == [
        15979,
        15981,
        15982,
        15989,
    ]
    assert parse.governor_digests(body("governor-backfill")) == {}
    assert (
        parse.governor_digests(body("governor-live"))["280096134"]
        == "LNS|2026-04-26T00:00:00.000|773"
    )


def test_urls() -> None:
    assert endpoints.stamps_after(10) == (
        "https://legislature.maine.gov/backendLM/breeze/data/Stamp"
        "?$filter=StampID%20gt%2010&$orderby=StampID&$top=500"
    )
    with pytest.raises(ValueError):
        endpoints.items_by_id(range(26))
    assert "LegislativeItemID%20eq%201%20or%20LegislativeItemID%20eq%202" in endpoints.items_by_id(
        [2, 1]
    )
