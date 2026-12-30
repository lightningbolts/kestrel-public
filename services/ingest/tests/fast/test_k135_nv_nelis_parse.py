"""K-135 Nevada NELIS parser, on payloads recorded once from the real site (rule 14)."""

from __future__ import annotations

from datetime import date

import pytest
from kestrel_ingest.adapters.nv_nelis import endpoints
from kestrel_ingest.adapters.nv_nelis.fetch import member_links, vote_type_links
from kestrel_ingest.adapters.nv_nelis.live import session_slug
from kestrel_ingest.adapters.nv_nelis.parse import (
    LOWER,
    UPPER,
    ShapeChanged,
    TreeBill,
    parse_bill,
    parse_tree,
    sentences,
)
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.stage import final_stage
from kestrel_ingest.snapshot import BillSnapshot

from fast.nv_nelis_fixtures import KEYS, SLUG, body

TREES = {h: parse_tree(body(endpoints.tree(SLUG, n))) for h, n in endpoints.TREE_NODES.items()}
BY_NAME = {b.identifier: b for bills in TREES.values() for b in bills}


def parts_of(key: int) -> dict[str, bytes]:
    parts = {
        "overview": body(endpoints.tab(SLUG, key, "Overview")),
        "text": body(endpoints.tab(SLUG, key, "Text")),
        "votes": body(endpoints.tab(SLUG, key, "Votes")),
    }
    for type_id, url in vote_type_links(parts["votes"]):
        parts[f"votes-{type_id}"] = body(url)
        for vote_key, members in member_links(parts[f"votes-{type_id}"]):
            parts[f"members-{vote_key}"] = body(members)
    return parts


def snap(name: str, *, ended: bool = True) -> BillSnapshot:
    return parse_bill(parts_of(KEYS[name]), BY_NAME[name], SLUG, session_ended=ended)


def stage(s: BillSnapshot) -> str:
    return final_stage(
        s.origin_chamber_id, s.actions, unicameral=False, simple_resolution=s.simple_resolution
    )


def test_the_trees_list_every_bill_of_both_houses() -> None:
    assembly, senate = TREES["assembly"], TREES["senate"]
    assert len(assembly) == 628 and len(senate) == 536
    assert {b.bill_type for b in assembly} == {"AB", "AJR", "ACR", "AR", "IP"}
    assert {b.bill_type for b in senate} == {"SB", "SJR", "SCR", "SR"}
    assert BY_NAME["AB 1"] == TreeBill(11742, "AB", 1)
    assert {name: BY_NAME[name].key for name in KEYS} == KEYS


def test_a_tree_of_another_shape_stops_the_run() -> None:
    with pytest.raises(ShapeChanged):
        parse_tree(b"<html>Service unavailable</html>")
    with pytest.raises(ShapeChanged):
        parse_tree(b'[{"Id": 1, "text": "Assembly Bill One"}]')


def test_session_slugs_and_identifiers() -> None:
    assert endpoints.session_identifier("83rd2025") == "83"
    assert endpoints.session_identifier("84th2027") == "84"
    assert endpoints.session_identifier("36th2025Special") == "2025Special36"
    assert session_slug(date(2025, 3, 1)) == "83rd2025"
    assert session_slug(date(2026, 11, 14)) == "83rd2025"
    assert session_slug(date(2026, 11, 15)) == "84th2027"
    assert session_slug(date(2027, 6, 1)) == "84th2027"
    assert session_slug(date(2029, 2, 1)) == "85th2029"


