"""K-144 parser fixtures (decision 0242): North Dakota's bills.json and roll_call.json, cut from
files recorded once (tests/fixtures/nd_legis, rule 14). No database, no network."""

from __future__ import annotations

import gzip
import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.nd_legis import parse
from kestrel_ingest.adapters.nd_legis.parse import ShapeChanged
from kestrel_ingest.identity import ND
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.stage import final_stage
from kestrel_ingest.snapshot import BillSnapshot

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "nd_legis"


def body(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.json.gz").read_bytes())


def snaps() -> dict[str, BillSnapshot]:
    assembly, out = parse.parse_files(body("bills"), body("roll_call"))
    assert assembly == "69"
    return {s.identifier: s for s in out}


def stage(s: BillSnapshot) -> str:
    return final_stage(s.origin_chamber_id, s.actions, simple_resolution=s.simple_resolution)


def test_the_urls_and_the_newest_assembly() -> None:
    assert parse.newest_assembly(body("assemblies")) == "69-2025"
    assert parse.assembly_url("69-2025", "bills") == (
        "https://ndlegis.gov/api/assembly/69-2025/data/bills.json"
    )
    assert parse.assembly_number("69-2025") == "69"


def test_the_assembly_follows_the_biennium() -> None:
    """A date picks the assembly, so a new year needs no code change (decision 0678)."""
    assert parse.current_assembly(date(2025, 12, 31)) == "69-2025"
    assert parse.current_assembly(date(2026, 1, 1)) == "69-2025"
    assert parse.current_assembly(date(2026, 12, 31)) == "69-2025"
    assert parse.current_assembly(date(2027, 1, 1)) == "70-2027"


def test_every_recorded_bill_parses_with_its_stage() -> None:
    got = {k: (stage(s), len(s.actions), len(s.votes)) for k, s in snaps().items()}
    assert got == {
        "HB 1001": ("enacted", 19, 3),
        "HB 1003": ("enacted", 34, 6),
        "HB 1104": ("in_committee", 4, 0),
        "HB 1160": ("enacted", 21, 4),
        "HB 1540": ("vetoed", 34, 5),
        "HB 1628": ("enacted", 19, 3),
        "SB 2008": ("dead", 4, 1),
        "SB 2405": ("dead", 8, 2),
        "HCR 3001": ("dead", 9, 1),
    }


def test_bill_identity_is_the_assembly_and_the_number() -> None:
    """Rule 6: North Dakota numbers once per assembly, special sessions included (HB 1628 is of
    the September 2026 special session), and Open States keys the assembly as '69'."""
    s = snaps()
    hb = s["HB 1628"]
    assert (hb.jurisdiction_id, hb.session_identifier, hb.bill_type, hb.base_number) == (
        ND,
        "69",
        "HB",
        1628,
    )
    assert hb.source_key == "69/1628"
    assert hb.origin_chamber_id == "nd-lower"
    assert s["SB 2008"].origin_chamber_id == "nd-upper"
    assert s["HCR 3001"].classification == ("resolution",)
    assert not s["HCR 3001"].simple_resolution


def test_hb_1001_snapshot() -> None:
    hb = snaps()["HB 1001"]
    assert hb.short_title and hb.short_title.startswith("Relating to salaries of the governor")
    assert hb.introduced_on == date(2025, 1, 7)
    first = hb.actions[0]
    assert (first.acted_on, first.chamber_id, first.classification) == (
        date(2025, 1, 7),
        "nd-lower",
        ("introduction", "reading-1", "referral-committee"),
    )
    passed = hb.actions[4]
    assert passed.description == "Second reading, passed, yeas 83 nays 4"
    assert passed.classification == ("passage", "reading-2")
    assert hb.actions[-1].description == "Filed with Secretary Of State 04/11"
    assert hb.actions[-1].classification == ("became-law",)
    assert hb.versions[0].source_version_key == "25.0145.01000"
    assert hb.versions[0].url.endswith("/documents/25-0145-01000.pdf")
    assert hb.sponsors[0].name_raw == "House Appropriations"
    assert hb.sponsors[0].source_member_id is None  # a committee sponsor
    h = hb.hearings[0]
    assert h.source_key == "nd-legis/hearing/39189"
    assert h.committee_source_key == "nd-legis/committee/1947"
    assert h.starts_at.isoformat() == "2025-01-17T08:30:00-06:00"
    assert (h.kind, h.items[0].item_kind, h.location) == ("committee", "public_hearing", "Prairie")


def test_dates_are_bismarcks_and_a_floor_time_of_235959_means_none() -> None:
    """Rule 7: the file's times are local with no offset. A roll call keeps its time; an action
    keeps its date only."""
    vote = snaps()["HB 1001"].votes[0]
    assert vote.voted_on == date(2025, 2, 20)
    assert vote.voted_at is not None and vote.voted_at.isoformat() == "2025-02-20T13:37:13-06:00"
    assert parse.has_time("2025-02-20T13:37:13")
    assert not parse.has_time("2025-02-20T23:59:59")


def test_votes_say_aye_and_nay_and_add_up() -> None:
    """Rule 9 and section 15: Yea is aye, Nay is nay; every recorded roll call's casts equal its
    totals."""
    all_votes = [v for s in snaps().values() for v in s.votes]
    assert len(all_votes) == 25
    for v in all_votes:
        assert counts_match(v) is True, v.source_key
        assert {c.position for c in v.casts} <= {"aye", "nay", "absent"}
    hb = snaps()["HB 1001"].votes[0]
    assert (hb.source_key, hb.chamber_id, hb.motion, hb.motion_kind, hb.result) == (
        "nd-legis/roll/202501H00534",
        "nd-lower",
        "Final Passage",
        "passage",
        "pass",
    )
    assert hb.reported_counts == {"aye": 83, "nay": 4, "absent": 6}
    assert hb.casts[0].source_member_id is not None


def test_a_cast_list_that_does_not_add_up_is_held() -> None:
    rolls = json.loads(body("roll_call"))
    roll = dict(rolls["roll_call"][0])
    roll["total_yeas"] = int(roll["total_yeas"]) + 1
    vote = parse.vote_snap(roll)
    assert vote.count_failed and vote.casts == ()


def test_a_veto_sustained_bill_filed_with_the_secretary_is_not_a_law() -> None:
    hb = snaps()["HB 1540"]
    assert hb.actions[-1].description == "Filed with Secretary Of State 04/29"
    assert hb.actions[-1].classification == ()
    assert stage(hb) == "vetoed"


def test_an_item_veto_is_still_signed() -> None:
    hb = snaps()["HB 1003"]
    signed = [a for a in hb.actions if "executive-signature" in a.classification]
    assert signed[0].classification == ("executive-signature", "executive-veto-line-item")


def test_a_committee_report_reads_its_recommendation() -> None:
    c = parse.classify
    assert c(
        "Committee report", "Reported back, do not pass, placed on calendar 5 0 0", is_bill=True
    ) == (
        "committee-passage",
        "committee-passage-unfavorable",
    )
    assert c("Committee report", "Reported back without recommendation 9 1 0", is_bill=True) == (
        "committee-passage",
    )
    assert c("Committee report", "Conference committee report adopted", is_bill=True) == ()
    assert (
        c("Filed with Secretary of State", "Filed with Secretary Of State 04/11", is_bill=False)
        == ()
    )


def _bills() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(body("bills"))
    return data


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.pop("bills"),
        lambda d: d["bills"]["1001"].pop("actions"),
        lambda d: d["bills"]["1001"]["actions"][0].pop("date"),
    ],
)
def test_a_changed_shape_stops_with_a_clear_error(change: Any) -> None:
    """Decision 0149, section 1, rule 9: the files are documented only as models, so a missing
    field stops the run instead of writing bad rows."""
    data = _bills()
    change(data)
    with pytest.raises(ShapeChanged):
        parse.parse_files(json.dumps(data).encode(), body("roll_call"))


def test_a_changed_roll_call_shape_stops_too() -> None:
    rolls = json.loads(body("roll_call"))
    rolls["roll_call"][0].pop("member_votes")
    with pytest.raises(ShapeChanged):
        parse.parse_files(body("bills"), json.dumps(rolls).encode())
    rolls = json.loads(body("roll_call"))
    rolls["roll_call"][0]["member_votes"][0]["vote"] = "Maybe"
    with pytest.raises(ShapeChanged):
        parse.parse_files(body("bills"), json.dumps(rolls).encode())


def test_digests_move_only_for_the_bill_that_changed() -> None:
    before = parse.bill_digests(body("bills"), body("roll_call"))
    data = _bills()
    data["bills"]["2008"]["actions"].append(
        {
            "id": 1,
            "description": "Reconsidered",
            "date": "2025-02-01T23:59:59",
            "category": "Reconsider",
            "chamber": "Senate",
            "bill_version": None,
            "roll_call": {},
        }
    )
    data["last_updated"] = "2026-11-27T10:00:00"
    after = parse.bill_digests(json.dumps(data).encode(), body("roll_call"))
    assert {k for k in after if after[k] != before[k]} == {"2008"}
