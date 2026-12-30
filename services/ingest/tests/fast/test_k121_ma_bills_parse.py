"""K-121 Massachusetts bill actions: the parsers, on fixtures recorded once from malegislature.gov
(rule 14) with `python -m kestrel_ingest.adapters.ma_malegislature.record_bills
tests/fixtures/ma_malegislature_bills 194 --bills H4038 H4585 H4248 H2465 H5668 H5296 S1436
S2110 SD1 --hearings 5818 5820 5793 5825` on 2026-11-27.

The General Court's formal sessions ended on July 31, 2026, so the calendars are the last ones
of the formal session (House July 29, Senate July 30), and the hearings are the informal
session's.
"""

from __future__ import annotations

import gzip
import json
from collections import Counter
from datetime import date
from pathlib import Path

import pytest
from kestrel_ingest.adapters.ma_malegislature import bills as B
from kestrel_ingest.fast.agenda import HotBills, Rotation, Tier, budgeted
from kestrel_ingest.pipeline import stage
from kestrel_ingest.pipeline.normalize import content_hash, normalize
from kestrel_ingest.snapshot import BillSnapshot

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ma_malegislature_bills" / "194"
BILLS = ["H2465", "H4038", "H4248", "H4585", "H5296", "H5668", "S1436", "S2110", "SD1"]


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


def listed() -> dict[str, dict[str, object]]:
    return B.parse_documents(fixture("documents.json.gz"))


def snap(key: str, *, from_list: bool = False) -> BillSnapshot:
    entry = listed()[key] if from_list else B.parse_document(fixture(f"document-{key}.json.gz"))
    doc = B.document_of(entry)
    assert doc is not None
    return B.snapshot(194, "194th", doc, B.parse_history(fixture(f"history-{key}.json.gz")))


def test_the_list_holds_every_recorded_bill() -> None:
    assert sorted(listed()) == BILLS


@pytest.mark.parametrize("key", BILLS)
def test_the_list_and_the_document_page_give_one_snapshot(key: str) -> None:
    """The backfill builds a bill from its list entry, a live read from its page: same hash."""
    assert content_hash(normalize(snap(key, from_list=True))) == content_hash(normalize(snap(key)))


def test_a_signed_bill() -> None:
    s = snap("H4585")
    assert (s.source, s.source_key) == ("ma-malegislature-bills", "194/H4585")
    assert s.identifier == "H 4585"
    assert (s.bill_type, s.base_number, s.origin_chamber_id) == ("H", 4585, "ma-lower")
    assert s.session_identifier == "194th" and s.votes == ()
    assert [(a.acted_on, a.chamber_id, a.actor) for a in s.actions[:3]] == [
        (date(2025, 10, 2), "ma-lower", "chamber"),
        (date(2025, 10, 6), "ma-upper", "chamber"),
        (date(2026, 1, 16), "ma-joint", "other"),
    ]
    last = s.actions[-1]
    assert last.chamber_id is None and last.actor == "executive"
    assert last.description == "Signed by the Governor, Chapter 257 of the Acts of 2026"
    assert last.classification == ("executive-signature",)
    assert s.introduced_on == date(2025, 10, 2)
    # The version is the page's 'Download PDF' link, the URL Open States stores.
    [v] = s.versions
    assert v.url == "https://malegislature.gov/Bills/194/H4585.pdf"
    assert stage.final_stage(s.origin_chamber_id, s.actions) == "enacted"


def test_action_text_is_the_bill_pages_text() -> None:
    """The API's markup is dropped as the bill page drops it, so the rule 8 hash matches the
    Open States copy (checked against the page's history table when the fixtures were taken)."""
    [line] = [a for a in snap("H4585").actions if a.description.startswith("Hearing rescheduled")]
    assert line.description == (
        "Hearing rescheduled to 01/27/2026 from 01:00 PM-02:25 PM in A-1 and Virtual"
        " Hearing updated to New End Time"
    )
    assert B.action_text("a &amp; b<br>  <b>c</b>d ") == "a & b cd"


def test_the_stage_follows_the_actions() -> None:
    passed = snap("H2465")  # read second in the House, on the July 29 calendar
    assert stage.final_stage(passed.origin_chamber_id, passed.actions) == "passed_committee"
    referred = snap("H4038")
    assert stage.final_stage(referred.origin_chamber_id, referred.actions) == "in_committee"
    senate = snap("S1436")
    assert senate.origin_chamber_id == "ma-upper"
    assert stage.final_stage(senate.origin_chamber_id, senate.actions) == "passed_committee"


@pytest.mark.parametrize(
    ("text", "classes"),
    [
        ("Read third and passed to be engrossed", ("passage", "reading-3")),
        ("Read second and ordered to a third reading", ("reading-2",)),
        ("Read; and placed in the Orders of the Day for the next session", ("reading-1",)),
        ("Referred to the committee on Revenue", ("referral-committee",)),
        (
            "Bill reported favorably by committee and referred to the committee on House"
            " Steering, Policy and Scheduling",
            ("committee-passage-favorable", "referral-committee"),
        ),
        ("Enacted and laid before the Governor", ("executive-receipt",)),
        ("Signed by the Governor, Chapter 257 of the Acts of 2026", ("executive-signature",)),
        ("Vetoed by the Governor", ("executive-veto",)),
        ("Veto overridden", ("veto-override-passage",)),
        ("Senate concurred", ()),
        ("Enacted", ()),
        ("Hearing scheduled for 11/12/2025 from 11:00 AM-05:00 PM in Gardner Auditorium", ()),
    ],
)
def test_action_classes(text: str, classes: tuple[str, ...]) -> None:
    assert B.classify(text) == classes