def test_a_history_row_splits_into_one_action_per_sentence() -> None:
    assert sentences(
        "From committee: Amend, and do pass as amended. Placed on General File. Read third time."
        " Amended. (Amend. No. 760.) Reprinting dispensed with. Read third time. Passed, as"
        " amended. Title approved. (Yeas: 20, Nays: None, Excused: 1.) To printer."
    ) == [
        "From committee: Amend, and do pass as amended.",
        "Placed on General File.",
        "Read third time.",
        "Amended. (Amend. No. 760.)",
        "Reprinting dispensed with.",
        "Read third time.",
        "Passed, as amended.",
        "Title approved. (Yeas: 20, Nays: None, Excused: 1.)",
        "To printer.",
    ]
    # NELIS sometimes leaves out the space: "Approved by the Governor.Chapter 60."
    assert sentences("Approved by the Governor.Chapter 60.") == [
        "Approved by the Governor.",
        "Chapter 60.",
    ]
    assert sentences("Enrolled and delivered to Secretary of State. File No. 1.") == [
        "Enrolled and delivered to Secretary of State.",
        "File No. 1.",
    ]


def test_ab1_a_law_signed_by_the_governor() -> None:
    s = snap("AB 1")
    assert (s.source, s.source_key, s.session_identifier) == ("nv-nelis", "83rd2025/AB 1", "83")
    assert (s.bill_type, s.base_number, s.identifier, s.origin_chamber_id) == (
        "AB",
        1,
        "AB 1",
        LOWER,
    )
    assert s.title == (
        "Voids certain regulations relating to the development and disposal of land in the"
        " Fort Mohave Valley."
    )
    assert s.description is not None and s.description.startswith("AN ACT relating to public lands")
    assert s.introduced_on == date(2024, 9, 27)
    assert s.effective_on == date(2025, 5, 28)
    assert s.session_law_cite == "Statutes of Nevada 2025, Chapter 60"
    assert [(sp.name_raw, sp.kind, sp.chamber_id) for sp in s.sponsors] == [
        ("Assembly Committee on Government Affairs", "primary", LOWER)
    ]
    assert [(v.version_label, v.url) for v in s.versions] == [
        ("As Introduced", "https://www.leg.state.nv.us/Session/83rd2025/Bills/AB/AB1.pdf"),
        ("As Enrolled", "https://www.leg.state.nv.us/Session/83rd2025/Bills/AB/AB1_EN.pdf"),
    ]
    first = s.actions[0]
    assert (first.acted_on, first.chamber_id, first.description, first.classification) == (
        date(2024, 9, 27),
        LOWER,
        "Prefiled.",
        ("filing",),
    )
    referral = s.actions[1]
    assert referral.committee_ref == "Government Affairs"
    assert referral.classification == ("referral-committee",)
    # The Assembly passes it, the Senate receives it: the house moves with "In Senate."
    passed = [a for a in s.actions if a.acted_on == date(2025, 4, 15)]
    assert [(a.description, a.chamber_id, a.classification) for a in passed] == [
        ("Read third time.", LOWER, ("reading-3",)),
        ("Passed.", LOWER, ("passage",)),
        ("Title approved. (Yeas: 35, Nays: 7.)", LOWER, ()),
        ("To Senate.", LOWER, ()),
        ("In Senate.", UPPER, ("receipt",)),
    ]
    last = s.actions[-2:]
    assert [(a.description, a.actor, a.chamber_id, a.classification) for a in last] == [
        ("Approved by the Governor.", "executive", None, ("executive-signature",)),
        ("Chapter 60.", "executive", None, ("became-law",)),
    ]
    assert stage(s) == "enacted"
    assert [h.committee_name for h in s.hearings] == [
        "Assembly Government Affairs",
        "Assembly Government Affairs",
        "Senate Government Affairs",
    ]  # the fourth, a work session at "See Agenda", has no time to store
    work = s.hearings[1]
    assert (work.kind, work.status, work.starts_at.isoformat()) == (
        "work_session",
        "held",
        "2025-04-08T09:00:00-07:00",
    )
    assert work.items[0].description == "Do pass"


