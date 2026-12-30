"""K-259 Casts printed by the presiding officer's title (decision 0337).

The roll below is copied from production (2026-11-29): Louisiana Senate vote
`la-legis:2026:vote:1479634`, 1 June 2026, "MOTION TO CONSIDER", reported 36 aye, 0 nay,
3 absent. 38 casts name a senator; the 39th is "Mr. President", whom no name matches. The
Senate's 39th seated member, Cameron Henry, is on no other cast of the roll.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import date
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.openstates.backfill import ensure_jurisdiction
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.pipeline.commit import write_vote
from kestrel_ingest.pipeline.legislators import relink_chambers
from kestrel_ingest.pipeline.presiding import is_title
from kestrel_ingest.pipeline.runs import start_run
from kestrel_ingest.snapshot import CastSnap, VoteSnap

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_k259_test"
LA = JURISDICTIONS["la"]

ABSENT = {"Miguez", "Selders", "Mr. President"}
# (printed name, full name) of every senator printed by name on vote 1479634.
SENATORS = [
    ("Abraham", "Mark Abraham"),
    ("Allain", "Robert Allain"),
    ("Barrow", "Regina Barrow"),
    ("Barthelemy", "Sidney Barthelemy"),
    ("Bass", "Adam Bass"),
    ("Boudreaux", "Gerald Boudreaux"),
    ("Carter", "Gary Carter"),
    ("Cathey", "Stewart Cathey"),
    ("Cloud", "Heather Cloud"),
    ("Connick", "Patrick Connick"),
    ("Duplessis", "Royce Duplessis"),
    ("Edmonds", "Rick Edmonds"),
    ("Fesi", "Mike Fési"),
    ("Foil", "Franklin Foil"),
    ("Harris", "Jimmy Harris"),
    ("Hensgens", "Bob Hensgens"),
    ("Hodges", "Valarie Hodges"),
    ("Jackson-Andrews", "Katrina Jackson-Andrews"),
    ("Jenkins", "Sam Jenkins"),
    ("Kleinpeter", "Caleb Kleinpeter"),
    ("Lambert", "Eddie Lambert"),
    ("Luneau", "Jay Luneau"),
    ("McMath", "Patrick McMath"),
    ("Miguez", "Blake Miguez"),
    ("Miller", "Greg Miller"),
    ("Mizell", "Beth Mizell"),
    ("Morris", "Jay Morris"),
    ("Myers", "Brach Myers"),
    ("Owen", "Bob Owen"),
    ("Pressly", "Thomas Pressly"),
    ("Price", "Ed Price"),
    ("Reese", "Mike Reese"),
    ("Seabaugh", "Alan Seabaugh"),
    ("Selders", "Larry Selders"),
    ("Stine", "Jeremy Stine"),
    ("Talbot", "Kirk Talbot"),
    ("Wheat", "Bill Wheat"),
    ("Womack", "Glen Womack"),
]
COUNTS = {"aye": 36, "nay": 0, "absent": 3}
ON = date(2026, 6, 1)


def roll(extra: list[CastSnap] | None = None, title: str = "Mr. President") -> list[CastSnap]:
    names = [n for n, _ in SENATORS] + [title]
    casts = [
        CastSnap(name_raw=n, position="absent" if n in ABSENT or n == title else "aye")
        for n in names
    ]
    return casts + (extra or [])


def vote(key: str, casts: list[CastSnap], counts: dict[str, int] = COUNTS) -> VoteSnap:
    return VoteSnap(
        source_key=key,
        chamber_id="la-upper",
        voted_on=ON,
        motion="MOTION TO CONSIDER",
        motion_kind="procedural",
        threshold="majority_voting",
        result="pass",
        reported_counts=counts,
        casts=tuple(casts),
    )


# --- no database --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "printed",
    [
        "Mr. President",  # Louisiana, Maryland Senate
        "Madam President",  # Rhode Island Senate
        "MR PRESIDENT",  # West Virginia Senate
        "Mr. Speaker",  # Louisiana, New York, Oklahoma, Mississippi, Idaho House
        "Speaker",  # Maryland, Texas, Iowa House
        "SPEAKER",  # Wisconsin Assembly
        "Mr. Speaker(C)",  # Texas House
        "Speaker(C)",
        "President",  # Colorado Senate
        "The Chair",
        "President Pro Tem",
        "Madam Speaker",
    ],
)
def test_a_presiding_title_is_recognized(printed: str) -> None:
    assert is_title(printed)


@pytest.mark.parametrize(
    "printed", ["Speaker Burrows", "President Henry", "Chambers", "Absent", "Present", "Price"]
)
def test_a_name_is_not_a_title(printed: str) -> None:
    assert not is_title(printed)


# --- database ----------------------------------------------------------------------------------


def admin(sql: str) -> None:
    conn = pg8000.dbapi.connect(host=HOST, database="postgres", user="kestrel", password="kestrel")
    conn.autocommit = True
    try:
        conn.cursor().execute(sql)
    finally:
        conn.close()


def query(conn: Any, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    rows = [tuple(r) for r in cur.fetchall()] if cur.description else []
    conn.commit()
    return rows


@pytest.fixture(scope="module")
def conn() -> Iterator[Any]:
    admin(f"drop database if exists {SCRATCH} with (force)")
    for attempt in range(10):  # the template must have no open connections
        try:
            admin(f"create database {SCRATCH} template {BASE}")
            break
        except pg8000.dbapi.DatabaseError:
            if attempt == 9:
                raise
            time.sleep(0.5)
    c = pg8000.dbapi.connect(
        host=HOST, database=SCRATCH, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        ensure_jurisdiction(c, LA, {})
        c.commit()
        query(c, "update core.chambers set seats = 39 where id = 'la-upper'")
        yield c
    finally:
        c.close()
        scratch_dbs.release(SCRATCH)


def person(conn: Any, full: str, chamber: str = "la-upper", start: str = "2024-01-08") -> str:
    given, family = full.split(" ", 1)
    ((pid,),) = query(
        conn,
        "insert into core.people (full_name, given_name, family_name, sort_name)"
        " values (%s, %s, %s, %s) returning id::text",
        full,
        given,
        family,
        f"{family}, {given}",
    )
    query(
        conn,
        "insert into core.person_roles (person_id, chamber_id, party, start_date)"
        " values (%s, %s, 'Republican', %s)",
        pid,
        chamber,
        start,
    )
    return str(pid)


@pytest.fixture(scope="module")
def senate(conn: Any) -> dict[str, str]:
    """The 39 senators seated on 1 June 2026, by full name."""
    names = [full for _, full in SENATORS] + ["Cameron Henry"]
    return {n: person(conn, n) for n in names}


def session(conn: Any) -> Any:
    rows = query(conn, "select id from core.sessions where jurisdiction_id = %s", LA.id)
    if rows:
        return rows[0][0]
    ((sid,),) = query(
        conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date) values (%s, '2026', '2026 Regular Session', 'regular', true,"
        " '2026-03-09') returning id",
        LA.id,
    )
    return sid


def write(conn: Any, v: VoteSnap) -> Any:
    run_id = start_run(conn, "openstates", LA.id, "live")
    vote_id = write_vote(conn.cursor(), v, None, session(conn), {}, None, run_id)
    conn.commit()
    return vote_id


def title_cast(conn: Any, vote_id: Any, title: str = "Mr. President") -> tuple[Any, ...]:
    ((row),) = query(
        conn,
        "select person_id::text, party_at_vote from core.vote_casts"
        " where vote_id = %s and name_raw = %s",
        vote_id,
        title,
    )
    return row


def test_the_president_is_the_one_senator_the_roll_leaves_out(
    conn: Any, senate: dict[str, str]
) -> None:
    v = vote("la-legis:2026:vote:1479634", roll())
    for _ in range(2):  # a second write of the same payload changes nothing
        vote_id = write(conn, v)
        assert title_cast(conn, vote_id) == (senate["Cameron Henry"], "Republican")
        assert query(
            conn,
            "select count(*) from core.vote_casts where vote_id = %s and person_id is null",
            vote_id,
        ) == [(0,)]
    assert query(conn, "select count(*) from core.bill_events") == [(0,)]


def test_the_catch_up_links_a_stored_title_cast(conn: Any, senate: dict[str, str]) -> None:
    vote_id = write(conn, vote("la-test:stored", roll()))
    query(
        conn,
        "update core.vote_casts set person_id = null, party_at_vote = null"
        " where vote_id = %s and name_raw = 'Mr. President'",
        vote_id,
    )
    assert relink_chambers(conn, ["la-upper"], dry_run=True)["casts_linked"] == 1
    assert title_cast(conn, vote_id) == (None, None)
    assert relink_chambers(conn, ["la-upper"], commit=True)["casts_linked"] == 1
    assert title_cast(conn, vote_id)[0] == senate["Cameron Henry"]
    assert relink_chambers(conn, ["la-upper"], commit=True) == {}
    assert query(conn, "select count(*) from core.bill_events") == [(0,)]


def test_another_unlinked_cast_proves_nothing(conn: Any, senate: dict[str, str]) -> None:
    # "Dickerson" names no stored senator: either cast could be the 39th seat.
    casts = [c for c in roll() if c.name_raw != "Womack"] + [
        CastSnap(name_raw="Dickerson", position="aye")
    ]
    vote_id = write(conn, vote("la-test:unknown-name", casts))
    assert title_cast(conn, vote_id) == (None, None)


def test_counts_that_do_not_add_up_prove_nothing(conn: Any, senate: dict[str, str]) -> None:
    vote_id = write(conn, vote("la-test:bad-counts", roll(), {"aye": 35, "nay": 0, "absent": 3}))
    assert title_cast(conn, vote_id) == (None, None)


def test_a_short_roll_proves_nothing(conn: Any, senate: dict[str, str]) -> None:
    # Womack is left off the roll: two seated senators are on no cast.
    casts = [c for c in roll() if c.name_raw != "Womack"]
    vote_id = write(conn, vote("la-test:short", casts, {"aye": 35, "nay": 0, "absent": 3}))
    assert title_cast(conn, vote_id) == (None, None)


def test_a_committee_vote_proves_nothing(conn: Any, senate: dict[str, str]) -> None:
    # The same roll recorded as a committee's: its members are not the chamber's.
    vote_id = write(conn, vote("la-test:committee", roll()))
    ((committee_id,),) = query(
        conn,
        "insert into core.committees (jurisdiction_id, chamber_id, name)"
        " values (%s, 'la-upper', 'Senate and Governmental Affairs') returning id",
        LA.id,
    )
    query(
        conn,
        "update core.votes set committee_id = %s where id = %s",
        committee_id,
        vote_id,
    )
    query(
        conn,
        "update core.vote_casts set person_id = null, party_at_vote = null"
        " where vote_id = %s and name_raw = 'Mr. President'",
        vote_id,
    )
    relink_chambers(conn, ["la-upper"], commit=True)
    assert title_cast(conn, vote_id) == (None, None)


def test_more_seated_members_than_seats_prove_nothing(conn: Any, senate: dict[str, str]) -> None:
    # A 40th member whose role was never ended, printed by name: the roll and the roster agree
    # with each other, but 40 senators cannot sit in 39 seats.
    stale = person(conn, "Ward Stale", start="2020-01-13")
    try:
        casts = roll() + [CastSnap(name_raw="Stale", position="aye")]
        vote_id = write(conn, vote("la-test:stale", casts, {"aye": 37, "nay": 0, "absent": 3}))
        assert title_cast(conn, vote_id) == (None, None)
    finally:
        query(
            conn,
            "update core.person_roles set end_date = '2024-01-08' where person_id = %s",
            stale,
        )
