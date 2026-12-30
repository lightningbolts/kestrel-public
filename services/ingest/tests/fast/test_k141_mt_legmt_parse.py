"""K-141 parser fixtures (decision 0241): the Montana Legislature's API, from payloads recorded
once from `api.legmt.gov` (tests/fixtures/mt_legmt, rule 14). No database, no network.

The recorded bills cover each way a Montana bill ends: HB 135 (signed), HB 368 (vetoed, then
the veto overridden), SB 239 (vetoed), SB 446 (a free conference committee), SB 158 (failed on
third reading), HJ 32 (a joint resolution through both chambers), HR 8 (a House resolution that
died in committee) and HB 570 (withdrawn).
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.mt_legmt import parse as P
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.stage import bill_state
from kestrel_ingest.snapshot import BillSnapshot

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "mt_legmt"
BILL_IDS = (1, 22, 61, 2043, 2311, 3140, 3180, 5215)
NOW = datetime(2026, 11, 27, tzinfo=UTC)


def recorded(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.json.gz").read_bytes())


def session_2025() -> P.Session:
    return next(s for s in P.parse_sessions(recorded("sessions")) if s.id == 2)


def reference() -> P.Reference:
    return P.Reference(
        P.parse_legislators(recorded("legislators")), P.parse_committees(recorded("committees"))
    )


def bill_bytes() -> dict[int, bytes]:
    return dict(P.parse_page(recorded("bills")).items)


def raw_bill(bill_id: int, legislation: bytes | None = None) -> RawObject:
    parts = [
        RawPart(
            "legislation", "u", NOW, 200, "application/json", legislation or bill_bytes()[bill_id]
        )
    ]
    for name in ("votes", "hearings", "versions"):
        parts.append(
            RawPart(name, "u", NOW, 200, "application/json", recorded(f"{name}-{bill_id}"))
        )
    return RawObject(RawRef(P.SOURCE, str(bill_id)), tuple(parts))


def snap(bill_id: int, *, ended: bool = True) -> BillSnapshot:
    s = P.snapshot(raw_bill(bill_id), session_2025(), reference(), session_ended=ended)
    assert s is not None
    return s


# --- reference lists and request bodies ---------------------------------------------------------


def test_sessions_name_the_open_states_identifier() -> None:
    sessions = {s.id: s for s in P.parse_sessions(recorded("sessions"))}
    s = sessions[2]
    assert (s.identifier, s.name, s.legislature, s.ordinals) == (
        "2025",
        "2025 Regular Session",
        "69",
        "20251",
    )
    assert (s.start, s.sine_die, s.active) == (date(2025, 1, 6), date(2025, 4, 30), False)
    s = sessions[3]
    assert (s.identifier, s.legislature, s.start, s.sine_die, s.active) == (
        "2027",
        "70",
        date(2027, 1, 4),
        None,
        True,
    )


def test_a_special_session_stops_instead_of_guessing() -> None:
    special = P.Session(9, "20252", "69", "SPECIAL", None, None, True)
    with pytest.raises(P.ShapeError):
        special.identifier  # noqa: B018


def test_bill_types_and_categories() -> None:
    assert P.parse_bill_types(recorded("bill-types")) == {
        1: "HB",
        2: "HR",
        3: "HJ",
        4: "SB",
        5: "SR",
        6: "SJ",
    }
    assert P.parse_categories(recorded("categories")) == list(range(1, 25))
    with pytest.raises(P.ShapeError):
        P.parse_bill_types(json.dumps([{"id": 7, "code": "HX"}]).encode())


def test_committee_names_lose_the_chamber_mark() -> None:
    names = {c.name for c in reference().committees.values()}
    assert {"Business and Labor", "Judiciary"} <= names
    assert not any(n.startswith("(") for n in names)


def test_request_bodies() -> None:
    assert json.loads(P.sweep_body(2, [4, 1, 2])) == {"sessionIds": [2], "billTypeIds": [1, 2, 4]}
    since = datetime(2025, 3, 20, 9, 30, tzinfo=P.ZONE)  # 15:30 UTC
    assert json.loads(P.change_body(2, [1, 4], [3, 1, 2], since)) == {
        "sessionIds": [2],
        "billTypeIds": [1, 4],
        "latestBillStatusProgressCategoryEffectivePeriod": {
            "startDate": "2025-03-20T15:30:00.000Z",
            "progressCategoryIds": [1, 2, 3],
        },
    }
    assert P.search_url(100, 2).endswith("/bills/v1/bills/search?sort=id,asc&limit=100&offset=2")
    assert P.versions_url("69", "20251", "HB", 135).endswith(
        "getBillVersions?legislatureOrdinal=69&sessionOrdinal=20251&billType=HB&billNumber=135"
    )


# --- the search page ----------------------------------------------------------------------------


def test_a_page_is_cut_byte_for_byte() -> None:
    body = recorded("bills")
    page = P.parse_page(body)
    assert (page.last, page.total) == (True, 8)
    assert tuple(i for i, _ in page.items) == BILL_IDS
    for bill_id, cut in page.items:
        assert cut in body  # the very bytes the API sent
        assert json.loads(cut)["id"] == bill_id


def test_a_page_in_another_shape_stops() -> None:
    doc = json.loads(recorded("bills"))
    with pytest.raises(P.ShapeError):  # content no longer the first key
        P.parse_page(json.dumps({"last": True, "totalElements": 8, **doc}).encode())
    with pytest.raises(P.ShapeError):
        P.parse_page(json.dumps({"content": [], "last": True}).encode())
    with pytest.raises(P.ShapeError):
        P.parse_page(b"<html>Request Rejected</html>")


def test_a_draft_is_not_a_bill() -> None:
    doc = json.loads(bill_bytes()[1])
    doc["billType"] = None
    doc["billNumber"] = None
    assert P.bill_head(P.bill_doc(json.dumps(doc).encode())) is None


def test_the_head_names_what_to_fetch() -> None:
    head = P.bill_head(P.bill_doc(bill_bytes()[1]))
    assert head is not None
    assert (head.identifier, len(head.vote_ids), len(head.hearing_marks)) == ("HB 135", 4, 4)
    assert head.version_marks[0] == json.loads(bill_bytes()[1])["versionNumber"]
    assert len(head.version_marks) == 3  # transmitted, chapter number: around the enrolled text


# --- one bill -----------------------------------------------------------------------------------


def test_each_recorded_bill_ends_where_the_legislature_says() -> None:
    got = {}
    for bill_id in BILL_IDS:
        s = snap(bill_id)
        state = bill_state(s)
        got[s.identifier] = (state.stage, state.executive_action, s.session_law_cite)
    assert got == {
        "HB 135": ("enacted", "signed", "Chapter 193"),
        "SB 239": ("vetoed", "vetoed", None),
        "SB 158": ("dead", None, None),
        "HR 8": ("dead", None, None),
        "HJ 32": ("passed_both", None, None),
        "SB 446": ("enacted", "signed", "Chapter 611"),
        "HB 368": ("enacted", "veto_overridden", "Chapter 771"),
        "HB 570": ("dead", None, None),
    }


def test_hb_135() -> None:
    s = snap(1)
    assert (s.source, s.source_key, s.session_identifier, s.jurisdiction_id) == (
        "mt-legmt",
        "2025/HB 135",
        "2025",
        P.MT,
    )
    assert (s.origin_chamber_id, s.classification, s.introduced_on) == (
        "mt-lower",
        ("bill",),
        date(2025, 1, 8),
    )
    assert [(p.kind, p.chamber_id) for p in s.sponsors] == [("primary", "mt-lower")]
    brief = [
        (a.acted_on, a.chamber_id, a.actor, a.description, a.classification) for a in s.actions
    ]
    assert brief[:3] == [
        (date(2025, 1, 8), "mt-lower", "chamber", "Introduced", ("introduction",)),
        (date(2025, 1, 8), "mt-lower", "chamber", "Referred to Committee", ("referral-committee",)),
        (date(2025, 1, 8), "mt-lower", "chamber", "1st Reading", ("reading-1",)),
    ]
    assert (
        date(2025, 1, 27),
        "mt-lower",
        "chamber",
        "3rd Reading--Bill Passed",
        ("reading-3", "passage"),
    ) in brief
    assert brief[-2:] == [
        (date(2025, 4, 17), None, "executive", "Signed by Governor", ("executive-signature",)),
        (date(2025, 4, 18), None, "other", "Chapter Number Assigned", ("became-law",)),
    ]
    committees = {a.committee_ref for a in s.actions if a.actor == "committee"}
    assert committees == {"Business and Labor", "Judiciary"}
    assert not any(a.description.startswith("(") for a in s.actions)  # no drafting steps


def test_hb_135_votes() -> None:
    votes = [
        (v.chamber_id, v.motion, v.motion_kind, v.result, v.reported_counts) for v in snap(1).votes
    ]
    assert votes == [
        ("mt-lower", "2nd Reading: Do Pass", "other", "pass", {"aye": 100}),
        (
            "mt-lower",
            "3rd Reading: Do Pass",
            "passage",
            "pass",
            {"aye": 97, "nay": 1, "excused": 2},
        ),
        ("mt-upper", "2nd Reading: Do Concur", "other", "pass", {"nay": 7, "aye": 43}),
        ("mt-upper", "3rd Reading: Do Concur", "passage", "pass", {"nay": 6, "aye": 44}),
    ]
    v = snap(1).votes[1]
    assert v.voted_at == datetime(2025, 1, 27, 14, 47, 37, tzinfo=P.ZONE)
    assert v.source_key.startswith("mt-legmt/vote/")


def test_every_roll_call_adds_up() -> None:
    """Vote sums (AGENTS.md section 6): casts by position equal the counts, and every member of
    the chamber is on the roll (100 House, 50 Senate)."""
    seats = {"mt-lower": 100, "mt-upper": 50}
    n = 0
    for bill_id in BILL_IDS:
        for v in snap(bill_id).votes:
            n += 1
            assert counts_match(v) is True, v.source_key
            assert sum(v.reported_counts.values()) == seats[v.chamber_id], v.source_key
    assert n == 29


def test_a_veto_override_by_mail_poll() -> None:
    """After sine die an override is a poll by mail, with no roll call: the status alone
    carries it."""
    s = snap(3180)
    brief = [(a.acted_on, a.chamber_id, a.description, a.classification) for a in s.actions]
    assert brief[-4:] == [
        (date(2025, 5, 16), None, "Vetoed by Governor", ("executive-veto",)),
        (date(2025, 5, 23), "mt-lower", "Veto Override Vote in Progress", ()),
        (
            date(2025, 6, 16),
            "mt-lower",
            "Veto Override--Veto Overridden",
            ("veto-override-passage",),
        ),
        (date(2025, 6, 17), None, "Chapter Number Assigned", ("became-law",)),
    ]
    assert not any(v.motion_kind == "override" for v in s.votes)
    assert P._motion_kind("Veto Override", None) == "override"


def test_hearings_and_versions() -> None:
    s = snap(1)
    assert [(h.starts_at, h.committee_name, h.status) for h in s.hearings] == [
        (datetime(2025, 1, 16, 8, 0, tzinfo=P.ZONE), "Business and Labor", "scheduled"),
        (datetime(2025, 3, 20, 8, 0, tzinfo=P.ZONE), "Judiciary", "scheduled"),
    ]
    assert [(v.source_version_key, v.version_label) for v in s.versions] == [
        ("HB0135_1", "Introduced"),
        ("HB0135_2", "Second Reading"),
        ("HB0135_3", "Third Reading"),
        ("HB0135_X", "Enrolled"),
    ]
    assert all(v.url.startswith("https://") for v in s.versions)
    assert [v.version_label for v in snap(3140).versions] == [
        "Introduced",
        "Second Reading",
        "Third Reading",
        "Version 4",
        "Enrolled",
    ]


def test_a_bill_without_detail_parts_has_none() -> None:
    raw = RawObject(
        RawRef(P.SOURCE, "5215"),
        (RawPart("legislation", "u", NOW, 200, "application/json", bill_bytes()[5215]),),
    )
    s = P.snapshot(raw, session_2025(), reference(), session_ended=False)
    assert s is not None and (s.votes, s.hearings, s.versions) == ((), (), ())
    assert "withdrawal" in {c for a in s.actions for c in a.classification}


def test_the_snapshot_does_not_depend_on_the_fetch() -> None:
    assert snap(1).model_dump() == snap(1).model_dump()


def _edit(bill_id: int, change: Any) -> bytes:
    doc = json.loads(bill_bytes()[bill_id])
    change(doc)
    return json.dumps(doc).encode()


def test_an_unknown_result_or_vote_type_stops() -> None:
    def odd_result(doc: dict[str, Any]) -> None:
        doc["draft"]["billStatuses"][-1]["result"] = "BILL_SENT_TO_THE_MOON"

    with pytest.raises(P.ShapeError):
        P.snapshot(
            raw_bill(1, _edit(1, odd_result)), session_2025(), reference(), session_ended=True
        )
    votes = json.loads(recorded("votes-1"))
    votes[0]["legislatorVotes"][0]["voteType"] = "MAYBE"
    with pytest.raises(P.ShapeError):
        P.votes(json.dumps(votes).encode(), reference())


def test_a_bill_of_another_session_stops() -> None:
    def moved(doc: dict[str, Any]) -> None:
        doc["sessionId"] = 3

    with pytest.raises(P.ShapeError):
        P.snapshot(raw_bill(1, _edit(1, moved)), session_2025(), reference(), session_ended=True)
