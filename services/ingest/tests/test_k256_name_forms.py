"""K-256 Printed names the matcher missed (decision 0332).

Every roster row and printed name below is copied from production: the member as
core.people stores them and the cast as core.vote_casts stores its name_raw.
"""

from __future__ import annotations

import pytest
from kestrel_ingest.pipeline.legislators import Member, candidates, parse

D, R = "Democratic", "Republican"

# U.S. House, 2025 and 2026. A role that has ended has no district, so no state.
HOUSE = [
    Member("plaskett", "Stacey E. Plaskett", "Stacey", "Plaskett", D, "VI", "VI-AL"),
    Member("moylan", "James Moylan", "James", "Moylan", R, "GU", "GU-AL"),
    Member("norton", "Eleanor Holmes Norton", "Eleanor", "Norton", D, "DC", "DC-AL"),
    Member("hernandez", "Pablo José Hernández", "Pablo", "Hernández Rivera", D, "PR", "PR-AL"),
    Member("radewagen", "Aumua Amata Coleman Radewagen", "Aumua", "Radewagen", R, "AS", "AS-AL"),
    Member("scott-ga", "David Scott", "David", "Scott", D, None, None),
    Member("scott-va", "Robert C. Scott", "Robert", "Scott", D, "VA", "VA-3"),
    Member("scott-austin", "Austin Scott", "Austin", "Scott", R, "GA", "GA-8"),
    Member("cherfilus", "Sheila Cherfilus-McCormick", "Sheila", "Cherfilus-McCormick", D),
    Member("gonzales", "Tony Gonzales", "Ernest", "Gonzales", R, None, None),
    Member("gonzalez", "Vicente Gonzalez", "Vicente", "Gonzalez", D, "TX", "TX-34"),
    Member("kiley", "Kevin Kiley", "Kevin", "Kiley", R, None, None),
    Member("perez", "Marie Gluesenkamp Perez", "Marie", "Gluesenkamp Perez", D, "WA", "WA-3"),
    Member("swalwell", "Eric Swalwell", "Eric", "Swalwell", D, None, None),
]

# State chambers: Virginia, Texas, Kentucky, Pennsylvania, Ohio, Alabama, Utah.
STATES = [
    Member("gilbert", "C. Todd Gilbert", "Todd", "Gilbert"),
    Member("ennis", "N. Baxter Ennis", "Baxter", "Ennis"),
    Member("green", "W. Chad Green", "Chad", "Green"),
    Member("brittain", "Case Brittain", "Case", "Brittain"),
    Member("sanders", "Blake Sanders", "Blake", "Sanders"),
    Member("colvin", "Brock Colvin", "Brock", "Colvin"),
    Member("merski", "Robert Merski", "Robert", "Merski"),
    Member("williams", "Anthony Williams", "Anthony", "Williams"),
    Member("tartaglione", "Christine Tartaglione", "Christine", "Tartaglione"),
    Member("demora", "William P. DeMora", "William", "DeMora"),
    Member("long", "Bob Long", "Bob", "Long"),
    Member("underwood", "Kerry Underwood", "Kerry", "Underwood"),
    Member("fischer", "Trey Martinez Fischer", "Trey", "Martinez Fischer"),
    Member("rohner", "Jen Weeks Rohner", "Jen", "Weeks Rohner"),
    Member("ohm", "William Ohm", "William", "Ohm"),
    Member("orrock", "Bobby Orrock", "Bobby", "Orrock"),
    Member("beasley", "Billy Beasley", "Billy", "Beasley"),
    Member("buxton", "Gregg Buxton", "Gregg", "Buxton"),
    Member("epstein", "Mitzi Epstein", "Mitzi", "Epstein"),
    Member("hernandez-l", "Lisa Hernandez", "Lisa", "Hernandez"),
    Member("hernandez-n", "Norma Hernandez", "Norma", "Hernandez"),
    Member("hernandez-b", "Barbara Hernandez", "Barbara", "Hernandez"),
    Member("long-j", "Jeff Long", "Jeff", "Long"),
    Member("hader", "Denise Crosswhite Hader", "Denise", "Crosswhite Hader"),
    # Two Joneses: a nickname must not pick between members that both fit.
    Member("jones-r", "Robert Jones", "Robert", "Jones"),
    Member("jones-b", "Bobby Jones", "Bobby", "Jones"),
]