def test_a_joint_line_moves_no_stage() -> None:
    joint = [a for a in snap("H5668").actions if a.chamber_id == "ma-joint"]
    assert joint and all(a.classification == () for a in joint)


def test_sponsors_by_member_code() -> None:
    s = snap("H2465")
    assert [(x.kind, x.name_raw, x.source_member_id, x.ordinal) for x in s.sponsors] == [
        ("primary", "Sally P. Kerans", "SPK1", 1),
        ("cosponsor", "Richard G. Wells, Jr.", "RGW1", 2),
        ("cosponsor", "Marcus S. Vaughn", "MSV1", 3),
        ("cosponsor", "Daniel Cahill", "DFC1", 4),
    ]
    assert [x.added_on for x in s.sponsors] == sorted(x.added_on for x in s.sponsors if x.added_on)


def test_a_docket_has_no_version() -> None:
    s = snap("SD1")
    assert (s.bill_type, s.base_number, s.identifier, s.versions) == ("SD", 1, "SD 1", ())


def test_keys_and_types() -> None:
    assert B.split_key("H4038") == ("H", 4038)
    assert B.split_key("sd12") == ("SD", 12)
    assert B.split_key("HB1") is None and B.split_key("HC2") is None
    book_only: dict[str, object] = {"BillNumber": None, "DocketNumber": "HD903", "Title": "x"}
    book_only["IsDocketBookOnly"] = True
    assert B.document_of(book_only) is None


def test_the_rule_8_keys_count_repeats() -> None:
    s = snap("H4585")  # three House lines on April 2, 2026
    keys = B.keyed(s.actions)
    assert sum(keys.values()) == len(s.actions)
    assert max(occ for _, occ in keys) == 1  # three different lines that day
    twice = (s.actions[4], s.actions[4])
    assert sorted(occ for _, occ in B.keyed(twice)) == [1, 2]


def test_the_calendars() -> None:
    house = B.parse_calendar(fixture("calendar-House.html.gz"))
    senate = B.parse_calendar(fixture("calendar-Senate.html.gz"))
    assert house.on == date(2026, 7, 29) and senate.on == date(2026, 7, 30)
    assert {"H2465", "H4248", "S2110"} <= house.bills
    assert {"H4585", "S1436"} <= senate.bills
    assert len(house.bills) == 324 and len(senate.bills) == 134


def test_hearings() -> None:
    ids = B.parse_hearing_ids(fixture("hearings.json.gz"))
    assert len(ids) == 4302 and {5818, 5820, 5793, 5825} <= set(ids)
    h = B.parse_hearing(fixture("hearing-5818.json.gz"), 194)
    assert (h.on, h.status, h.bills) == (date(2026, 12, 7), "Confirmed", frozenset({"H5668"}))
    assert B.parse_hearing(fixture("hearing-5820.json.gz"), 194).bills == {"H5296"}
    assert B.parse_hearing(fixture("hearing-5793.json.gz"), 194).bills == frozenset()
    # A hearing of another court names none of this court's bills.
    assert B.parse_hearing(fixture("hearing-5818.json.gz"), 195).bills == frozenset()


def test_sittings() -> None:
    days = B.parse_sittings(fixture("sessions.json.gz"))
    assert "2026-07-29" in days["House"] and "2026-07-30" in days["Senate"]
    assert days["House"] == sorted(days["House"])


def test_a_changed_shape_stops_the_parser() -> None:
    with pytest.raises(B.ShapeChanged):
        B.parse_history(json.dumps([{"Date": "2026-01-01", "Action": "x"}]).encode())
    with pytest.raises(B.ShapeChanged):
        moon = [{"Date": "2026-01-01", "Branch": "Moon", "Action": "x"}]
        B.parse_history(json.dumps(moon).encode())
    with pytest.raises(B.ShapeChanged):
        B.parse_documents(b'{"not": "a list"}')
    with pytest.raises(B.ShapeChanged):
        B.parse_hearing_ids(b"<html>")


def test_list_digests_follow_title_and_sponsors() -> None:
    entry = dict(listed()["H4038"])
    before = B.entry_digest(entry)
    assert B.entry_digest(dict(entry)) == before
    entry["Title"] = "An Act relative to something else"
    assert B.entry_digest(entry) != before


# --- the shared calendar-and-agenda helper -------------------------------------------------------


def test_hot_bills_keep_each_bill_once() -> None:
    hot = HotBills()
    hot.add("calendar", ["H2", "H1"])
    hot.add("agenda", ["H1", "H3"])
    assert hot.keys == ["H1", "H2", "H3"] and "H3" in hot and len(hot) == 3
    assert hot.reasons == Counter({"calendar": 2, "agenda": 2})


def test_a_rotation_picks_up_where_it_stopped() -> None:
    r = Rotation(["a", "b", "c", "d"], 3)
    got = [k for _, k in budgeted([Tier("t", r, 2)], clock=lambda: 0.0, deadline=1.0)]
    assert got == ["d", "a"] and r.next_offset == 1


def test_the_budget_stops_only_budgeted_tiers() -> None:
    ticks = iter(range(100))
    counts: Counter[str] = Counter()
    tiers = [
        Tier("hot", ["h1", "h2"], 10, budgeted=False),
        Tier("active", Rotation(["a1", "a2", "a3"]), 10),
    ]
    got = list(budgeted(tiers, clock=lambda: float(next(ticks)), deadline=1.5, counts=counts))
    assert got == [("hot", "h1"), ("hot", "h2"), ("active", "a1"), ("active", "a2")]
    assert counts == Counter({"read_hot": 2, "read_active": 2})
