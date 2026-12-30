"""Casts linked to members by name when no id linked them (K-172, decision 0267).

The names below are the forms production stores unlinked (Alabama and Arizona full names,
Alaska family names, Nevada "Last, First", Maine "WEBB of Durham", Congress "Graham (R-SC)").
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
from kestrel_ingest.pipeline.cast_names import (
    Member,
    candidates,
    link_cast_names,
    match_vote,
    parse,
    relink_stored,
)
from kestrel_ingest.pipeline.commit import write_vote
from kestrel_ingest.pipeline.runs import start_run
from kestrel_ingest.snapshot import CastSnap, VoteSnap

from scripts.testing import scratch_db as scratch_dbs

# --- matching, no database ----------------------------------------------------------------------

ROSTER = [
    Member("orr", "Arthur Orr", "Arthur", "Orr"),
    Member("singleton", "Bobby D. Singleton", "Bobby", "Singleton"),
    Member("manning", "James Manning Jr.", "James", "Manning"),
    Member("marquez", "Aaron Márquez", "Aaron", "Márquez"),
    Member("stone", "Jeff Stone", "Jeff", "Stone"),
    Member("bjorkman", "Jesse Bjorkman", "Jesse", "Bjorkman"),
    Member("webb", "Lucas Webb", "Lucas", "Webb"),
    Member("mack", "Mack Jones", "Mack", "Jones"),
    Member("pam", "Pam Jones", "Pam", "Jones"),
    Member("wilson", "Claire Wilson", "Claire", "Wilson"),
    Member("mclane", "Michael McLane", "Michael", "McLane"),
    Member("graham", "Lindsey Graham", "Lindsey", "Graham", "Republican", "SC"),
    Member("scott-fl", "Rick Scott", "Rick", "Scott", "Republican", "FL"),
    Member("scott-sc", "Tim Scott", "Tim", "Scott", "Republican", "SC"),
    Member("vanhollen", "Chris Van Hollen", "Chris", "Van Hollen", "Democratic", "MD"),
    Member("avila", "Diane Avila Farias", "Diane", "Ávila Farías"),
    Member("smith-g", "Greg Smith", "Greg", "Smith"),
    Member("smith-t", "Tawna Smith", "Tawna", "Smith"),
    Member("crane-12", "Brent Crane", "Brent", "Crane", district="12"),
    Member("crane-13", "Jaron Crane", "Jaron", "Crane", district="13"),
]


def one(raw: str) -> str | None:
    name = parse(raw)
    ids = candidates(name, ROSTER) if name else []
    return ids[0] if len(ids) == 1 else None


@pytest.mark.parametrize(
    ("raw", "person"),
    [
        # full name, ignoring middle initials, accents, and suffixes
        ("Arthur Orr", "orr"),
        ("Bobby D. Singleton", "singleton"),
        ("James Manning Jr.", "manning"),
        ("James Manning, Jr.", "manning"),
        ("Aaron Marquez", "marquez"),
        ("AARON MÁRQUEZ", "marquez"),
        # Last, First
        ("Stone, Jeff", "stone"),
        # family name alone, one sitting member has it
        ("Bjorkman", "bjorkman"),
        ("WEBB of Durham", "webb"),
        ("Rep Webb", "webb"),
        # family name and first initial
        ("C. Wilson", "wilson"),
        ("Jones, M", "mack"),
        ("Mike McLane", "mclane"),
        # Congress: Last (P-ST)
        ("Graham (R-SC)", "graham"),
        ("Scott (R-FL)", "scott-fl"),
        ("Van Hollen (D-MD)", "vanhollen"),
        # a family name of two words printed alone
        ("Ávila Farías", "avila"),
        # family name, then initial
        ("Smith G", "smith-g"),
        # district in parentheses (Idaho)
        ("Crane(12)", "crane-12"),
    ],
)
def test_each_name_form_links(raw: str, person: str) -> None:
    assert one(raw) == person


@pytest.mark.parametrize(
    "raw",
    [
        "JONES",  # two sitting members are Jones
        "Jones",
        "Scott (R-XX)",  # no Scott from that state
        "Scott",  # two Scotts
        "Smith",  # two Smiths
        "Crane",  # two Cranes, no district
        "Kim Thatcher",  # not on the roster
        "E",
        "",
    ],
)
def test_unmatched_and_ambiguous_names_stay_unlinked(raw: str) -> None:
    assert one(raw) is None


def test_a_member_two_casts_match_is_linked_to_neither() -> None:
    casts = [("c1", "Arthur Orr"), ("c2", "Orr"), ("c3", "Bjorkman")]
    assert match_vote(casts, ROSTER) == {"c3": "bjorkman"}


def test_a_member_already_on_the_vote_is_not_added_again() -> None:
    assert match_vote([("c1", "Arthur Orr")], ROSTER, taken={"orr"}) == {}


# --- database ----------------------------------------------------------------------------------

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_cast_names_test"
AL = JURISDICTIONS["al"]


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
    # Local development passwords: docs/decisions/0001-k01-local-database.md
    c = pg8000.dbapi.connect(
        host=HOST, database=SCRATCH, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        ensure_jurisdiction(c, AL, {})
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(SCRATCH)


def person(conn: Any, full: str, given: str, family: str, start: str, end: str | None) -> str:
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
        "insert into core.person_roles (person_id, chamber_id, party, start_date, end_date)"
        " values (%s, 'al-upper', 'Republican', %s, %s)",
        pid,
        start,
        end,
    )
    return str(pid)


def test_write_vote_links_by_name_and_a_relink_is_idempotent(conn: Any) -> None:
    orr = person(conn, "Arthur Orr", "Arthur", "Orr", "2022-11-09", None)
    singleton = person(conn, "Bobby D. Singleton", "Bobby", "Singleton", "2022-11-09", None)
    person(conn, "Mack Jones", "Mack", "Jones", "2022-11-09", None)
    person(conn, "Pam Jones", "Pam", "Jones", "2022-11-09", None)
    # Seated after the vote: a name must not reach a member not yet serving.
    late = person(conn, "Kim Late", "Kim", "Late", "2026-01-01", None)
    ((session_id,),) = query(
        conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date) values (%s, '2025rs', '2025 Regular Session', 'regular', true,"
        " '2025-02-04') returning id",
        AL.id,
    )
    run_id = start_run(conn, "openstates", AL.id, "live")
    vote = VoteSnap(
        source_key="ocd-vote/k172-test",
        chamber_id="al-upper",
        voted_on=date(2025, 3, 4),
        motion="Third reading",
        motion_kind="passage",
        threshold="majority_voting",
        result="pass",
        reported_counts={"yes": 3, "no": 2},
        casts=(
            CastSnap(name_raw="Arthur Orr", position="aye"),
            CastSnap(name_raw="Bobby D. Singleton", position="aye"),
            CastSnap(name_raw="Jones", position="aye"),
            CastSnap(name_raw="Late", position="nay"),
            CastSnap(name_raw="Someone Else", position="nay"),
        ),
    )
    vote_id = write_vote(conn.cursor(), vote, None, session_id, {}, None, run_id)
    conn.commit()
    rows = dict(
        query(
            conn,
            "select name_raw, person_id::text from core.vote_casts where vote_id = %s",
            vote_id,
        )
    )
    assert rows == {
        "Arthur Orr": orr,
        "Bobby D. Singleton": singleton,
        "Jones": None,  # two sitting members are Jones
        "Late": None,  # not seated on the vote date
        "Someone Else": None,
    }
    assert late not in rows.values()
    # Party and district come from the role (fill_cast_roles).
    assert query(
        conn,
        "select count(*) from core.vote_casts where vote_id = %s and person_id is not null"
        " and party_at_vote = 'Republican'",
        vote_id,
    ) == [(2,)]
    # Idempotent: a second pass, by vote and over the whole state, changes nothing.
    assert link_cast_names(conn.cursor(), [vote_id]) == 0
    conn.commit()
    assert relink_stored(conn, AL.id) == 0
    # No events: a relink only sets people on casts.
    assert query(conn, "select count(*) from core.bill_events") == [(0,)]
    # Vote sums (AGENTS.md section 6): linking leaves positions alone.
    assert query(
        conn,
        "select position, count(*) from core.vote_casts where vote_id = %s"
        " group by position order by position",
        vote_id,
    ) == [("aye", 3), ("nay", 2)]


def test_relink_stored_links_casts_written_before_the_member_loaded(conn: Any) -> None:
    ((session_id,),) = query(conn, "select id from core.sessions where jurisdiction_id = %s", AL.id)
    run_id = start_run(conn, "openstates", AL.id, "live")
    vote = VoteSnap(
        source_key="ocd-vote/k172-before-roster",
        chamber_id="al-upper",
        voted_on=date(2025, 3, 5),
        motion="Third reading",
        motion_kind="passage",
        threshold="majority_voting",
        casts=(CastSnap(name_raw="Givhan, Sam", position="aye"),),
    )
    vote_id = write_vote(conn.cursor(), vote, None, session_id, {}, None, run_id)
    conn.commit()
    assert query(conn, "select person_id from core.vote_casts where vote_id = %s", vote_id) == [
        (None,)
    ]
    givhan = person(conn, "Sam Givhan", "Sam", "Givhan", "2022-11-09", None)
    assert relink_stored(conn, AL.id, dry_run=True) == 1
    assert query(conn, "select person_id from core.vote_casts where vote_id = %s", vote_id) == [
        (None,)
    ]
    assert relink_stored(conn, AL.id) == 1
    assert query(
        conn, "select person_id::text from core.vote_casts where vote_id = %s", vote_id
    ) == [(givhan,)]
    assert relink_stored(conn, AL.id) == 0
