"""K-350: Missouri House and Senate journals parse into roll calls with members' names
(decision 0421).

The journals are recorded once in tests/fixtures/mo_legislature (README.md, "Journals"); no test
calls the live source (rule 14)."""

from __future__ import annotations

import gzip
from collections import Counter
from datetime import date
from pathlib import Path

import pytest
from kestrel_ingest.adapters.mo_legislature import endpoints as ep
from kestrel_ingest.adapters.mo_legislature.endpoints import LOWER, UPPER
from kestrel_ingest.adapters.mo_legislature.journals import (
    RollCall,
    _blocks,
    bills_named,
    parse_journal,
    parse_senate_list,
)
from kestrel_ingest.adapters.mo_legislature.parse import BillRef, ShapeChanged

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "mo_legislature"
HOUSE_46 = "house-journal-046"
SENATE_54 = "senate-journal-RDay5404221064-1119"
# reported_counts key -> cast position
POSITION = {
    "aye": "aye",
    "nay": "nay",
    "present": "present",
    "excused": "excused",
    "absent": "absent",
    "not voting": "not_voting",
}


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def by_key(roll_calls: list[RollCall]) -> dict[str, RollCall]:
    return {rc.source_key: rc for rc in roll_calls}


def assert_sums(rc: RollCall) -> None:
    """The vote-sum check (spec section 12): casts by position equal the printed counts."""
    assert not rc.count_failed, rc.source_key
    casts = Counter(c.position for c in rc.casts)
    assert dict(casts) == {POSITION[k]: n for k, n in rc.counts.items() if n}, rc.source_key


def test_urls() -> None:
    assert ep.house_journal_url(2026, 46) == (
        "https://documents.house.mo.gov/BillTracking/bills261/jrnpdf/jrn046.pdf"
    )
    assert ep.senate_journal_list_url(2026) == (
        "https://www.senate.mo.gov/journallist/?SelectedYear=2026"
    )


def test_a_house_journal_parses_into_casts_that_add_up() -> None:
    day, roll_calls = parse_journal(fixture(HOUSE_46), LOWER)
    assert day == date(2026, 4, 2)
    # 28 floor roll calls; the 39 committee reports ("Ayes (8): ...") are not floor votes.
    assert len(roll_calls) == 28
    assert [rc.day_seq for rc in roll_calls] == list(range(1, 29))
    for rc in roll_calls:
        assert_sums(rc)
    hb1740 = by_key(roll_calls)["mo-journal/H/20260402/HB1740/1"]
    # The House XML: "Third Read and Passed (H)", TotalYes 141, TotalNo 5, TotalPresent 1,
    # journal page 1562 (the names run onto page 1563, past its running head).
    assert hb1740.bill == BillRef("HB", 1740)
    assert hb1740.counts == {"aye": 141, "nay": 5, "present": 1, "excused": 11}
    assert hb1740.motion.startswith("On motion of Representative Griffith, HB 1740 was read")
    names = {c.name_raw: c.position for c in hb1740.casts}
    assert names["Allen"] == "aye"
    assert names["Mr. Speaker"] == "aye"
    # A shared family name carries the district, stored in parentheses for the matcher.
    assert names["Jones (12)"] == "aye" and names["Jones (88)"] == "aye"
    assert "Jones 12" not in names
    assert names["Fountain Henderson"] == "aye"  # a two-word family name stays whole
    assert len(hb1740.casts) == 158  # vacancies are seats, not casts


def test_house_roll_calls_find_their_bill() -> None:
    _, roll_calls = parse_journal(fixture(HOUSE_46), LOWER)
    keys = by_key(roll_calls)
    # The journal's own approval is on no bill.
    journal = roll_calls[0]
    assert journal.bill is None and "Journal" in journal.motion
    assert journal.source_key == "mo-journal/H/20260402/none/0"
    # A combined bill is its first number; two roll calls on one bill are numbered in order.
    assert keys["mo-journal/H/20260402/HB1768/1"].counts["aye"] == 110
    assert keys["mo-journal/H/20260402/HB2641/1"].motion.endswith(
        "was adopted by the following vote:"
    )
    assert "finally passed" in keys["mo-journal/H/20260402/HB2641/2"].motion
    # "Which motion was defeated" names no bill: it is on the bill taken up before it.
    assert keys["mo-journal/H/20260402/HB3239/1"].counts == {
        "aye": 55,
        "nay": 95,
        "present": 0,
        "excused": 8,
    }


