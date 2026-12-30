"""K-861. Replay the saved source wording and the three recorded state feeds offline."""

import json
import re
from pathlib import Path

import pytest
from fast.hi_fixtures import measure_page
from fast.test_k109_ca_parse import SB16, snap
from fast.test_k142_sd_parse import snapshot
from kestrel_ingest.adapters.hi_capitol.parse import parse_measure
from kestrel_ingest.openstates import source
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.pipeline.committee_refs import CommitteeRow
from kestrel_ingest.pipeline.normalize import normalize
from kestrel_ingest.pipeline.vote_committees import (
    COMMITTEE_MOTION,
    FLOOR_MOTION,
    named_committee,
    vote_ref,
)
from kestrel_ingest.snapshot import CommitteeSnap

FIXTURES = Path(__file__).parent / "fixtures" / "openstates"
MOTIONS = json.loads((FIXTURES / "k861_motions.json").read_text())["motions"]


@pytest.mark.parametrize(
    ("state", "name"),
    [
        ("hi", "Ways and Means"),
        ("tn", "Education"),
        ("pa", "Aging and Older Adult Services"),
        ("ok", "Public Health"),
    ],
)
def test_chamber_organization_and_committee_in_motion(state: str, name: str) -> None:
    j = JURISDICTIONS[state]
    org = source.Org("body", "Senate", "upper", None)
    vote = source._vote(
        j,
        source._Chambers(j, {org.id: org}),
        "v",
        MOTIONS[state],
        [],
        "2026-01-12",
        "pass",
        org.id,
        {"yes": 1},
        [],
        {},
    )
    ref = vote_ref(vote.chamber_id, vote.source_key, vote.motion)
    assert ref
    rows = [
        CommitteeRow(side, f"{state}-{side}", name, None, True, True) for side in ("lower", "upper")
    ]
    assert named_committee(ref, rows, vote.chamber_id) == "upper"
    assert named_committee(ref, rows[:1], vote.chamber_id) is None


def test_illinois_file_names_the_body_when_the_motion_is_only_education() -> None:
    rows = json.loads((FIXTURES / "il_103rd_hb3402.json").read_text())
    j = JURISDICTIONS["il"]
    for row in rows["opencivicdata_voteevent"]:
        org = source.Org(row["organization_id"], "House", "lower", None)
        vote = source._vote(
            j,
            source._Chambers(j, {org.id: org}),
            row["id"],
            row["motion_text"],
            row["motion_classification"],
            row["start_date"],
            row["result"],
            org.id,
            {"yes": 1},
            [],
            {},
            row["dedupe_key"],
        )
        assert (vote.motion_kind == "committee") == ("/committeevotes/" in row["dedupe_key"])


def test_hawaii_status_and_split_tallies_use_the_voting_code() -> None:
    for number, code in [(328, "AGR"), (472, "JDC")]:
        bill = parse_measure(measure_page(f"HB{number}"), "HB", number, 2026)
        vote = next(v for v in bill.votes if f":{code}:" in v.source_key)
        assert vote_ref(vote.chamber_id, vote.source_key, vote.motion) == code
    assert (
        vote_ref(
            "hi-upper",
            "hi-capitol:2026:SB1:2026-01-12:S:JDC:1",
            "The committee(s) on WAM/JDC recommend(s) ... (JDC)",
        )
        == "JDC"
    )


def test_location_and_full_body_come_from_the_recorded_feeds() -> None:
    ca = normalize(snap(SB16))
    assert {v.committee_ref for v in ca.votes if ":CS61|" in v.source_key} == {"Appropriations"}
    assert all(not v.committee_ref for v in ca.votes if "FLOOR|" in v.source_key)
    committee, floor = snapshot("HB 1001").votes[:2]
    assert vote_ref(committee.chamber_id, committee.source_key, committee.motion) == (
        "House Agriculture and Natural Resources"
    )
    assert floor.motion == "Do Pass Amended" and floor.motion_kind == "passage"


@pytest.mark.parametrize(
    "motion",
    [
        *MOTIONS.values(),
        "[First] hearing set for ...: Failed passage in Committee",
        "H Reported from Finance (22-Y 0-N)",
        "Reported Do Pass (H)",
        "H03 - Revenue:Recommend Amend and Do Pass 8-0-1-0-0",
        "Report passage recommended by Committee on Education",
        "Favorable (Intergovernmental Affairs Subcommittee)",
        "Committee Vote",
        "Failed in S/C",
    ],
)
def test_source_wording_identifies_committee_business(motion: str) -> None:
    assert re.search(COMMITTEE_MOTION, motion, re.I)
    assert not re.search(FLOOR_MOTION, motion, re.I)


@pytest.mark.parametrize(
    "motion",
    [
        "Adopt Conference Committee Report",
        "Committee of the Whole amendment",
        "Committee of the whole, Amd",
        "Motion to withdraw from committee",
        "Motion to discharge the Committee on Rules",
        "Motion to re-refer to the Committee on Rules",
        "Re-refer to committee",
        "ACC MAJ OTP AS AMENDED REP",
        'AC OTP-AM BY CA "A"',
        "ACCEPT REPORT 'A' OUGHT TO PASS AS AMENDED",
        "Shall the bill pass?",
    ],
)
def test_floor_business_overrides_a_committee_tag(motion: str) -> None:
    assert re.search(FLOOR_MOTION, motion, re.I)


def test_source_organization_is_authoritative() -> None:
    j = JURISDICTIONS["ok"]
    house = source.Org("lower", "House", "lower", None)
    health = source.Org("health", "Public Health", "committee", house.id)
    orgs = {org.id: org for org in (house, health)}
    bodies: dict[str, CommitteeSnap] = {}
    vote = source._vote(
        j,
        source._Chambers(j, orgs),
        "v",
        "Adopt Amendment",
        ["amendment-passage"],
        "2026-01-12",
        "pass",
        health.id,
        {"yes": 1},
        [],
        bodies,
    )
    assert vote.committee_source_key == health.id
    assert bodies[health.id].chamber_id == vote.chamber_id == "ok-lower"


def test_linked_report_can_name_the_voter_only_in_the_same_chamber() -> None:
    j = JURISDICTIONS["pa"]
    orgs = {
        "house": source.Org("house", "House", "lower", None),
        "senate": source.Org("senate", "Senate", "upper", None),
        "aging": source.Org("aging", "Aging", "committee", "house"),
    }
    for chamber, expected in [("house", "aging"), ("senate", None)]:
        vote = source._vote(
            j,
            source._Chambers(j, orgs),
            "v",
            "Adopt Amendment",
            [],
            "2026-01-12",
            "pass",
            chamber,
            {"yes": 1},
            [],
            {},
            report_org="aging",
        )
        assert vote.committee_source_key == expected
