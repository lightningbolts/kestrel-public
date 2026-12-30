"""K-123: parsing the Kansas Legislature's REST API (decision 0166).

Every payload here was recorded once from `kslegislature.gov/api/v1/` (tests/fixtures/
ks_kslegislature/README.md). No test calls the API (rule 14).
"""

from __future__ import annotations

import gzip
import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from kestrel_ingest.adapters.ks_kslegislature import parse
from kestrel_ingest.adapters.ks_kslegislature.record import fixture_name, vote_fixture
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.stage import bill_state

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ks_kslegislature"
B = "b2025_26"
SB430_VOTES = {
    "b2025_26/year2/senate/legislative_days/day027_20260218/vote_records/vote_101_SB430.odt": (
        date(2026, 2, 18),
        "ks-upper",
        "Emergency Final Action - Passed as amended",
        {"yea": 40, "nay": 0, "present": 0, "absent": 0, "not_voting": 0},
    ),
    "b2025_26/year2/house/legislative_days/day041_20260312/vote_records/0243_SB430.odt": (
        date(2026, 3, 12),
        "ks-lower",
        "Final Action - Passed as amended",
        {"yea": 101, "nay": 18, "present": 0, "absent": 5, "not_voting": 0},
    ),
    "b2025_26/year2/house/legislative_days/day054_20260410/vote_records/0437_SB430.odt": (
        date(2026, 4, 10),
        "ks-lower",
        "Conference Committee Report was adopted",
        {"yea": 78, "nay": 44, "present": 0, "absent": 3, "not_voting": 0},
    ),
    "b2025_26/year2/senate/legislative_days/day054_20260410/vote_records/vote_402_SB430.odt": (
        date(2026, 4, 10),
        "ks-upper",
        "Conference Committee Report was adopted",
        {"yea": 38, "nay": 0, "present": 1, "absent": 1, "not_voting": 0},
    ),
}


