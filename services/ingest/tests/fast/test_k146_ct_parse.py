"""K-146: the Connecticut General Assembly's FTP files, parsed (decision 0259).

Every file here was recorded once from `ftp.cga.ct.gov` on 2026-11-27
(tests/fixtures/ct_cga/README.md). No test calls the live server (rule 14).
"""

from __future__ import annotations

import gzip
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from kestrel_ingest.adapters.ct_cga import parse
from kestrel_ingest.adapters.ct_cga.parse import (
    BillId,
    ShapeChanged,
    parse_bill_num,
    parse_roll_call,
    pdf_text,
    vote_file,
    vote_snap,
)
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.normalize import action_hash
from kestrel_ingest.pipeline.stage import bill_state
from kestrel_ingest.snapshot import BillSnapshot

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "ct_cga"
EASTERN = ZoneInfo("America/New_York")


def body(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def listing(kind: str) -> list[str]:
    return body(f"{kind}.txt").decode().split()


def recorded_files() -> parse.Files:
    bodies = {name: body(name) for name in parse.DATA_FILES}
    return parse.read_files(bodies, listing("tob-h") + listing("tob-s"))


@pytest.fixture(scope="module")
def snaps() -> dict[str, BillSnapshot]:
    return {s.identifier: s for s in parse.snapshots(recorded_files())}


def test_every_bill_and_action_in_the_files_is_read(snaps: dict[str, BillSnapshot]) -> None:
    assert len(snaps) == 1283
    assert sum(len(s.actions) for s in snaps.values()) == 11614
    assert {s.session_identifier for s in snaps.values()} == {"2026"}
    types = {s.bill_type for s in snaps.values()}
    assert types == {"HB", "SB", "HJ", "SJ", "HR", "SR"}


def test_bill_identity() -> None:
    # Rule 6: the CGA's zero-padded code is the type and the base number.
    assert parse_bill_num("HB05467") == BillId("HB", 5467)
    assert parse_bill_num("SJ00011") == BillId("SJ", 11)
    assert BillId("SB", 83).code == "SB00083"
    assert BillId("SB", 83).identifier == "SB 83"
    assert BillId("HB", 5467).origin == "ct-lower"
    assert parse_bill_num("LCO1234") is None


def test_a_bill_from_referral_to_signature(snaps: dict[str, BillSnapshot]) -> None:
    hb = snaps["HB 5467"]
    assert hb.source_key == "2026/HB05467"
    assert hb.origin_chamber_id == "ct-lower"
    assert hb.title.startswith("AN ACT")
    assert hb.introduced_on == date(2026, 3, 5)
    got = [(a.acted_on, a.chamber_id, a.description, a.classification) for a in hb.actions]
    assert got[0] == (
        date(2026, 3, 5),
        "ct-lower",
        "REF. TO JOINT COMM. ON Commerce",
        ("referral-committee",),
    )
    assert (
        date(2026, 3, 26),
        "ct-lower",
        "REFERRED TO Office of Legislative Research AND Office of Fiscal Analysis 03/31/26",
        (),
    ) in got
    assert (date(2026, 4, 1), "ct-lower", "FILE NO. 332", ()) in got
    # The House passes it, so the Senate's actions are the Senate's.
    assert (date(2026, 4, 23), "ct-lower", "HOUSE PASSED, HOUSE AMEND. SCH. A", ("passage",)) in got
    assert (date(2026, 5, 6), "ct-upper", "SEN. PASSED, HO. AMEND. SCH. A", ("passage",)) in got
    assert got[-1] == (date(2026, 6, 2), "ct-lower", "SIGNED BY GOVERNOR", ("executive-signature",))
    assert hb.actions[-1].actor == "executive"
    state = bill_state(hb)
    assert state.stage == "enacted"
    assert [t.to_stage for t in state.transitions] == [
        "in_committee",
        "passed_committee",
        "passed_origin",
        "in_second_chamber",
        "passed_both",
        "to_executive",
        "enacted",
    ]


def test_qualifiers_that_name_the_session_are_bracketed() -> None:
    row = {"act_desc": "PUBLIC HEARING", "qual1": "2026-03-06", "qual2": "10:00 AM"}
    assert parse.description(row, "2026", {}) == "PUBLIC HEARING (2026-03-06 10:00 AM)"
    row = {"act_desc": "PUBLIC ACT", "qual1": "26-135", "qual2": ""}
    assert parse.description(row, "2026", {}) == "PUBLIC ACT 26-135"


def test_the_action_hash_is_the_same_for_the_same_row(snaps: dict[str, BillSnapshot]) -> None:
    # Rule 8: date, chamber and text; parsing the files again gives the same hashes.
    again = {s.identifier: s for s in parse.snapshots(recorded_files())}
    for ident in ("HB 5467", "SB 83"):
        first = [action_hash(a.acted_on, a.chamber_id, a.description) for a in snaps[ident].actions]
        second = [
            action_hash(a.acted_on, a.chamber_id, a.description) for a in again[ident].actions
        ]
        assert first == second


def test_sponsors_name_members_and_committees(snaps: dict[str, BillSnapshot]) -> None:
    hb = snaps["HB 5467"]
    first, second = hb.sponsors[0], hb.sponsors[1]
    assert (first.name_raw, first.kind, first.chamber_id) == ("Commerce Committee", "primary", None)
    assert (second.name_raw, second.kind, second.source_member_id, second.chamber_id) == (
        "Joseph Gresko",
        "cosponsor",
        "121",
        "ct-lower",
    )
    sb = snaps["SB 83"]
    # The four leaders introduced it: S11 and S25 are Senate districts, 001 and 009 House ones.
    primaries = [(s.name_raw, s.chamber_id) for s in sb.sponsors if s.kind == "primary"]
    assert primaries == [
        ("Martin Looney", "ct-upper"),
        ("Matthew Ritter", "ct-lower"),
        ("Bob Duff", "ct-upper"),
        ("Jason Rojas", "ct-lower"),
    ]
    assert all(s.name_raw != "GOV" for b in snaps.values() for s in b.sponsors)


def test_text_versions_come_from_the_tob_folders(snaps: dict[str, BillSnapshot]) -> None:
    hb = snaps["HB 5467"]
    assert [(v.source_version_key, v.version_label, v.url) for v in hb.versions] == [
        ("R00|", "R00", "ftp://ftp.cga.ct.gov/2026/tob/h/pdf/2026HB-05467-R00-HB.PDF"),
        ("R01|", "R01", "ftp://ftp.cga.ct.gov/2026/tob/h/pdf/2026HB-05467-R01-HB.PDF"),
    ]
    assert snaps["SB 83"].versions[0].url.endswith("/2026/tob/s/pdf/2026SB-00083-R00-SB.pdf")


def test_simple_resolutions_stay_in_one_chamber(snaps: dict[str, BillSnapshot]) -> None:
    assert snaps["SR 1"].simple_resolution and not snaps["SJ 11"].simple_resolution
    assert snaps["SJ 11"].classification == ("joint resolution",)


def test_a_file_that_changed_shape_stops_the_parse() -> None:
    with pytest.raises(ShapeChanged, match="act_desc"):
        parse.read_csv("bill_history.csv", b'"sess_year","bill_num","act_date"\r\n')


@pytest.mark.parametrize("name", sorted(p.name[:-3] for p in (FIXTURES / "votes").glob("*.gz")))
def test_every_recorded_roll_call_adds_up(name: str) -> None:
    """Section 6 vote sums: the casts by position equal the printed counts; Y is aye (rule 9)."""
    path = f"/2026/vote/{name[4].lower()}/pdf/{name}"
    vf = vote_file(path)
    assert vf is not None
    pdf = gzip.decompress((FIXTURES / "votes" / f"{name}.gz").read_bytes())
    snap = vote_snap(vf, parse_roll_call(pdf_text(pdf), vf))
    assert counts_match(snap) is True
    assert not snap.count_failed
    assert len(snap.casts) == (151 if vf.chamber_id == "ct-lower" else 36)
    assert {c.position for c in snap.casts} <= {"aye", "nay", "not_voting"}


def test_a_house_roll_call() -> None:
    name = "2026HV-00093-R00HB05467-HV.PDF"
    vf = vote_file(f"/2026/vote/h/pdf/{name}")
    assert vf is not None and vf.bill == BillId("HB", 5467) and vf.number == 93
    pdf = gzip.decompress((FIXTURES / "votes" / f"{name}.gz").read_bytes())
    snap = vote_snap(vf, parse_roll_call(pdf_text(pdf), vf))
    assert snap.source_key == f"2026/{name}"
    assert snap.voted_on == date(2026, 4, 23)
    assert snap.voted_at == datetime(2026, 4, 23, 12, 57, tzinfo=EASTERN)
    assert snap.motion == "House roll call 93: AS AMENDED"
    assert snap.reported_counts == {"aye": 143, "nay": 4, "not voting": 4}
    assert (snap.result, snap.threshold) == ("pass", "majority_voting")
    assert ("PISCOPO", "nay") in {(c.name_raw, c.position) for c in snap.casts}
    assert ("FISHBEIN", "not_voting") in {(c.name_raw, c.position) for c in snap.casts}


def test_a_senate_roll_call_drops_the_district_number() -> None:
    name = "2026SV-00001-R00SB00083-SV.PDF"
    vf = vote_file(f"/2026/vote/s/pdf/{name}")
    assert vf is not None
    pdf = gzip.decompress((FIXTURES / "votes" / f"{name}.gz").read_bytes())
    snap = vote_snap(vf, parse_roll_call(pdf_text(pdf), vf))
    assert snap.voted_at == datetime(2026, 2, 4, 14, 36, tzinfo=EASTERN)
    assert snap.result == "fail"  # 11 yeas, 19 necessary
    assert snap.casts[0].name_raw == "JOHN W. FONFARA"


def test_two_files_may_share_a_roll_call_number() -> None:
    a = vote_file("/2026/vote/h/pdf/2026HV-00003-R00SJ00011-HV.PDF")
    b = vote_file("/2026/vote/h/pdf/2026HV-00003-R00SJ00018-HV.PDF")
    assert a is not None and b is not None and a.number == b.number
    assert a.bill != b.bill and a.name != b.name  # the key is the file name


def test_casts_that_do_not_add_up_are_left_out() -> None:
    name = "2026SV-00411-R00HB05467-SV.PDF"
    vf = vote_file(f"/2026/vote/s/pdf/{name}")
    assert vf is not None
    pdf = gzip.decompress((FIXTURES / "votes" / f"{name}.gz").read_bytes())
    rc = parse_roll_call(pdf_text(pdf), vf)
    short = type(rc)(
        rc.number, rc.voted_on, rc.voted_at, rc.label, rc.counts, rc.casts[:-1]
    )  # one name lost
    snap = vote_snap(vf, short)
    assert snap.count_failed and snap.casts == ()
    assert counts_match(snap) is False


def test_a_pdf_for_another_bill_is_refused() -> None:
    vf = vote_file("/2026/vote/s/pdf/2026SV-00411-R00HB05001-SV.PDF")
    assert vf is not None
    pdf = gzip.decompress((FIXTURES / "votes" / "2026SV-00411-R00HB05467-SV.PDF.gz").read_bytes())
    with pytest.raises(ValueError, match="names HB-5467"):
        parse_roll_call(pdf_text(pdf), vf)