def one(raw: str, roster: list[Member]) -> str | None:
    name = parse(raw)
    ids = candidates(name, roster) if name else []
    return ids[0] if len(ids) == 1 else None


@pytest.mark.parametrize(
    ("raw", "person"),
    [
        # Territory delegates print "XX" for the state.
        ("Plaskett (D-XX)", "plaskett"),
        ("Moylan (R-XX)", "moylan"),
        ("Norton (D-XX)", "norton"),
        ("Radewagen (R-XX)", "radewagen"),
        # A two-word family name printed as one word, and a delegate.
        ("Hernández (D-XX)", "hernandez"),
        ("Perez (D-WA)", "perez"),
        # A member whose House role has ended (no district, so no state).
        ("Cherfilus-McCormick (D-FL)", "cherfilus"),
        ("Gonzales, Tony (R-TX)", "gonzales"),
        ("Kiley (CA) (R-CA)", "kiley"),
        ("Swalwell (D-CA)", "swalwell"),
        ("Scott, David (D-GA)", "scott-ga"),
        # A member of the printed state still wins over one with no state.
        ("Scott, Austin (R-GA)", "scott-austin"),
        ("Gonzalez (D-TX)", "gonzalez"),
    ],
)
def test_congress_forms_link(raw: str, person: str) -> None:
    assert one(raw, HOUSE) == person


def test_congress_forms_that_stay_unlinked() -> None:
    assert one("Scott (R-XX)", HOUSE) is None  # no Scott is a delegate
    # No Scott of that state, and two Democratic Scotts with no stored state.
    two = [*HOUSE, Member("scott-x", "Bobby Scott", "Bobby", "Scott", D, None, None)]
    assert one("Scott (D-FL)", two) is None


@pytest.mark.parametrize(
    ("raw", "person"),
    [
        # A middle name the member goes by.
        ("C. Todd Gilbert", "gilbert"),
        ("N. Baxter Ennis", "ennis"),
        ("W. Chad Green", "green"),
        ("Green, W. Chad", "green"),
        ("Brittain, T. Case, Jr.", "brittain"),
        ("Sanders, Richard Blake", "sanders"),
        ("William Brock Colvin", "colvin"),
        # Nicknames, both ways.
        ("Bob Merski", "merski"),
        ("Tony Williams", "williams"),
        ("Tina Tartaglione", "tartaglione"),
        ("Bill DeMora", "demora"),
        ("Bill Ohm", "ohm"),
        ("Robert D. Orrock, Sr.", "orrock"),
        ("William M. Beasley", "beasley"),
        # A middle initial the member goes by.
        ("Buxton, D. G.", "buxton"),
        # A nickname in quotes.
        ("Denise “Mitzi” Epstein", "epstein"),
        ('Hernandez, Elizabeth "Lisa"', "hernandez-l"),
        ("Hader", "hader"),
        ("Long, R.", "long"),
        ("Robert Long", "long"),
        # A nickname in parentheses.
        ("Kerry (Bubba) Underwood", "underwood"),
        # A two-word family name printed as one word.
        ("Fischer", "fischer"),
        ("Rohner, J.", "rohner"),
        # The exact first name still wins over a nickname.
        ("Robert Jones", "jones-r"),
        ("Bobby Jones", "jones-b"),
    ],
)
def test_state_forms_link(raw: str, person: str) -> None:
    assert one(raw, STATES) == person


@pytest.mark.parametrize("raw", ["Bob Jones", "Jones, R.", "Jones"])
def test_a_nickname_two_members_fit_stays_unlinked(raw: str) -> None:
    assert one(raw, STATES) is None
