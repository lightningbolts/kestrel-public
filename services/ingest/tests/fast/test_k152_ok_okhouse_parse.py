"""K-152 Oklahoma House floor votes: the parsers, on fixtures recorded once (decision 0178).

The fixtures are in tests/fixtures/ok_okhouse (see its README). No test calls the site.
"""

from __future__ import annotations

import gzip
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from kestrel_ingest.adapters.ok_okhouse.live import legislature_years, printed_name, roll_file
from kestrel_ingest.adapters.ok_okhouse.parse import (
    ShapeChanged,
    measure_of,
    parse_roll_call,
    parse_vote_list,
    roll_call_url,
    vote_snap,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ok_okhouse"
CT = ZoneInfo("America/Chicago")


def vote_list() -> bytes:
    return gzip.decompress((FIXTURES / "showvotes-20261127.html.gz").read_bytes())


def roll_body(rcs: int) -> bytes:
    return gzip.decompress((FIXTURES / "60LEG" / f"{roll_file(rcs)}.gz").read_bytes())


def all_rolls() -> list[int]:
    return sorted(int(p.name[3:8]) for p in (FIXTURES / "60LEG").glob("OKH*.TXT.gz"))


def test_the_vote_list_names_the_year_the_legislature_and_each_roll_call() -> None:
    listed = parse_vote_list(vote_list())
    assert (listed.year, listed.legislature, listed.total) == (2026, 60, 948)
    assert [r.rcs for r in listed.rows] == [
        1971, 1970, 1969, 1968, 1967, 1966, 1965, 1964, 1963, 1962,
        1961, 1960, 1959, 1958, 1957, 1956, 1955, 1954, 1953, 1952,
    ]  # fmt: skip
    first = listed.rows[0]
    assert first.file == "OKH01971.TXT"
    assert first.voted_on == date(2026, 5, 14)
    assert (first.measure, first.author) == ("SB1589", "Hilbert")
    assert first.title == "Crimes and punishments; modifying scope of certain"
    assert first.action == "VETO OVERRIDE WITHOUT EMER. PASSED"
    assert (first.yeas, first.nays) == (68, 19)
    assert listed.rows[2].author == ""  # SB 893 prints no House author


def test_a_changed_list_page_stops_the_parser() -> None:
    with pytest.raises(ShapeChanged):
        parse_vote_list(vote_list().replace(b"House Floor Votes for", b"Floor Votes in"))
    with pytest.raises(ShapeChanged):
        parse_vote_list(vote_list().replace(b"openRadWindow(", b"openWindow(", 1))


def test_every_listed_roll_call_matches_its_list_row() -> None:
    for row in parse_vote_list(vote_list()).rows:
        roll = parse_roll_call(roll_body(row.rcs))
        assert roll.rcs == row.rcs and roll.measure == row.measure
        assert roll.voted_at.date() == row.voted_on
        assert (roll.counts["aye"], roll.counts["nay"]) == (row.yeas, row.nays)
        assert roll.motion == row.action


@pytest.mark.parametrize("rcs", all_rolls())
def test_casts_add_up_to_the_printed_counts(rcs: int) -> None:
    """The vote-sums rule: each position's names number what the file says, and every seat is
    a cast or a vacancy."""
    roll = parse_roll_call(roll_body(rcs))
    snap = vote_snap(roll, {})
    by_position: dict[str, int] = {}
    for cast in snap.casts:
        by_position[cast.position] = by_position.get(cast.position, 0) + 1
    assert {k: v for k, v in snap.reported_counts.items() if v} == by_position
    assert len(snap.casts) + roll.vacancies == 101
    assert all(c.position in ("aye", "nay", "excused", "not_voting") for c in snap.casts)


def test_one_roll_call_in_full() -> None:
    roll = parse_roll_call(roll_body(1971))
    assert roll.rcs == 1971 and roll.legislature == 60
    assert roll.session == "Second Regular Session" and not roll.special
    assert (roll.measure, roll.action, roll.outcome) == (
        "SB1589",
        "VETO OVERRIDE WITHOUT EMER.",
        "PASSED",
    )
    assert roll.voted_at == datetime(2026, 5, 14, 16, 20, tzinfo=CT)
    assert roll.counts == {"aye": 68, "nay": 19, "excused": 12, "not_voting": 0}
    assert roll.vacancies == 2
    names = dict(roll.casts)
    assert names["Crosswhite Hader"] == "nay"
    assert names["Caldwell (T)"] == "aye" and names["Caldwell (C)"] == "nay"
    assert names["Mr. Speaker"] == "aye"
    assert names["Waldron"] == "excused"
    snap = vote_snap(roll, {"Adams": "p-1"})
    assert snap.source_key == "ok-okhouse:60:1971"
    assert snap.chamber_id == "ok-lower" and snap.voted_on == date(2026, 5, 14)
    assert snap.motion == "VETO OVERRIDE WITHOUT EMER. PASSED"
    assert (snap.motion_kind, snap.threshold, snap.result, snap.direction) == (
        "override",
        "two_thirds_elected",
        "pass",
        1,
    )
    adams = next(c for c in snap.casts if c.name_raw == "Adams")
    assert adams.person_id == "p-1" and adams.source_member_id == "Adams"


def test_a_constitutional_privilege_is_stored_as_not_voting() -> None:
    roll = parse_roll_call(roll_body(600))
    assert roll.counts["not_voting"] == 1
    assert [n for n, p in roll.casts if p == "not_voting"] == ["Grego"]


@pytest.mark.parametrize(
    ("rcs", "motion", "kind", "threshold", "result"),
    [
        (1970, "FOURTH READING FAILED", "passage", "majority_elected", "fail"),
        (1966, "RECONSIDER MEASURE PASSED", "reconsider", "majority_elected", "pass"),
        (1962, "VETO OVERRIDE WITH EMER. PASSED", "override", "other", "pass"),
        (1954, "THIRD READING FAILED", "passage", "majority_elected", "fail"),
        (2, "ADOPT RESOLUTION PASSED", "passage", "majority_elected", "pass"),
    ],
)
def test_motions_and_thresholds(
    rcs: int, motion: str, kind: str, threshold: str, result: str
) -> None:
    snap = vote_snap(parse_roll_call(roll_body(rcs)), {})
    assert (snap.motion, snap.motion_kind, snap.threshold, snap.result) == (
        motion,
        kind,
        threshold,
        result,
    )


@pytest.mark.parametrize(("rcs", "action"), [(1, "TABLE AMENDMENT"), (450, "SUSPEND HOUSE RULES")])
def test_a_vote_on_no_measure_has_none(rcs: int, action: str) -> None:
    roll = parse_roll_call(roll_body(rcs))
    assert roll.measure is None and roll.action == action


def test_a_file_whose_names_do_not_add_up_is_refused() -> None:
    body = roll_body(1971).replace(b"Waldron", b"       ")
    with pytest.raises(ShapeChanged, match="excused"):
        parse_roll_call(body)
    with pytest.raises(ShapeChanged):
        parse_roll_call(b"<html>Unable to open file</html>")


def test_measures_names_and_urls() -> None:
    assert measure_of("SB1589").identifier == "SB 1589"
    assert (measure_of("HJR1101").bill_type, measure_of("HJR1101").base_number) == ("HJR", 1101)
    assert roll_call_url(60, roll_file(1971)) == "https://former.okhouse.gov/60LEG/OKH01971.TXT"
    assert legislature_years(60) == (2025, 2026) and legislature_years(61) == (2027, 2028)
    assert printed_name("West (T)", 60) == ("west", "t")
    assert printed_name("Crosswhite Hader", 60) == ("crosswhite hader", None)
    assert printed_name("Alonso-Sandoval", 60) == ("alonso sandoval", None)
    assert printed_name("Mr. Speaker", 60) == ("hilbert", None)
