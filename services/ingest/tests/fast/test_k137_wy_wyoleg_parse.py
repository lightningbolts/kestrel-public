"""K-137 Wyoming fast adapter: the parser on fixtures recorded once from the real API.

The payloads are in tests/fixtures/wy_wyoleg (README.md there); no test calls the API (rule 14).
"""

from __future__ import annotations

import gzip
import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.wy_wyoleg import endpoints
from kestrel_ingest.adapters.wy_wyoleg.parse import (
    ShapeChanged,
    check_list,
    classify,
    clean,
    names,
    parse_bill,
)
from kestrel_ingest.adapters.wy_wyoleg.record import BILLS
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.stage import walk

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "wy_wyoleg"


def raw(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.json.gz").read_bytes())


def bill(number: str) -> Any:
    return parse_bill(raw(f"bill-{number}"), number)


def test_every_fixture_parses_to_its_expected_snapshot() -> None:
    expected = json.loads((FIXTURES / "expected" / "bills.json").read_text())
    assert sorted(expected) == sorted(BILLS)
    for number in BILLS:
        assert bill(number).model_dump(mode="json") == expected[number], number


def test_the_manifest_names_the_runner_urls() -> None:
    manifest = json.loads((FIXTURES / "manifest.json").read_text())
    assert manifest["files"]["list-2026"]["url"] == endpoints.bill_list(2026)
    for number in BILLS:
        assert manifest["files"][f"bill-{number}"]["url"] == endpoints.bill(2026, number)


def test_each_bill_reaches_the_stage_its_actions_say() -> None:
    stages = {}
    for number in BILLS:
        snap = bill(number)
        history = walk(snap.origin_chamber_id, snap.actions)
        stages[number] = history[-1].to_stage if history else "introduced"
    assert stages == {
        "HB0002": "enacted",
        "HB0006": "dead",  # failed introduction, 29-33
        "HB0015": "dead",  # died in committee
        "HB0019": "dead",  # failed in Committee of the Whole
        "HB0075": "enacted",  # after a concurrence
        "HB0083": "dead",  # failed third reading, and the reconsideration failed
        "HB0137": "dead",  # withdrawn by its sponsor
        "HB0178": "vetoed",  # and the override failed
        "SF0001": "enacted",  # the budget, signed with line item vetoes
        "SJ0001": "enacted",
    }


def test_bill_identity_and_fields() -> None:
    hb2 = bill("HB0002")
    assert (hb2.session_identifier, hb2.bill_type, hb2.base_number) == ("2026", "HB", 2)
    assert hb2.identifier == "HB 2" and hb2.origin_chamber_id == "wy-lower"
    assert hb2.title == "Fast Track Permits Act"
    assert hb2.session_law_cite == "2026 Wyoming Session Laws, chapter 42"
    assert hb2.effective_on == date(2026, 7, 1)
    assert [v.version_label for v in hb2.versions] == ["Introduced", "Engrossed", "Enrolled Act"]
    assert hb2.versions[0].url == "https://wyoleg.gov/2026/Introduced/HB0002.pdf"
    sf1 = bill("SF0001")
    assert sf1.origin_chamber_id == "wy-upper" and sf1.identifier == "SF 1"
    assert bill("SJ0001").classification == ("joint resolution",)
    # A dead bill's effectiveDate (3/1/2026) is a placeholder: no chapter, no effective date.
    assert bill("HB0006").effective_on is None


def test_actions_are_oldest_first_in_mountain_time() -> None:
    actions = bill("HB0002").actions
    assert [a.acted_on for a in actions] == sorted(a.acted_on for a in actions)
    assert actions[0].description == "Bill Number Assigned" and actions[0].actor == "other"
    referral = actions[2]
    assert referral.description == "H Introduced and Referred to H09 - Minerals 59-2-1-0-0"
    assert referral.classification == ("introduction", "referral-committee")
    assert referral.actor == "chamber" and referral.committee_source_key == "wy-wyoleg:H09"
    report = next(a for a in actions if a.description.startswith("H09"))
    assert report.actor == "committee"
    assert report.classification == ("committee-passage", "committee-passage-favorable")
    signed = next(a for a in actions if a.description.startswith("Governor"))
    assert signed.actor == "executive" and signed.chamber_id is None


def test_times_are_wall_clock_with_a_false_z() -> None:
    # The Education committee voted on HB 178 at '2026-02-19T00:30:39Z': half past midnight in
    # Cheyenne, on the 19th. Read as UTC it would be 5:30 PM on the 18th.
    vote = next(v for v in bill("HB0178").votes if v.motion.startswith("H04"))
    assert vote.voted_on == date(2026, 2, 19)
    assert vote.voted_at is not None and vote.voted_at.isoformat() == "2026-02-19T00:30:39-07:00"
    # After the change to daylight time, the offset follows.
    override = [v for v in bill("HB0178").votes if v.motion_kind == "override"]
    assert len(override) == 1  # the API lists it twice
    assert override[0].voted_at is not None
    assert override[0].voted_at.isoformat() == "2026-03-11T10:29:39-06:00"
    assert override[0].result == "fail" and override[0].threshold == "two_thirds_elected"


def test_every_roll_call_adds_up() -> None:
    """Section 6, vote sums: casts by position equal the reported counts."""
    total = 0
    for number in BILLS:
        for v in bill(number).votes:
            assert not v.count_failed, (number, v.motion)
            assert counts_match(v) is True, (number, v.motion)
            total += 1
    assert total == 97


def test_votes_say_aye_and_nay_and_keep_initials() -> None:
    vote = bill("HB0002").votes[0]
    assert vote.reported_counts == {"aye": 59, "nay": 2, "excused": 1, "absent": 0, "abstain": 0}
    by_name = {c.name_raw: c.position for c in vote.casts}
    assert by_name["Brown, G"] == "aye" and by_name["Brown, L"] == "aye"
    assert by_name["Brady"] == "nay" and by_name["Kelly"] == "excused"
    assert {c.position for c in vote.casts} <= {"aye", "nay", "excused", "absent", "present"}
    committee = next(v for v in bill("HB0002").votes if v.motion_kind == "committee")
    assert committee.committee_source_key == "wy-wyoleg:H09"
    assert committee.threshold == "majority_committee" and committee.result == "pass"
    failed = bill("HB0006").votes[0]
    assert (failed.motion_kind, failed.threshold, failed.result) == (
        "procedural",
        "two_thirds_elected",
        "fail",
    )


def test_names_join_initials() -> None:
    assert names("Brown, G, Brown, L, Larson, JT, Byron") == [
        "Brown, G",
        "Brown, L",
        "Larson, JT",
        "Byron",
    ]
    assert names("") == [] and names(None) == []


def test_classes_of_wyoming_lines() -> None:
    assert classify("H Failed Introduction 40-22-0-0-0") == ("failure",)
    assert classify("S 3rd Reading:Passed 31-0-0-0-0") == ("reading-3", "passage")
    reconsider = "S 3rd Reading:S Bill Reconsideration Motion Failed by Roll Call 11-20"
    assert classify(reconsider) == ()
    assert classify("H 2nd Reading:Laid Back") == ()
    assert classify("Governor Signed and Line Item Vetoed") == (
        "executive-signature",
        "executive-veto-line-item",
    )
    assert classify("Governor Vetoed HEA No. 0035") == ("executive-veto",)
    assert classify("Assigned Chapter Number 42") == ("became-law",)
    assert classify("S:Died in Committee Returned Bill Pursuant to SR 5-4") == (
        "committee-failure",
        "failure",
    )


def test_the_list_matches_each_bills_newest_action() -> None:
    rows = {r.number: r for r in check_list(raw("list-2026"))}
    assert len(rows) == 335
    for number in BILLS:
        doc = json.loads(raw(f"bill-{number}"))
        newest = max(doc["billActions"], key=lambda a: a["statusDate"])
        assert rows[number].last_action == clean(newest["statusMessage"]), number
        assert rows[number].last_action_date[:10] == newest["statusDate"][:10], number


# --- shape checks: stop with a clear error ---------------------------------------------------


def test_a_changed_bill_shape_stops_the_parser() -> None:
    doc = json.loads(raw("bill-HB0002"))
    del doc["billActions"]
    with pytest.raises(ShapeChanged, match="no field 'billActions'"):
        parse_bill(json.dumps(doc).encode(), "HB0002")
    doc = json.loads(raw("bill-HB0002"))
    doc["rollCalls"][0]["yesVotesCount"] = "59"
    with pytest.raises(ShapeChanged, match="'yesVotesCount' is str"):
        parse_bill(json.dumps(doc).encode(), "HB0002")
    doc = json.loads(raw("bill-HB0002"))
    doc["billActions"][0]["statusDate"] = "03/05/2026 1:08 PM"
    with pytest.raises(ShapeChanged, match="unknown time"):
        parse_bill(json.dumps(doc).encode(), "HB0002")
    with pytest.raises(ShapeChanged, match="answered for 'HB0002'"):
        parse_bill(raw("bill-HB0002"), "HB0006")
    with pytest.raises(ShapeChanged, match="not JSON"):
        parse_bill(b"<html>Service Unavailable</html>", "HB0002")


def test_a_changed_list_shape_stops_the_parser() -> None:
    doc = json.loads(raw("list-2026"))
    with pytest.raises(ShapeChanged, match="paged"):
        check_list(json.dumps({**doc, "@odata.nextLink": "x"}).encode())
    doc["value"][0]["billNum"] = "HB 2"
    with pytest.raises(ShapeChanged, match="bill number"):
        check_list(json.dumps(doc).encode())
    with pytest.raises(ShapeChanged, match="no field 'value'"):
        check_list(b"{}")


RULES_2027 = FIXTURES / "2027"


def test_rules_resolutions_parse_under_their_public_numbers() -> None:
    """K-206, decision 0290: the 2027 list numbers House rules HR and joint rules JR, while the
    API files them under billType 'HJ' and 'SJ'. Recorded once on 2026-11-28."""
    manifest = json.loads((RULES_2027 / "manifest.json").read_text())
    assert manifest["files"]["list-2027"]["url"] == endpoints.bill_list(2027)
    numbers = [
        r.number
        for r in check_list(gzip.decompress((RULES_2027 / "list-2027.json.gz").read_bytes()))
    ]
    assert {"HR0001", "HR0002", "JR0001"} <= set(numbers)
    got = {}
    for number in ("HR0001", "HR0002", "JR0001"):
        assert manifest["files"][f"bill-{number}"]["url"] == endpoints.bill(2027, number)
        body = gzip.decompress((RULES_2027 / f"bill-{number}.json.gz").read_bytes())
        got[number] = parse_bill(body, number)
    hr = got["HR0001"]
    assert (hr.source_key, hr.identifier, hr.bill_type, hr.base_number) == (
        "2027/HR0001",
        "HR 1",
        "HR",
        1,
    )
    assert (hr.origin_chamber_id, hr.classification, hr.simple_resolution) == (
        "wy-lower",
        ("resolution",),
        True,
    )
    assert hr.title == "House rules"
    jr = got["JR0001"]
    assert (jr.identifier, jr.origin_chamber_id, jr.classification, jr.simple_resolution) == (
        "JR 1",
        None,
        ("joint resolution",),
        False,
    )


def test_a_rules_number_with_another_bill_type_still_stops_the_parser() -> None:
    body = gzip.decompress((RULES_2027 / "bill-HR0001.json.gz").read_bytes())
    doc = json.loads(body)
    doc["billType"] = "HR"
    with pytest.raises(ShapeChanged, match="billType 'HR'"):
        parse_bill(json.dumps(doc).encode(), "HR0001")
