"""K-04 parser fixtures (AGENTS.md rule 14): recorded source files -> expected snapshots.

Fixtures are in tests/fixtures/k04 (see its README for where each came from). No test here
calls a live source or needs a database.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
import yaml
from kestrel_ingest.backfill.roles import Role, close_current, merge_stretches, party_name
from kestrel_ingest.backfill.seed import US
from kestrel_ingest.congress.actions import classify
from kestrel_ingest.congress.billstatus import parse_bill
from kestrel_ingest.congress.legislators import parse_legislator
from kestrel_ingest.districts.tiger import parse_cd, parse_sld
from kestrel_ingest.people.openstates import parse_person
from kestrel_ingest.pipeline.normalize import action_hash, content_hash, normalize
from kestrel_ingest.pipeline.stage import BillState, bill_state, final_stage
from kestrel_ingest.snapshot import ActionSnap, BillSnapshot

FIXTURES = Path(__file__).parent / "fixtures" / "k04"
TODAY = date(2026, 11, 19)


def bill(name: str, today: date = TODAY, people: dict[str, str] | None = None) -> BillSnapshot:
    xml = (FIXTURES / "billstatus" / f"BILLSTATUS-{name}.xml").read_bytes()
    return parse_bill(xml, today, people)


def state(b: BillSnapshot) -> BillState:
    """The derived fields the shared committer writes (decision 0008)."""
    return bill_state(normalize(b))


# --- BILLSTATUS -------------------------------------------------------------------------


def test_enacted_joint_resolution() -> None:
    b = bill("119hjres106", people={"B001323": "person-begich"})
    s = state(b)
    assert b.source_key == "us-119-hjres-106"
    assert (b.jurisdiction_id, b.session_identifier, b.bill_type, b.base_number) == (
        US,
        "119",
        "HJRES",
        106,
    )
    assert b.identifier == "H.J.Res. 106"
    assert s.stage == "enacted"
    assert s.executive_action == "signed"
    assert s.enacted_on == date(2025, 12, 11)
    assert b.session_law_cite == "Public Law 119-50"
    assert b.introduced_on == date(2025, 7, 14)
    assert s.last_action_on == date(2025, 12, 11)
    assert [s.kind for s in b.sponsors] == ["primary"]
    assert b.sponsors[0].person_id == "person-begich"
    assert [(c.source_key, c.chamber_id) for c in b.committees] == [("govinfo/hsii00", "us-lower")]
    assert "Alaska" in b.subjects


def test_library_of_congress_duplicates_merge() -> None:
    b = bill("119hjres106")
    # Intro-H and 1000 are one introduction; E30000 and 36000 are one signing; E40000 and
    # 36000 are one became-law action.
    intro = [a for a in b.actions if "introduction" in a.classification]
    assert len(intro) == 1
    final = [(a.description, a.classification) for a in b.actions if a.chamber_id is None]
    assert final == [
        ("Presented to President.", ("executive-receipt",)),
        ("Signed by President.", ("executive-signature",)),
        ("Became Public Law No: 119-50.", ("became-law",)),
    ]
    # Every merged action is its own first occurrence: no two share an action hash.
    hashes = {action_hash(a.acted_on, a.chamber_id, a.description) for a in b.actions}
    assert len(hashes) == len(b.actions)


def test_actions_run_oldest_first() -> None:
    days = [a.acted_on for a in bill("119hjres106").actions]
    assert days == sorted(days)


def test_vetoed_bill() -> None:
    b = bill("118sjres9")
    s = state(b)
    assert s.stage == "vetoed"
    assert s.executive_action == "vetoed"
    assert s.enacted_on is None
    veto = next(a for a in b.actions if "executive-veto" in a.classification)
    assert (veto.acted_on, veto.chamber_id, veto.actor) == (date(2023, 9, 26), None, "executive")
    override = next(a for a in b.actions if "veto-override-failure" in a.classification)
    assert override.chamber_id == "us-upper"
    discharged = next(a for a in b.actions if "discharged" in a.description)
    assert (discharged.actor, discharged.committee_source_key) == ("committee", "govinfo/ssev00")
    assert "govinfo/ssev00" in {c.source_key for c in b.committees}


def test_simple_resolution_stops_at_passed_origin() -> None:
    b = bill("119hres991")
    assert b.identifier == "H.Res. 991"
    assert b.simple_resolution
    assert state(b).stage == "passed_origin"
    assert b.committees == ()


def test_dead_after_congress_ends() -> None:
    assert state(bill("117hr9426")).stage == "dead"
    # The same record read while the 117th Congress was still sitting.
    assert state(bill("117hr9426", today=date(2022, 12, 20))).stage == "in_committee"
    # An agreed simple resolution of an ended Congress is final, not dead.
    assert state(bill("119hres991", today=date(2027, 2, 1))).stage == "passed_origin"


def test_older_layout_tags() -> None:
    # The layout of the reserved-number files in the 117th Congress (H.R. 1 to 20).
    xml = (
        b"<billStatus><bill><billNumber>2</billNumber><billType>HR</billType>"
        b"<congress>117</congress><introducedDate>2021-01-03</introducedDate><actions><item>"
        b"<actionDate>2021-01-03</actionDate><text>Introduced in House</text>"
        b"<actionCode>Intro-H</actionCode><sourceSystem><name>Library of Congress</name>"
        b"</sourceSystem></item></actions></bill></billStatus>"
    )
    b = parse_bill(xml, TODAY)
    assert (b.source_key, b.title, state(b).stage) == ("us-117-hr-2", "H.R. 2", "dead")


def test_cosponsors_in_order() -> None:
    sponsors = bill("118sjres9").sponsors
    assert sponsors[0].kind == "primary"
    assert [s.ordinal for s in sponsors] == list(range(1, len(sponsors) + 1))
    assert all(s.kind == "cosponsor" and s.added_on for s in sponsors[1:])


def hashed(b: BillSnapshot) -> bytes:
    return content_hash(normalize(b))


def test_content_hash_is_stable_and_ignores_nothing_it_should_not() -> None:
    a, b = bill("119hjres106"), bill("119hjres106")
    assert hashed(a) == hashed(b)
    # The stage is derived from the actions, so a changed action moves the hash.
    vetoed = ActionSnap(
        acted_on=date(2025, 12, 12),
        chamber_id=None,
        actor="executive",
        description="Vetoed by President.",
        classification=("executive-veto",),
    )
    assert hashed(a) != hashed(b.model_copy(update={"actions": (*b.actions, vetoed)}))
    # The end of the Congress is part of the snapshot: it decides the stage.
    assert hashed(a) != hashed(bill("119hjres106", today=date(2027, 2, 1)))


def test_action_hash_matches_rule_8() -> None:
    import hashlib

    expected = hashlib.sha256(b"2025-12-11\n\nsigned by president.").digest()
    assert action_hash(date(2025, 12, 11), None, "  Signed  by\nPresident. ") == expected


@pytest.mark.parametrize(
    ("code", "source", "text", "expected"),
    [
        ("8000", "Library of Congress", "Passed/agreed to in House: x", (("passage",), "us-lower")),
        ("36000", "Library of Congress", "Signed by President.", (("executive-signature",), None)),
        ("36000", "Library of Congress", "Became Public Law No: 1.", (("became-law",), None)),
        (
            "H11100",
            "House floor actions",
            "Referred to the Committee on Rules.",
            (("referral-committee",), "us-lower"),
        ),
        (None, "Senate", "Received in the Senate.", (("receipt",), "us-upper")),
    ],
)
def test_classify(
    code: str | None, source: str, text: str, expected: tuple[tuple[str, ...], str | None]
) -> None:
    classes, chamber, _ = classify(code, source, text, None, "us-lower")
    assert (classes, chamber) == expected


# --- stage machine ----------------------------------------------------------------------


def stage(*steps: tuple[str, str | None], one_chamber: bool = False) -> str:
    actions = [
        ActionSnap(
            acted_on=date(2025, 1, 1),
            chamber_id=ch,
            description=f"step {i}",
            classification=(c,),  # type: ignore[arg-type]
        )
        for i, (c, ch) in enumerate(steps)
    ]
    return final_stage("us-lower", actions, simple_resolution=one_chamber)


def test_stage_forward_only() -> None:
    assert stage(("passage", "us-lower"), ("referral-committee", "us-lower")) == "passed_origin"


def test_stage_second_chamber() -> None:
    assert stage(("passage", "us-lower"), ("referral-committee", "us-upper")) == (
        "in_second_chamber"
    )
    assert stage(("passage", "us-lower"), ("passage", "us-upper")) == "passed_both"


def test_stage_override_after_veto() -> None:
    steps = [("passage", "us-lower"), ("passage", "us-upper"), ("executive-veto", None)]
    assert stage(*steps) == "vetoed"
    assert stage(*steps, ("veto-override-passage", "us-lower")) == "vetoed"
    assert stage(*steps, ("veto-override-passage", "us-upper"), ("became-law", None)) == ("enacted")


# --- congress-legislators ---------------------------------------------------------------


def legislators(name: str) -> dict[str, list[Role]]:
    docs = yaml.safe_load((FIXTURES / "legislators" / name).read_bytes())
    return {d["id"]["bioguide"]: parse_legislator(d, TODAY).roles for d in docs}


def current(roles: list[Role]) -> list[Role]:
    return [r for r in roles if r.end_date is None]


def test_current_house_members() -> None:
    people = legislators("legislators-current.yaml")
    (jayapal,) = current(people["J000298"])
    assert (jayapal.chamber_id, jayapal.district_code, jayapal.party) == (
        "us-lower",
        "WA-7",
        "Democratic",
    )
    assert jayapal.start_date == date(2017, 1, 3)  # consecutive terms are one stretch
    (begich,) = current(people["B001323"])
    assert (begich.district_code, begich.party) == ("AK-AL", "Republican")


def test_current_senators_hold_a_state_seat() -> None:
    people = legislators("legislators-current.yaml")
    (murray,) = current(people["M001111"])
    assert (murray.chamber_id, murray.seat_label, murray.district_code) == (
        "us-upper",
        "WA, Class 3",
        None,
    )
    cantwell = people["C000127"]
    assert [(r.chamber_id, r.end_reason) for r in cantwell] == [
        ("us-lower", "term_end"),
        ("us-upper", None),
    ]


def test_party_change_splits_a_term() -> None:
    specter = legislators("legislators-historical.yaml")["S000709"]
    assert [(r.party, r.end_date, r.end_reason) for r in specter] == [
        ("Republican", date(2009, 4, 30), "party_change"),
        ("Democratic", date(2011, 1, 3), "term_end"),
    ]


def test_party_names() -> None:
    assert party_name("Democrat") == "Democratic"
    assert party_name("Republican") == "Republican"


def test_merge_and_close() -> None:
    def role(start: date, end: date | None, code: str = "WA-7", party: str = "D") -> Role:
        return Role("us-lower", code, None, party, None, start, end, "term_end" if end else None)

    merged = merge_stretches(
        [
            role(date(2017, 1, 3), date(2019, 1, 3)),
            role(date(2019, 1, 3), date(2021, 1, 3)),
            role(date(2021, 1, 3), date(2023, 1, 3), code="WA-9"),
            role(date(2025, 1, 3), date(2027, 1, 3), code="WA-9"),
        ]
    )
    assert [(r.district_code, r.start_date, r.end_date, r.end_reason) for r in merged] == [
        ("WA-7", date(2017, 1, 3), date(2021, 1, 3), "redistricting"),
        ("WA-9", date(2021, 1, 3), date(2023, 1, 3), "term_end"),
        ("WA-9", date(2025, 1, 3), date(2027, 1, 3), "term_end"),
    ]
    closed = close_current(merged + [role(date(2027, 1, 3), None)], TODAY)
    assert closed[-1].end_date is None and closed[-1].end_reason is None
    assert len(closed) == 3  # the role that has not started is left out


# --- openstates/people ------------------------------------------------------------------


def people(name: str):  # type: ignore[no-untyped-def]
    path = next((FIXTURES / "people").glob(f"{name}-*.yml"))
    return parse_person(yaml.safe_load(path.read_bytes()), "wa", TODAY)


def test_wa_legislators() -> None:
    fitz = people("Joe-Fitzgibbon")
    assert fitz.ocd_person_id == "ocd-person/c9f41cc2-815d-4a97-b354-b6ef3383c1e1"
    (role,) = fitz.roles
    assert (role.chamber_id, role.district_code, role.party, role.title) == (
        "wa-lower",
        "34",
        "Democratic",
        "Majority Leader",
    )
    assert fitz.contact["email"] == "joe.fitzgibbon@leg.wa.gov"
    assert fitz.sort_name == "Fitzgibbon, Joe"


def test_wa_source_stretches_are_kept() -> None:
    alvarado = people("Emily-Alvarado")
    assert [(r.chamber_id, r.start_date, r.end_date) for r in alvarado.roles] == [
        ("wa-upper", date(2023, 1, 9), date(2025, 1, 21)),
        ("wa-upper", date(2025, 1, 21), None),
    ]


# --- TIGER ------------------------------------------------------------------------------


def test_congressional_districts() -> None:
    rows = list(parse_cd((FIXTURES / "tiger" / "tl_2025_53_cd119.zip").read_bytes(), 119))
    assert [(d.code, d.plan_year, d.valid_from, d.geoid, d.seats) for d in rows] == [
        ("WA-7", 2025, date(2025, 1, 3), "5307", 1),
        ("WA-9", 2025, date(2025, 1, 3), "5309", 1),
    ]
    assert rows[0].name == "Washington Congressional District 7"
    assert rows[0].geojson["type"] in ("Polygon", "MultiPolygon")


def test_state_legislative_districts() -> None:
    upper = list(parse_sld((FIXTURES / "tiger" / "tl_2026_53_sldu.zip").read_bytes(), "sldu"))
    lower = list(parse_sld((FIXTURES / "tiger" / "tl_2026_53_sldl.zip").read_bytes(), "sldl"))
    assert [(d.chamber_id, d.code, d.plan_year, d.seats) for d in upper + lower] == [
        ("wa-upper", "34", 2026, 1),
        ("wa-lower", "34", 2026, 2),
    ]


def test_wa_party_change_splits_the_role() -> None:
    doc = {
        "id": "ocd-person/00000000-0000-0000-0000-000000000001",
        "name": "Test Member",
        "party": [
            {"name": "Democratic", "end_date": "2024-06-01"},
            {"name": "Republican", "start_date": "2024-06-01"},
        ],
        "roles": [
            {
                "start_date": "2023-01-09",
                "type": "lower",
                "jurisdiction": "ocd-jurisdiction/country:us/state:wa/government",
                "district": "5",
            }
        ],
    }
    person = parse_person(doc, "wa", TODAY)
    assert [(r.party, r.start_date, r.end_date, r.end_reason) for r in person.roles] == [
        ("Democratic", date(2023, 1, 9), date(2024, 6, 1), "party_change"),
        ("Republican", date(2024, 6, 1), None, None),
    ]


def test_sponsor_match_is_part_of_the_hash() -> None:
    unmatched = hashed(bill("119hjres106", people={}))
    assert unmatched != hashed(bill("119hjres106", people={"B001323": "some-person-id"}))
    assert hashed(bill("119hjres106", people={"X000000": "other"})) == unmatched
