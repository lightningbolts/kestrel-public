"""Matching an Open States district label to the Census district in effect (backfill/roles.py).

The labels and names are the real ones from the Open States people repository and the Census
TIGER/Line files for each case; no database is needed.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from kestrel_ingest.backfill.roles import resolve_district
from kestrel_ingest.people.openstates import parse_person, term_start

AL = "ocd-jurisdiction/country:us/state:al/government"

TODAY = date(2026, 11, 24)
DISTRICTS = {
    "mn-lower": [
        ("01A", "Minnesota State House District 1A"),
        ("10A", "Minnesota State House District 10A"),
    ],
    "ak-upper": [
        ("00A", "Alaska State Senate District A"),
        ("00B", "Alaska State Senate District B"),
    ],
    "id-lower": [("1", "Idaho State House District 1"), ("10", "Idaho State House District 10")],
    "nh-lower": [
        ("1", "New Hampshire State House District Belknap 01"),
        ("10", "New Hampshire State House District Belknap 10"),
    ],
    "ma-lower": [
        ("1", "Massachusetts 1st Barnstable District"),
        ("2", "Massachusetts 2nd Barnstable District"),
    ],
    "ma-upper": [
        ("D01", "Massachusetts Berkshire-Hampden-Franklin-Hampshire District"),
        ("D02", "Massachusetts Hampden and Hampshire District"),
        ("D03", "Massachusetts Hampden District"),
    ],
    "vt-lower": [
        ("A-1", "Vermont Addison-1 State House District"),
        ("C-1", "Vermont Chittenden-1 State House District"),
    ],
    "vt-upper": [("CHS", "Vermont Chittenden South East Senatorial District")],
    "dc-council": [("1", "District of Columbia Ward 1"), ("2", "District of Columbia Ward 2")],
    "al-lower": [
        ("1", "Alabama State House District 1"),
        ("19", "Alabama State House District 19"),
    ],
    # Two districts with one key: neither matches.
    "zz-lower": [("01A", "Somewhere 1A"), ("1A", "Somewhere Else 1A")],
}


class Cursor:
    def execute(self, _sql: str, args: tuple[Any, ...]) -> None:
        self.chamber = args[0]

    def fetchall(self) -> list[tuple[str, str, str]]:
        return [(f"{self.chamber}/{c}", c, n) for c, n in DISTRICTS.get(self.chamber, [])]


@pytest.mark.parametrize(
    ("chamber", "label", "code", "seat"),
    [
        ("al-lower", "19", "19", None),
        ("mn-lower", "1A", "01A", None),
        ("mn-lower", "10A", "10A", None),
        ("ak-upper", "A", "00A", None),
        ("id-lower", "10A", "10", "A"),
        ("id-lower", "1B", "1", "B"),
        ("nh-lower", "Belknap 1", "1", None),
        ("nh-lower", "Belknap 10", "10", None),
        ("ma-lower", "2nd Barnstable", "2", None),
        ("ma-upper", "Berkshire, Hampden, Franklin and Hampshire", "D01", None),
        ("ma-upper", "Hampden and Hampshire", "D02", None),
        ("ma-upper", "Hampden", "D03", None),
        ("vt-lower", "Chittenden-1", "C-1", None),
        ("vt-upper", "Chittenden Southeast", "CHS", None),
        ("dc-council", "Ward 2", "2", None),
    ],
)
def test_label_resolves(chamber: str, label: str, code: str, seat: str | None) -> None:
    assert resolve_district(Cursor(), chamber, label, TODAY) == (f"{chamber}/{code}", seat)


@pytest.mark.parametrize(
    ("chamber", "label"),
    [
        ("dc-council", "At-Large"),  # an at-large seat has no district shape
        ("nh-lower", "Belknap 9"),  # a floterial or other district the map lacks
        ("al-lower", "2"),
        ("zz-lower", "001A"),  # not the exact code of either, and the key is shared
        ("no-lower", "1"),  # no districts loaded
    ],
)
def test_label_without_one_district_stays_unmatched(chamber: str, label: str) -> None:
    assert resolve_district(Cursor(), chamber, label, TODAY) == (None, None)


def test_current_role_without_a_start_date_starts_at_the_term_start() -> None:
    # Alabama House District 19 in the Open States people repository: no start or end date.
    doc = {
        "id": "ocd-person/00000000-0000-0000-0000-000000000019",
        "name": "Laura Hall",
        "party": [{"name": "Democratic"}],
        "roles": [
            {"type": "lower", "district": "19", "jurisdiction": AL},
            # An ended role with no start date is kept, its start marked unknown (K-256,
            # decision 0334); it used to be left out, so her Senate votes linked to no one.
            {"type": "upper", "district": "7", "jurisdiction": AL, "end_date": "2014-11-05"},
        ],
    }
    p = parse_person(doc, "al", TODAY)
    assert [
        (r.chamber_id, r.district_code, r.party, r.start_date, r.end_date, r.start_known)
        for r in p.roles
    ] == [
        ("al-lower", "19", "Democratic", date(2025, 1, 1), None, False),
        ("al-upper", "7", "Democratic", date(2014, 11, 4), date(2014, 11, 5), False),
    ]
    assert p.skipped_roles == 0
    assert term_start(date(2027, 1, 1)) == date(2027, 1, 1)
    assert term_start(date(2026, 12, 31)) == date(2025, 1, 1)
