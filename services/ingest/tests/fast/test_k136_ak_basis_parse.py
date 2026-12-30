"""K-136 Alaska BASIS parser tests on fixtures recorded once from the API (decision 0240).

The payloads are in tests/fixtures/ak_basis (see its README). No test calls the API (rule 14).
"""

from __future__ import annotations

import gzip
import json
from collections import Counter
from datetime import date
from pathlib import Path

import pytest
from kestrel_ingest.adapters.ak_basis import basis
from kestrel_ingest.adapters.ak_basis.basis import BasisError, ShapeChanged
from kestrel_ingest.adapters.ak_basis.parse import (
    AK,
    bill_parts,
    change_digests,
    legislature,
    listing,
    parse_bill,
    session_dates,
    tally,
)
from kestrel_ingest.adapters.ak_basis.sessions import child_identifier
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.normalize import normalize
from kestrel_ingest.pipeline.stage import bill_state

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ak_basis"
BILLS = ["HB1", "HB10", "HB57", "HB110", "HB1001", "HCR7", "HR1", "HSCR1", "SB183", "SB201"]
NOV26 = date(2026, 11, 26)


def body(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


def bill(name: str):  # type: ignore[no-untyped-def]
    return normalize(parse_bill(body(f"bill-{name}.json.gz"), 34))


def test_the_manifest_records_each_query_as_the_url_fragment() -> None:
    manifest = json.loads((FIXTURES / "manifest.json").read_text())
    assert manifest["bill-HB10.json.gz"] == (
        "https://www.akleg.gov/publicservice/basis/bills?session=34&json=true"
        "#Bills;bill=HB10,Actions,Votes,Sponsors,Versions;fulltext=urlonly"
    )
    assert manifest["changes-2026-08-01.json.gz"].endswith("#Actions;startdate=2026-08-01")
    assert manifest["sessions-34.json.gz"].endswith("/sessions?session=34&json=true")


def test_the_request_sends_the_version_and_one_query_header() -> None:
    sent: dict[str, object] = {}

    class Client:
        def get(self, url: str, **kw: object) -> Response:
            sent.update(url=url, **kw)
            return Response(url, 200, "application/json", b"{}")

    part = basis.request(Client(), "legislation", basis.bills_url(34), basis.bill_query("HB  10"))
    assert sent["headers"] == {
        "X-Alaska-Legislature-Basis-Version": "1.4",
        "X-Alaska-Legislature-Basis-Query": (
            "Bills;bill=HB10,Actions,Votes,Sponsors,Versions;fulltext=urlonly"
        ),
    }
    assert sent["url"] == "https://www.akleg.gov/publicservice/basis/bills?session=34&json=true"
    assert part.url.endswith("#Bills;bill=HB10,Actions,Votes,Sponsors,Versions;fulltext=urlonly")


def test_an_error_answer_raises_before_parsing() -> None:
    # Recorded: the sessions resource for the 35th Legislature, which does not exist yet. The
    # body is not valid JSON (a trailing comma), so the error is found before parsing.
    error = body("sessions-35-error.json.gz")
    with pytest.raises(json.JSONDecodeError):
        json.loads(error)
    with pytest.raises(BasisError, match="Invalid Session Number"):
        session_dates(error)
    with pytest.raises(ShapeChanged):
        basis.bills_of(b'{"Something":{}}')
    with pytest.raises(ShapeChanged):
        basis.bills_of(b'{"Basis":{"Bills":[{"Number":"HB 1"}]}}')


def test_bill_numbers() -> None:
    assert bill_parts("HB   1") == ("HB", 1)
    assert bill_parts("HB1001") == ("HB", 1001)
    assert bill_parts("HSCR 1") == ("HSCR", 1)
    assert bill_parts("SJR 10") == ("SJR", 10)
    with pytest.raises(ShapeChanged):
        bill_parts("XB 1")


def test_tallies() -> None:
    assert tally("PASSED Y23 N17") == {"yea": 23, "nay": 17, "excused": 0, "absent": 0}
    assert tally("PASSED Y20 N-") == {"yea": 20, "nay": 0, "excused": 0, "absent": 0}
    assert tally("PASSED Y19 N- E1") == {"yea": 19, "nay": 0, "excused": 1, "absent": 0}
    assert tally("CONCUR AM OF (S) Y39 A1") == {"yea": 39, "nay": 0, "excused": 0, "absent": 1}
    assert tally("FAILED CONCUR (S) AM N36 E4") == {"yea": 0, "nay": 36, "excused": 4, "absent": 0}
    assert tally("CC REPORT ADOPTED Y17 N3 CCS HB 53") == {
        "yea": 17,
        "nay": 3,
        "excused": 0,
        "absent": 0,
    }
    assert tally("AM NO 1 ADOPTED UC") is None
    assert tally("FN1: ZERO(CED)") is None
    assert tally("READ THE THIRD TIME SCS HB 10(FIN)") is None


def test_legislature_by_day() -> None:
    assert legislature(date(2025, 1, 21)) == 34
    assert legislature(NOV26) == 34
    assert legislature(date(2027, 1, 1)) == 35
    assert legislature(date(2011, 3, 1)) == 27  # as the sessions resource names 2011


def test_session_dates() -> None:
    dates = session_dates(body("sessions-34.json.gz"))
    assert dates == [
        ("1st Regular Session", date(2025, 1, 21), date(2025, 5, 20)),
        ("1st Special Session", date(2025, 8, 2), date(2025, 8, 31)),
        ("2nd Regular Session", date(2026, 1, 20), date(2026, 5, 20)),
        ("2nd Special Session", date(2026, 5, 21), date(2026, 6, 19)),
        ("3rd Special Session", date(2026, 6, 20), date(2026, 7, 16)),
        ("4th Special Session", date(2026, 7, 27), date(2026, 8, 25)),
    ]
    assert child_identifier(34, "2nd Regular Session") == ("34-2nd-regular", "regular")
    assert child_identifier(34, "1st Special Session") == ("34-1st-special", "special")


def test_listing_and_change_list() -> None:
    bills = listing(body("listing-34.json.gz"))
    assert len(bills) == 857
    assert {"HB 1001", "HSCR 1", "SSCR 1", "HR 1"} <= set(bills)
    feed = change_digests(body("changes-2026-08-01.json.gz"))
    assert len(feed) == 72
    assert len(feed["HB 10"]) == 2  # transmitted to the governor, vetoed
    assert all(len(set(d)) == len(d) for d in feed.values())


def test_hb10_snapshot() -> None:
    s = bill("HB10")
    assert (s.jurisdiction_id, s.session_identifier, s.source_key) == (AK, "34", "34/HB 10")
    assert (s.bill_type, s.base_number, s.identifier) == ("HB", 10, "HB 10")
    assert s.origin_chamber_id == "ak-lower"
    assert s.title == "ADD FACULTY MEMBER UNIV BOARD OF REGENTS"
    assert s.description == (
        "An Act relating to the Board of Regents of the University of Alaska; and providing for"
        " an effective date."
    )
    assert s.introduced_on == date(2025, 1, 22)
    first, last = s.actions[0], s.actions[-1]
    assert (first.acted_on, first.description, first.classification) == (
        date(2025, 1, 22),
        "PREFILE RELEASED 1/10/25",
        ("filing",),
    )
    assert (last.acted_on, last.description, last.actor, last.classification) == (
        date(2026, 9, 30),
        "VETOED BY GOVERNOR 8/31/26",
        "executive",
        ("executive-veto",),
    )
    report = next(a for a in s.actions if a.description == "STA RPT 3DP 3NR")
    assert (report.classification, report.committee_ref) == (("committee-passage",), "STA")
    referral = next(a for a in s.actions if a.description == "STA, FIN")
    assert referral.classification == ("referral-committee",)
    assert [v.source_key for v in s.votes] == [
        "34/H0235",
        "34/H0240",
        "34/H0241",
        "34/S0397",
        "34/H0739",
        "34/H0740",
    ]  # by date, then key
    passage = next(v for v in s.votes if v.source_key == "34/H0240")
    assert passage.day_seq == 240
    assert (passage.voted_on, passage.motion, passage.motion_kind, passage.threshold) == (
        date(2025, 5, 7),
        "Third Reading: Final Passage",
        "passage",
        "majority_elected",
    )
    assert passage.result == "pass"
    assert passage.reported_counts == {"yea": 23, "nay": 17, "excused": 0, "absent": 0}
    assert len(passage.casts) == 40
    allard = next(c for c in passage.casts if c.name_raw == "Allard")
    assert allard.source_member_id == "ALR"
    senate = next(v for v in s.votes if v.source_key == "34/S0397")
    assert (senate.chamber_id, senate.motion_kind, len(senate.casts)) == ("ak-upper", "passage", 20)
    effective = next(v for v in s.votes if v.source_key == "34/H0241")
    assert effective.threshold == "two_thirds_elected"
    primary = [x for x in s.sponsors if x.kind == "primary"]
    assert [(x.name_raw, x.source_member_id, x.chamber_id) for x in primary] == [
        ("Carrick", "CAI", "ak-lower")
    ]
    assert [v.version_label for v in s.versions][:3] == [
        "HB 10",
        "HB 10 am(efd add)",
        "SCS HB 10(FIN)",
    ]
    assert s.versions[0].url == "https://www.akleg.gov/basis/Bill/Text/34?Hsid=HB0010A"
    assert all("/PDF/" not in v.url for v in s.versions)  # robots.txt disallows /PDF/


def test_stages_follow_the_record() -> None:
    stages = {name: bill_state(bill(name), NOV26).stage for name in BILLS}
    assert stages == {
        "HB1": "enacted",  # law without the governor's signature, chapter 6 SLA 26
        "HB10": "vetoed",
        "HB57": "enacted",  # veto overridden, then chapter 5 SLA 25
        "HB110": "enacted",  # failed passage, rescinded, passed: never dead
        "HB1001": "in_committee",
        "HCR7": "introduced",  # its one floor vote failed; filed when the Legislature ended
        "HR1": "passed_origin",  # a simple resolution stops at its own chamber
        "HSCR1": "in_committee",
        "SB183": "enacted",
        "SB201": "in_committee",  # withdrawn by its sponsor
    }


def test_session_law_and_effective_date() -> None:
    assert bill("HB1").session_law_cite == "Chapter 6 SLA 26"
    assert bill("HB1").effective_on == date(2026, 8, 28)
    assert bill("SB183").session_law_cite == "Chapter 1 FSSLA 25"
    assert bill("HB57").session_law_cite == "Chapter 5 SLA 25"


def test_every_matched_roll_call_adds_up() -> None:
    """Vote sums (AGENTS.md section 6): casts by position equal the tally the action line
    prints, for every roll call that has counts."""
    matched = 0
    for name in BILLS:
        for v in bill(name).votes:
            assert counts_match(v) in (True, None), (name, v.source_key)
            if v.reported_counts:
                matched += 1
                assert counts_match(v) is True
            assert {c.position for c in v.casts} <= {"aye", "nay", "excused", "absent"}
            assert len(v.casts) == (40 if v.chamber_id == "ak-lower" else 20)
    assert matched >= 40


def test_a_joint_override_keeps_no_counts() -> None:
    """The override is one joint-session line (Y46 N14) for two chamber roll calls."""
    votes = {v.source_key: v for v in bill("HB57").votes}
    for key in ("34/H0368", "34/S0170"):
        assert votes[key].motion_kind == "override"
        assert votes[key].reported_counts == {} and votes[key].result is None
    house = Counter(c.position for c in votes["34/H0368"].casts)
    senate = Counter(c.position for c in votes["34/S0170"].casts)
    assert house["aye"] + senate["aye"] == 46 and house["nay"] + senate["nay"] == 14


def test_a_snapshot_is_stable() -> None:
    """Two parses of one payload are equal, so an unchanged bill hashes the same (rule 4)."""
    for name in BILLS:
        assert bill(name) == bill(name)
