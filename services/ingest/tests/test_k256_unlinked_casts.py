"""K-256 Casts with no person: repeated casts and role starts the source did not give.

The rows below are copied from production (2026-11-29):

* Alabama Senate vote 839 on HB115 (Open States `ocd-vote/...`): 35 members reported, 70 casts
  stored, every member twice, so the matcher refused all of them (decisions 0267, 0333);
* Georgia prints two members named Campbell the same way: both casts are real;
* Alabama's Barbara Boyd has one House role, stored from 2025-01-01 because the source gives
  no start date, so her casts from before 2025 found no member (decision 0334).
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import date
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.roles import Role
from kestrel_ingest.openstates.backfill import ensure_jurisdiction
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.pipeline.commit import counts_match, drop_repeat_casts, unrepeated, write_vote
from kestrel_ingest.pipeline.legislators import earliest, relink_chambers
from kestrel_ingest.pipeline.runs import start_run
from kestrel_ingest.snapshot import CastSnap, VoteSnap

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_k256_test"
AL = JURISDICTIONS["al"]

HB115 = [
    CastSnap(name_raw="Arthur Orr", position="aye"),
    CastSnap(name_raw="Sam Givhan", position="aye"),
    CastSnap(name_raw="Clyde Chambliss", position="aye"),
    CastSnap(name_raw="Rodger Smitherman", position="nay"),
]


def vote(key: str, casts: list[CastSnap], counts: dict[str, int], on: date) -> VoteSnap:
    return VoteSnap(
        source_key=key,
        chamber_id="al-upper",
        voted_on=on,
        motion="Third reading",
        motion_kind="passage",
        threshold="majority_voting",
        result="pass",
        reported_counts=counts,
        casts=tuple(casts),
    )


# --- no database --------------------------------------------------------------------------------


def test_a_roll_printed_twice_is_stored_once() -> None:
    doubled = vote("ocd-vote/k256-doubled", HB115 + HB115, {"yes": 3, "no": 1}, date(2025, 3, 4))
    assert counts_match(doubled) is True
    assert drop_repeat_casts(doubled).casts == tuple(HB115)
    # The snapshot keeps the source's list, so its content hash (rule 4) does not move.
    assert len(doubled.casts) == 8


def test_two_members_printed_alike_both_stay() -> None:
    campbell = CastSnap(name_raw="CAMPBELL", position="aye")
    assert unrepeated([campbell, campbell], {"yea": 2}) == (campbell, campbell)


def test_repeats_stay_when_dropping_them_falls_short_or_the_counts_are_unknown() -> None:
    orr = CastSnap(name_raw="Arthur Orr", position="aye")
    givhan = CastSnap(name_raw="Sam Givhan", position="aye")
    # Three ayes printed, three reported: nothing to drop.
    assert len(unrepeated([orr, orr, givhan], {"yes": 3})) == 3
    # Four ayes printed, three reported, but only two once: dropping would fall short.
    assert len(unrepeated([orr, orr, givhan, givhan], {"yes": 3})) == 4
    # No reported count for the position, or a label we do not know.
    assert len(unrepeated([orr, orr], {"no": 0})) == 2
    assert len(unrepeated([orr, orr], {"yes": 1, "paired": 1})) == 2
    # A partial repeat (New York): only the position over its count loses its copy.
    nay = CastSnap(name_raw="Dickens", position="nay")
    assert unrepeated([orr, orr, givhan, nay, nay], {"yes": 2, "no": 2}) == (orr, givhan, nay, nay)


def test_a_role_with_no_known_start_relinks_all_history() -> None:
    role = Role("al-lower", "19", None, "Democratic", None, date(2025, 1, 1), None, None, False)
    assert earliest(date(2026, 1, 1), [role]) == date.min
    known = Role("al-lower", "19", None, "Democratic", None, date(2025, 1, 1), None, None)
    assert earliest(date(2026, 1, 1), [known]) == date(2025, 1, 1)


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
        ensure_jurisdiction(c, AL, {})
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(SCRATCH)


def person(
    conn: Any,
    full: str,
    roles: list[tuple[str, str, str | None, bool]],
) -> str:
    """A member with (chamber, start, end, start_known) roles."""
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
    for chamber, start, end, known in roles:
        query(
            conn,
            "insert into core.person_roles (person_id, chamber_id, party, start_date, end_date,"
            " start_known) values (%s, %s, 'Democratic', %s, %s, %s)",
            pid,
            chamber,
            start,
            end,
            known,
        )
    return str(pid)


def session(conn: Any) -> Any:
    rows = query(conn, "select id from core.sessions where jurisdiction_id = %s", AL.id)
    if rows:
        return rows[0][0]
    ((sid,),) = query(
        conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date) values (%s, '2025rs', '2025 Regular Session', 'regular', true,"
        " '2025-02-04') returning id",
        AL.id,
    )
    return sid


def casts_of(conn: Any, vote_id: Any) -> list[tuple[Any, ...]]:
    return query(
        conn,
        "select name_raw, position, person_id is not null from core.vote_casts"
        " where vote_id = %s order by name_raw",
        vote_id,
    )


@pytest.fixture(scope="module")
def senators(conn: Any) -> dict[str, str]:
    names = [c.name_raw for c in HB115]
    return {n: person(conn, n, [("al-upper", "2022-11-09", None, True)]) for n in names}


def test_write_vote_stores_a_doubled_roll_once_and_links_it(
    conn: Any, senators: dict[str, str]
) -> None:
    run_id = start_run(conn, "openstates", AL.id, "live")
    doubled = vote("ocd-vote/k256-hb115", HB115 + HB115, {"yes": 3, "no": 1}, date(2025, 3, 4))
    for _ in range(2):  # a second write of the same payload changes nothing
        vote_id = write_vote(conn.cursor(), doubled, None, session(conn), {}, None, run_id)
        conn.commit()
        assert casts_of(conn, vote_id) == [
            ("Arthur Orr", "aye", True),
            ("Clyde Chambliss", "aye", True),
            ("Rodger Smitherman", "nay", True),
            ("Sam Givhan", "aye", True),
        ]
    assert query(conn, "select counts_match from core.votes where id = %s", vote_id) == [(True,)]
    assert query(conn, "select count(*) from core.bill_events") == [(0,)]


def test_the_catch_up_drops_stored_copies_and_links_them(
    conn: Any, senators: dict[str, str]
) -> None:
    run_id = start_run(conn, "openstates", AL.id, "backfill")
    single = vote("ocd-vote/k256-stored", HB115, {"yes": 3, "no": 1}, date(2025, 3, 5))
    vote_id = write_vote(conn.cursor(), single, None, session(conn), {}, None, run_id)
    # A vote stored before K-256: every cast twice, none linked, the check failed.
    query(conn, "update core.vote_casts set person_id = null where vote_id = %s", vote_id)
    query(
        conn,
        "insert into core.vote_casts (vote_id, name_raw, position)"
        " select vote_id, name_raw, position from core.vote_casts where vote_id = %s",
        vote_id,
    )
    query(conn, "update core.votes set counts_match = false where id = %s", vote_id)
    dry = relink_chambers(conn, ["al-upper"], dry_run=True)
    assert dry["repeat_casts_dropped"] == 4
    assert len(casts_of(conn, vote_id)) == 8
    assert relink_chambers(conn, ["al-upper"], commit=True)["repeat_casts_dropped"] == 4
    assert [c[2] for c in casts_of(conn, vote_id)] == [True] * 4
    assert query(conn, "select counts_match from core.votes where id = %s", vote_id) == [(True,)]
    assert relink_chambers(conn, ["al-upper"], commit=True) == {}
    assert query(conn, "select count(*) from core.bill_events") == [(0,)]


def test_the_catch_up_leaves_a_held_alert_held(conn: Any, senators: dict[str, str]) -> None:
    run_id = start_run(conn, "openstates", AL.id, "backfill")
    single = vote("ocd-vote/k256-held", HB115, {"yes": 3, "no": 1}, date(2025, 3, 6))
    vote_id = write_vote(conn.cursor(), single, None, session(conn), {}, None, run_id)
    query(conn, "update core.vote_casts set person_id = null where vote_id = %s", vote_id)
    query(
        conn,
        "insert into core.vote_casts (vote_id, name_raw, position)"
        " select vote_id, name_raw, position from core.vote_casts where vote_id = %s",
        vote_id,
    )
    query(conn, "update core.votes set counts_match = false where id = %s", vote_id)
    # The vote announced a vote.recorded event; its hold lifts only by a check or a fetch.
    ((bill_id,),) = query(
        conn,
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, content_hash, changed_at)"
        " values (%s, %s, 'al-upper', 'SB', 9256, 'SB 9256', 'A bill', 'introduced',"
        " '\\x00', now())"
        " returning id",
        AL.id,
        session(conn),
    )
    query(
        conn,
        "insert into core.event_keys (bill_id, type, dedupe_key) values (%s, 'vote.recorded', %s)",
        bill_id,
        "ocd-vote/k256-held",
    )
    assert relink_chambers(conn, ["al-upper"], commit=True)["repeat_casts_dropped"] == 4
    assert query(conn, "select counts_match from core.votes where id = %s", vote_id) == [(False,)]


def test_a_role_with_no_known_start_is_seated_back_to_the_members_earlier_role(
    conn: Any,
) -> None:
    boyd = person(conn, "Barbara Boyd", [("al-lower", "2025-01-01", None, False)])
    # Seated from a known 2025 start: not before it.
    person(conn, "Kim Late", [("al-lower", "2025-01-01", None, True)])
    # Laura Hall: the Senate to 2014, the House since, its start not given.
    hall = person(
        conn,
        "Laura Hall",
        [("al-upper", "2010-11-03", "2014-11-05", True), ("al-lower", "2025-01-01", None, False)],
    )
    run_id = start_run(conn, "openstates", AL.id, "backfill")
    ids = {}
    for key, on in (("k256-2012", date(2012, 3, 1)), ("k256-2023", date(2023, 3, 1))):
        v = vote(
            f"ocd-vote/{key}",
            [
                CastSnap(name_raw="Barbara Boyd", position="aye"),
                CastSnap(name_raw="Kim Late", position="aye"),
                CastSnap(name_raw="Laura Hall", position="aye"),
            ],
            {"yes": 3},
            on,
        ).model_copy(update={"chamber_id": "al-lower"})
        ids[key] = write_vote(conn.cursor(), v, None, session(conn), {}, None, run_id)
        conn.commit()
    linked = dict(
        query(
            conn,
            "select v.source_key || ' ' || c.name_raw, c.person_id::text from core.vote_casts c"
            " join core.votes v on v.id = c.vote_id where v.id = any(%s::uuid[])",
            [str(i) for i in ids.values()],
        )
    )
    assert linked == {
        "ocd-vote/k256-2012 Barbara Boyd": boyd,
        "ocd-vote/k256-2012 Kim Late": None,
        "ocd-vote/k256-2012 Laura Hall": None,  # in the Senate then
        "ocd-vote/k256-2023 Barbara Boyd": boyd,
        "ocd-vote/k256-2023 Kim Late": None,
        "ocd-vote/k256-2023 Laura Hall": hall,
    }
    # The linked casts take party from the role (the nearest one, decision 0306).
    assert query(
        conn,
        "select count(*) from core.vote_casts where person_id = %s and party_at_vote is null",
        boyd,
    ) == [(0,)]