def read(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


def bill(billno: str) -> dict[str, object]:
    return parse.parse_bill_detail(read(fixture_name("bill", billno)))


def all_rows() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    offset = 0
    while True:
        page, count, more = parse.parse_bill_page(read(fixture_name("bills", offset)))
        rows.extend(page)
        if not more:
            assert len(rows) == count
            return rows
        offset += parse.BILLS_PAGE


def test_a_bill_parses_into_its_snapshot() -> None:
    snap = parse.bill_snapshot(bill("SB430"), B)
    assert (snap.source, snap.source_key) == ("ks-kslegislature", "b2025_26/SB430")
    assert (snap.jurisdiction_id, snap.session_identifier) == (parse.KS, "2025-2026")
    assert (snap.bill_type, snap.base_number, snap.identifier) == ("SB", 430, "SB 430")
    assert snap.origin_chamber_id == "ks-upper"
    assert snap.title.startswith("Adding mitragynine to schedule I")
    assert snap.description and snap.description.startswith("AN ACT concerning crimes")
    assert snap.introduced_on == date(2026, 1, 30)
    assert len(snap.actions) == 26
    first, last = snap.actions[0], snap.actions[-1]
    assert (first.acted_on, first.chamber_id, first.description) == (
        date(2026, 1, 30),
        "ks-upper",
        "Introduced",
    )
    assert first.classification == ("introduction",)
    assert last.description == "Approved by Governor on Monday, April 27, 2026"
    assert (last.actor, last.classification) == ("executive", ("executive-signature",))
    referral = snap.actions[1]
    assert referral.description == "Referred to Senate Committee on Public Health and Welfare"
    assert referral.committee_ref == "Committee on Public Health and Welfare"
    assert referral.classification == ("referral-committee",)
    passage = [a for a in snap.actions if "passage" in a.classification]
    assert [(a.acted_on, a.chamber_id) for a in passage] == [
        (date(2026, 2, 18), "ks-upper"),
        (date(2026, 3, 12), "ks-lower"),
    ]
    assert [s.name_raw for s in snap.sponsors] == ["Senate Committee on Public Health and Welfare"]
    assert snap.versions[0].version_label == "Enrolled"
    assert snap.versions[0].url.startswith("https://kslegislature.gov/bills/download/?apn=")
    assert bill_state(snap, date(2026, 11, 26)).stage == "enacted"


def test_an_action_is_dated_by_its_legislative_day_not_its_entry_time() -> None:
    # HB 2767 died on the calendar at sine die, April 10; the clerk entered it on May 5.
    row = bill("HB2767")
    died = next(h for h in row["HISTORY"] if h["action_code"] == "dead_cal_201")  # type: ignore[index, union-attr]
    assert died["occurred_datetime"].startswith("2026-05-05")
    snap = parse.bill_snapshot(row, B)
    action = next(a for a in snap.actions if a.description == "Died on Calendar")
    assert action.acted_on == date(2026, 4, 10)
    assert action.classification == ("failure",)
    assert bill_state(snap, date(2026, 5, 5)).stage == "dead"


def test_every_recorded_bill_parses() -> None:
    rows = all_rows()
    snaps = [parse.bill_snapshot(r, B) for r in rows]
    assert len(snaps) == 1483
    assert len({s.source_key for s in snaps}) == 1483
    assert all(s.actions for s in snaps)
    assert {s.bill_type for s in snaps} == {"HB", "SB", "HR", "SR", "HCR", "SCR"}
    assert all(s.simple_resolution == (s.bill_type in ("HR", "SR")) for s in snaps)


def test_a_page_row_and_its_detail_are_the_same_bill() -> None:
    by_no = {str(r["BILLNO"]): r for r in all_rows()}
    for billno in ("SB430", "HB2767", "HB2762", "HB2760"):
        assert parse.bill_snapshot(by_no[billno], B) == parse.bill_snapshot(bill(billno), B)


def test_roll_calls_add_up_and_carry_kansas_time() -> None:
    for apn, (on, chamber, motion, counts) in SB430_VOTES.items():
        billno, vote = parse.vote_snap(read(vote_fixture(apn)), {"rep_anderson_avery_1": "p1"})
        assert billno == "SB430"
        assert vote.source_key == f"ks-kslegislature:{apn}"
        assert (vote.voted_on, vote.chamber_id, vote.motion) == (on, chamber, motion)
        assert vote.reported_counts == counts
        assert counts_match(vote) is True  # casts by position equal the reported counts
        assert len(vote.casts) == sum(counts.values())
        assert vote.result == "pass"
        assert vote.voted_at is not None and vote.voted_at.date() == on
    _, house = parse.vote_snap(
        read(vote_fixture(next(k for k in SB430_VOTES if "0437" in k))),
        {"rep_anderson_avery_1": "p1"},
    )
    # The journal stamp 22:04:58 is Central daylight time, in the House's late evening file.
    assert house.voted_at is not None and house.voted_at.utcoffset() == timedelta(hours=-5)
    assert house.voted_at.hour == 22
    assert house.motion_kind == "concurrence" and house.threshold == "majority_elected"
    anderson = next(c for c in house.casts if c.source_member_id == "rep_anderson_avery_1")
    assert (anderson.name_raw, anderson.position, anderson.person_id) == (
        "Avery Anderson",
        "aye",
        "p1",
    )


def test_the_change_lists_parse_newest_first() -> None:
    events = parse.parse_events(read(fixture_name("events", 0)))
    assert (events.count, events.more, len(events.entries)) == (15321, True, 100)
    assert [(e.stamp, e.bills) for e in events.entries[:3]] == [
        ("2026-05-05T10:58:06", ("HB2767",)),
        ("2026-05-05T10:58:02", ("HB2762",)),
        ("2026-05-05T10:57:58", ("HB2760",)),
    ]
    assert events.entries == sorted(events.entries, key=lambda e: e.stamp, reverse=True)
    votes = parse.parse_votes(read(fixture_name("votes", 0)))
    assert votes.entries[0].key in SB430_VOTES and votes.entries[0].bills == ("SB430",)
    # Seven Senate confirmations of appointments are roll calls on no measure.
    appointments = parse.parse_votes(read(fixture_name("votes", 200)))
    assert sum(1 for e in appointments.entries if not e.bills) == 7


def test_a_changed_shape_stops_the_parser() -> None:
    row = dict(bill("SB430"))
    del row["HISTORY"]
    with pytest.raises(parse.ShapeError):
        parse.bill_snapshot(row, B)
    bad_chamber = dict(bill("SB430"))
    bad_chamber["HISTORY"] = [{**bad_chamber["HISTORY"][0], "chamber": "Joint"}]  # type: ignore[index]
    with pytest.raises(parse.ShapeError):
        parse.bill_snapshot(bad_chamber, B)
    with pytest.raises(parse.ShapeError):
        parse.parse_events(json.dumps({"count": 1, "results": [{"status": "x"}]}).encode())
    with pytest.raises(parse.ShapeError):
        parse.parse_events(b"<html>maintenance</html>")
    vote = json.loads(read(vote_fixture(next(iter(SB430_VOTES)))))
    vote["members"]["excused_late"] = []
    with pytest.raises(parse.ShapeError):
        parse.vote_snap(json.dumps(vote).encode(), {})


def test_urls_bienniums_and_stamps() -> None:
    assert parse.biennium_of(date(2026, 11, 26)) == "b2025_26"
    assert parse.biennium_of(date(2027, 1, 11)) == "b2027_28"
    assert parse.session_identifier("b2027_28") == "2027-2028"
    assert parse.active_biennium(read(fixture_name("biennia"))) == "b2025_26"
    assert parse.bill_url(B, "HB2001") == (
        "https://kslegislature.gov/api/v1/bill_status/HB2001/?biennium=b2025_26"
    )
    assert parse.events_url(B, 100) == (
        "https://kslegislature.gov/api/v1/events/?biennium=b2025_26&limit=100&offset=100"
    )
    assert parse.split_billno("SCR1601") == ("SCR", 1601)
    assert parse.local_stamp("2026-04-10T22:04:58Z") == "2026-04-10T22:04:58"
    assert parse.local_stamp("2026-05-05T10:58:06+00:00") == "2026-05-05T10:58:06"
    assert parse.member_kpid(
        "https://kslegislature.gov/b2025_26/members/rep_anderson_avery_1/"
    ) == ("rep_anderson_avery_1")
    assert parse.member_kpid("https://example.org/members/rep_x_1/") is None


@pytest.mark.parametrize(
    ("code", "status", "expected"),
    [
        ("intro_ibc_156", "Prefiled for Introduction", ("filing",)),
        ("intro_ires_251", "Adopted without roll call", ("introduction", "passage")),
        ("ref_rbc_235", "Referred to Committee of the Whole", ("referral",)),
        (
            "cr_rsc_273",
            "Committee Report recommending the bill be not passed",
            ("committee-passage-unfavorable",),
        ),
        ("cow_jcow_191", "Committee of the Whole - Be passed as amended", ("reading-2",)),
        ("cow_jcow_726", "Amendment was adopted", ("amendment-passage",)),
        ("fa_fabc_341", "Final Action - Passed as amended", ("reading-3", "passage")),
        ("fa_fabc_104", "Final Action - Not passed", ("reading-3", "failure")),
        ("fa_fabc_912", "fa_fabc_912", ()),
        ("ccac_ccr_863", "Motion to not adopt passed (Bill is killed)", ("failure",)),
        ("gov_mg_154", "Vetoed by Governor", ("executive-veto",)),
        ("gov_avm_885", "Motion to override veto prevailed", ("veto-override-passage",)),
        ("dead_com_301", "Died in Committee", ("failure",)),
        ("mot_rcon_302", "Motion to Reconsider Adopted", ("reconsideration",)),
        ("misc_he_200", "Hearing: Wednesday, March 4, 2026", ()),
    ],
)
def test_action_codes_classify(code: str, status: str, expected: tuple[str, ...]) -> None:
    assert parse.classify(code, status) == expected


# --- K-264 ---

VETO_394 = (
    "b2025_26/year2/senate/legislative_days/day054_20260410/vote_records/"
    "vote_394_Line Item Veto Override 88(m) .odt"
)


def test_a_roll_call_apn_with_spaces_is_percent_encoded() -> None:
    """Seven Senate line-item veto roll calls name files with spaces and parentheses. Sent raw,
    http.client refused the URL ('URL can't contain control characters'), so they were retried
    every run (K-264). The encoded URL was recorded once and answers the roll call."""
    url = parse.vote_url("b2025_26", VETO_394)
    assert " " not in url and "(" not in url
    assert url == (
        "https://kslegislature.gov/api/v1/votes/b2025_26/year2/senate/legislative_days/"
        "day054_20260410/vote_records/vote_394_Line%20Item%20Veto%20Override%2088%28m%29%20.odt/"
        "?biennium=b2025_26"
    )
    billno, vote = parse.vote_snap(read(vote_fixture(VETO_394)), {})
    assert billno == "HB2513"
    assert vote.reported_counts["yea"] == 27 and vote.reported_counts["nay"] == 12
    assert counts_match(vote) is True