def test_a_senate_journal_parses_into_casts_that_add_up() -> None:
    day, roll_calls = parse_journal(fixture(SENATE_54), UPPER)
    assert day == date(2026, 4, 22)
    assert len(roll_calls) == 14
    for rc in roll_calls:
        assert_sums(rc)
    keys = by_key(roll_calls)
    # The House XML for HB 2002: "Third Read and Passed (S)", 21 yeas, 11 nays, journal page 1094.
    hb2002 = keys["mo-journal/S/20260422/HB2002/2"]
    assert hb2002.counts == {"aye": 21, "nay": 11, "absent": 0, "excused": 2}
    assert "SS for SCS for HCS for HB 2002 was read the 3rd time" in hb2002.motion
    names = {c.name_raw: c.position for c in hb2002.casts}
    assert names["Brown (16)"] == "aye" and names["Brown (26)"] == "aye"
    assert names["O'Laughlin"] == "aye"
    assert names["Moon"] == "nay"
    assert names["Cierpiot"] == "excused"  # absent with leave
    # An amendment's roll call names no bill: it is on the bill under debate.
    sa2 = keys["mo-journal/S/20260422/HB2002/1"]
    assert sa2.motion == "SA 2 failed of adoption by the following vote:"
    assert sa2.counts == {"aye": 10, "nay": 20, "absent": 2, "excused": 2}
    # "Excused from voting—Senator Fitzwater —1" is a member not voting, after Vacancies.
    hb2007 = keys["mo-journal/S/20260422/HB2007/1"]
    assert hb2007.counts["not voting"] == 1
    assert {c.name_raw for c in hb2007.casts if c.position == "not_voting"} == {"Fitzwater"}


def test_names_that_do_not_add_up_keep_the_counts_and_no_casts() -> None:
    lines = [
        "AYES: 003  ",
        " ",
        "Allen  Amato  ",
        " ",
        "NOES: 001  ",
        " ",
        "Wolfin  ",
        " ",
        "VACANCIES: 000",
        " Speaker Patterson declared the bill passed.",
    ]
    blocks, end = _blocks(lines, 0, LOWER)
    assert [(label, count, len(names)) for label, count, names in blocks] == [
        ("ayes", 3, 2),
        ("noes", 1, 1),
        ("vacancies", 0, 0),
    ]
    assert lines[end].strip().startswith("Speaker Patterson")


def test_bills_named() -> None:
    assert bills_named("SS for SCS for HCS for HB 2002") == [BillRef("HB", 2002)]
    assert bills_named("HCS HBs 2658, 2147, 2472 & 2546") == [BillRef("HB", 2658)]
    assert bills_named("HOUSE COMMITTEE SUBSTITUTE FOR HOUSE BILL NO. 2007") == [
        BillRef("HB", 2007)
    ]
    assert bills_named("SENATE JOINT RESOLUTION NO. 4 and SCR 12") == [
        BillRef("SJR", 4),
        BillRef("SCR", 12),
    ]
    assert bills_named("Representative Jones (88) moved") == []


def test_the_senate_list_links_each_journal_once() -> None:
    paths = parse_senate_list(fixture("senate-journal-list"))
    assert "/26info/Journals/RDay5404221064-1119.pdf" in paths
    assert paths[-1] == "/26info/Journals/VDay0109161-2.pdf"  # the veto session's first day
    assert len(paths) == len(set(paths)) == 72


def test_a_year_not_convened_lists_no_journal() -> None:
    assert parse_senate_list(fixture("senate-journal-list-2027")) == []
    with pytest.raises(ShapeChanged):
        parse_senate_list(fixture("house-journal-074"))


def test_the_house_error_page_is_not_a_journal() -> None:
    with pytest.raises(ShapeChanged):
        parse_journal(fixture("house-journal-074"), LOWER)