def test_ab1_roll_calls_add_up() -> None:
    s = snap("AB 1")
    assembly, senate = s.votes
    assert (assembly.chamber_id, assembly.voted_on, assembly.motion) == (
        LOWER,
        date(2025, 4, 15),
        "Final Passage (As Introduced)",
    )
    assert (assembly.motion_kind, assembly.threshold, assembly.result) == (
        "passage",
        "majority_elected",
        "pass",
    )
    assert assembly.reported_counts == {
        "yea": 35,
        "nay": 7,
        "excused": 0,
        "not voting": 0,
        "absent": 0,
    }
    assert len(assembly.casts) == 42 and counts_match(assembly) is True
    names = {c.name_raw: c.position for c in assembly.casts}
    assert names["Anderson, Natha"] == "aye" and names["Dickman, Jill"] == "nay"
    assert names["D'Silva, Reuben"] == "aye"  # entities decoded
    assert (senate.chamber_id, senate.reported_counts["yea"], len(senate.casts)) == (UPPER, 21, 21)
    assert assembly.source_key == "nv-nelis:83rd2025:12269"


@pytest.mark.parametrize("name", sorted(KEYS))
def test_every_recorded_roll_call_adds_up(name: str) -> None:
    """Vote sums (AGENTS.md section 6): casts by position equal the reported counts."""
    for vote in snap(name).votes:
        assert not vote.count_failed
        assert counts_match(vote) is True, (name, vote.source_key)


def test_ab44_a_veto_after_a_reconsidered_senate_vote() -> None:
    s = snap("AB 44")
    assert stage(s) == "vetoed"
    assert [
        (v.chamber_id, v.reported_counts["yea"], v.reported_counts["nay"]) for v in s.votes
    ] == [
        (LOWER, 24, 18),
        (UPPER, 14, 7),
        (UPPER, 13, 8),
    ]
    assert any(a.classification == ("reconsideration",) for a in s.actions)
    assert [v.motion for v in s.votes][1] == "Final Passage (2nd Reprint)"


def test_sb2_skips_the_no_vote_recorded_placeholder() -> None:
    s = snap("SB 2")
    assert s.votes == ()  # NELIS lists 0 yeas, 0 nays and 21 absent: nobody voted
    assert s.actions[-1].description == (
        "(Pursuant to Joint Standing Rule No. 14.3.1, no further action allowed.)"
    )
    assert s.actions[-1].classification == ("failure",)
    assert stage(s) == "dead"


def test_amended_bills_concur_and_keep_every_reprint() -> None:
    s = snap("AB 250")
    assert [v.source_version_key for v in s.versions] == [
        "AB250",
        "AB250_R1",
        "AB250_R2",
        "AB250_R3",
        "AB250_EN",
    ]
    assert any(a.classification == ("concurrence",) and a.chamber_id == LOWER for a in s.actions)
    assert [(sp.name_raw, sp.kind, sp.ordinal) for sp in s.sponsors][:2] == [
        ("Heather Goulding", "primary", 1),  # "Assemblymember" taken off
        ("Natha Anderson", "cosponsor", 2),
    ]
    assert [sp.chamber_id for sp in s.sponsors if sp.kind == "cosponsor"] == [LOWER] * 5 + [
        UPPER
    ] * 2  # Senators co-sponsor Assembly bills
    assert stage(s) == "enacted"


def test_resolutions() -> None:
    assert (snap("AR 1").simple_resolution, stage(snap("AR 1"))) == (True, "passed_origin")
    assert (snap("SR 1").classification, stage(snap("SR 1"))) == (("resolution",), "passed_origin")
    assert (snap("ACR 1").classification, stage(snap("ACR 1"))) == (
        ("concurrent resolution",),
        "passed_both",
    )
    sjr = snap("SJR 1")
    assert (sjr.classification, sjr.origin_chamber_id, stage(sjr)) == (
        ("joint resolution",),
        UPPER,
        "passed_both",
    )


def test_a_bill_short_of_final_dies_when_the_session_ended() -> None:
    assert snap("AB 100", ended=True).session_ended is True
    assert snap("AB 100", ended=False).session_ended is False


def test_the_same_payloads_give_the_same_snapshot() -> None:
    for name in KEYS:
        assert snap(name) == snap(name)


def test_an_overview_of_another_shape_stops_the_bill() -> None:
    with pytest.raises(ShapeChanged):
        parse_bill({"overview": b"<div>Sign in</div>"}, BY_NAME["AB 1"], SLUG, session_ended=False)
