"""K-89: one person per Washington member (finding F-02, decision 0107).

* A member Open States loaded first as a senator, listed by WSLWS in both chambers under one
  Id (Hunt, LD 5; Alvarado, LD 34), is one person after a roster load.
* The repair merges the two profiles the old loader made, with every reference moved, no
  event, and nothing changed by a second run.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.adapters.wa_wslws import roster
from kestrel_ingest.adapters.wa_wslws.replay import FixtureClient, single_load
from kestrel_ingest.backfill.roles import Role, replace_roles
from kestrel_ingest.people.merge_duplicates import duplicate_pairs, merge_duplicates
from kestrel_ingest.pipeline.raw_store import LocalRawStore

from scripts.testing import scratch_db as scratch_dbs

from .conftest import DB, FIXTURES, HOST, admin_sql, connect
from .test_k15_votes import _districts

MOVED = (("Hunt", "Victoria", "5"), ("Alvarado", "Emily", "34"))


def _rows(conn: Any, sql: str, args: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows


# --- One person per member --------------------------------------------------------------------


def _open_states_senators(conn: Any) -> dict[str, str]:
    """Hunt and Alvarado as openstates/people loads them: an OCD id and only the Senate seat
    they were appointed to in January 2025."""
    cur = conn.cursor()
    out = {}
    for family, given, district in MOVED:
        cur.execute(
            "insert into core.people (ocd_person_id, full_name, given_name, family_name,"
            " sort_name) values (%s, %s, %s, %s, %s) returning id",
            (
                f"ocd-person/{uuid.uuid4()}",
                f"{given} {family}",
                given,
                family,
                f"{family}, {given}",
            ),
        )
        pid = str(cur.fetchone()[0])
        cur.execute(
            "insert into core.person_roles (person_id, chamber_id, district_id, party, start_date)"
            " select %s, 'wa-upper', id, 'Democratic', '2025-01-21' from core.districts"
            " where chamber_id = 'wa-upper' and code = %s",
            (pid, district),
        )
        out[family] = pid
    conn.commit()
    return out


@pytest.fixture(scope="module")
def loaded(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[str, LocalRawStore]]:
    """A database with the recorded bills and the districts, before any roster load. Closed,
    so each test copies it as a template."""
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    try:
        store = LocalRawStore(tmp_path_factory.mktemp("raw"))
        conn = connect(name)
        try:
            assert single_load(conn, FIXTURES, store).errors == []
            _districts(conn)
        finally:
            conn.close()
        yield name, store
    finally:
        scratch_dbs.release(name)


@pytest.fixture
def fresh(loaded: tuple[str, LocalRawStore]) -> Iterator[tuple[Any, LocalRawStore]]:
    """A copy of `loaded` for one test."""
    source, store = loaded
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{source}"')
    conn = connect(name)
    try:
        yield conn, store
    finally:
        conn.close()
        scratch_dbs.release(name)


def _senate(conn: Any) -> tuple[int, int]:
    return _rows(
        conn,
        "select count(*), count(distinct person_id) from core.person_roles"
        " where chamber_id = 'wa-upper' and end_date is null",
    )[0]


def _people(conn: Any, family: str) -> list[str]:
    return [
        str(r[0])
        for r in _rows(
            conn, "select id from core.people where family_name = %s order by id", (family,)
        )
    ]


def test_a_member_who_moved_chambers_is_one_person(fresh: tuple[Any, LocalRawStore]) -> None:
    conn, store = fresh
    senators = _open_states_senators(conn)
    roster.run_roster(conn, FixtureClient(FIXTURES), store, "2025-26", kind="replay")
    for family, _, _ in MOVED:
        assert _people(conn, family) == [senators[family]]
        assert _rows(
            conn,
            "select count(*) from core.person_source_ids where person_id = %s",
            (senators[family],),
        ) == [(1,)]
    assert _senate(conn) == (49, 49)


def _old_person(cur: Any, m: Any, start: Any, raw_id: Any, run_id: Any, listed: Any = ()) -> str:
    """The roster's person match before decision 0107: this chamber's seat only."""
    return ORIGINAL_PERSON(cur, m, start, raw_id, run_id)


ORIGINAL_PERSON = roster._person

REFERENCES = (
    ("core.person_source_ids", "person_id"),
    ("core.person_roles", "person_id"),
    ("core.committee_members", "person_id"),
    ("core.bill_sponsors", "person_id"),
    ("core.amendments", "sponsor_person_id"),
    ("core.vote_casts", "person_id"),
    ("core.pac_contributions", "person_id"),
)


def _references(conn: Any, person_id: str) -> dict[str, int]:
    return {
        table: _rows(conn, f"select count(*) from {table} where {col} = %s", (person_id,))[0][0]
        for table, col in REFERENCES
    }


def _state(conn: Any) -> list[Any]:
    return [
        _rows(conn, f"select {col}::text, count(*) from {table} group by 1 order by 1")
        for table, col in REFERENCES
    ] + [_rows(conn, "select id::text, ocd_person_id from core.people order by 1")]


def test_repair_merges_the_duplicates_quietly(
    fresh: tuple[Any, LocalRawStore], monkeypatch: pytest.MonkeyPatch
) -> None:
    conn, store = fresh
    senators = _open_states_senators(conn)
    monkeypatch.setattr(roster, "_person", _old_person)
    roster.run_roster(conn, FixtureClient(FIXTURES), store, "2025-26", kind="replay")
    monkeypatch.undo()
    # The stored state the old loader left: a second profile with the WSLWS id, its casts,
    # committee seats, and a second open Senate role in the same seat.
    dups = {}
    for family, _, _ in MOVED:
        people = _people(conn, family)
        assert len(people) == 2
        dups[family] = next(p for p in people if p != senators[family])
    assert _senate(conn) == (51, 51)
    hunt = dups["Hunt"]
    bill_id = _rows(conn, "select id::text from core.bills order by id limit 1")[0][0]
    cur = conn.cursor()
    cur.execute(
        "insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)"
        " values (%s, %s, 'Hunt', 'cosponsor', 99)",
        (bill_id, hunt),
    )
    conn.commit()
    before = {family: _references(conn, d) for family, d in dups.items()}
    assert before["Hunt"]["core.person_source_ids"] == 1
    assert before["Hunt"]["core.vote_casts"] > 0
    assert before["Hunt"]["core.bill_sponsors"] == 1
    keep_casts = _references(conn, senators["Hunt"])["core.vote_casts"]
    events = _rows(conn, "select count(*) from core.bill_events")
    keys = _rows(conn, "select count(*) from core.event_keys")
    jobs = _rows(conn, "select count(*) from ingest.jobs")

    assert sorted(duplicate_pairs(conn.cursor())) == sorted(
        (senators[f], dups[f]) for f, _, _ in MOVED
    )
    totals, kept = merge_duplicates(conn)
    assert totals["pairs"] == 2
    assert totals["people_deleted"] == 2
    assert kept == []

    for family, _, _ in MOVED:
        assert _people(conn, family) == [senators[family]]
        assert set(_references(conn, dups[family]).values()) == {0}
    after = _references(conn, senators["Hunt"])
    assert after["core.person_source_ids"] == 1
    assert after["core.vote_casts"] == keep_casts + before["Hunt"]["core.vote_casts"]
    assert after["core.bill_sponsors"] == 1
    assert _senate(conn) == (49, 49)
    # Quiet: no event, no event key, no job.
    assert _rows(conn, "select count(*) from core.bill_events") == events
    assert _rows(conn, "select count(*) from core.event_keys") == keys
    assert _rows(conn, "select count(*) from ingest.jobs") == jobs

    # A second run finds nothing and changes nothing.
    state = _state(conn)
    totals, kept = merge_duplicates(conn)
    assert dict(totals) == {}
    assert kept == []
    assert _state(conn) == state
    # The fixed roster load keeps one person.
    roster.run_roster(conn, FixtureClient(FIXTURES), store, "2025-26", kind="replay")
    assert _senate(conn) == (49, 49)
    assert duplicate_pairs(conn.cursor()) == []


def _roles(conn: Any, person_id: str) -> list[tuple[Any, ...]]:
    return _rows(
        conn,
        "select chamber_id, start_date, end_date, source from core.person_roles"
        " where person_id = %s order by chamber_id, start_date",
        (person_id,),
    )


def _daily_people_import(conn: Any, person_id: str, district: str) -> bool:
    """What the daily openstates/people import does for a member it lists as a senator only:
    replace the person's roles in both Washington chambers with the Senate seat."""
    senate = Role("wa-upper", district, None, "Democratic", None, date(2025, 1, 21), None, None)
    changed = replace_roles(conn, person_id, ["wa-lower", "wa-upper"], [senate], DAY)
    conn.commit()
    return changed


DAY = date(2026, 11, 20)


@pytest.mark.parametrize("repaired", [False, True], ids=["clean load", "after the repair"])
def test_the_daily_people_import_keeps_the_house_service(
    fresh: tuple[Any, LocalRawStore], monkeypatch: pytest.MonkeyPatch, repaired: bool
) -> None:
    """Open States lists Hunt and Alvarado as senators only. Their House service, which the
    roster loads (clean load) or the repair moves (after the repair) onto the Open States
    profile, survives the people import, a roster run after it, and the next import."""
    conn, store = fresh
    senators = _open_states_senators(conn)
    if repaired:
        monkeypatch.setattr(roster, "_person", _old_person)
    roster.run_roster(conn, FixtureClient(FIXTURES), store, "2025-26", kind="replay")
    monkeypatch.undo()
    if repaired:
        merge_duplicates(conn)
    for family, _, district in MOVED:
        pid = senators[family]
        house = [r for r in _roles(conn, pid) if r[0] == "wa-lower"]
        assert house and all(r[3] == "wa-wslws" for r in house), house
        _daily_people_import(conn, pid, district)
        assert [r for r in _roles(conn, pid) if r[0] == "wa-lower"] == house
        roster.run_roster(conn, FixtureClient(FIXTURES), store, "2025-26", kind="replay")
        settled = _roles(conn, pid)
        assert not _daily_people_import(conn, pid, district)  # nothing left to change
        assert _roles(conn, pid) == settled
        assert [r for r in settled if r[0] == "wa-lower"] == house
        assert [r[0] for r in settled if r[2] is None] == ["wa-upper"]
    assert _senate(conn) == (49, 49)


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[4] / "packages/schema/drizzle").exists(),
    reason="open-core mode: requires app schema",
)
def test_a_followed_duplicate_points_at_the_kept_profile(
    fresh: tuple[Any, LocalRawStore], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A workspace follows the duplicate Hunt profile. The repair cannot delete it (the web
    app owns app.follows), so it keeps it empty with merged_into set, for the profile page to
    send the link on. A second run changes nothing."""
    conn, store = fresh
    senators = _open_states_senators(conn)
    monkeypatch.setattr(roster, "_person", _old_person)
    roster.run_roster(conn, FixtureClient(FIXTURES), store, "2025-26", kind="replay")
    monkeypatch.undo()
    dup = next(p for p in _people(conn, "Hunt") if p != senators["Hunt"])
    name = _rows(conn, "select current_database()")[0][0]
    web = pg8000.dbapi.connect(host=HOST, database=name, user="kestrel", password="kestrel")
    try:  # the web app's own rows, written as the superuser for the test only
        cur = web.cursor()
        cur.execute(
            "insert into app.users (auth_user_id, email) values ('t', 't@example.com') returning id"
        )
        user = cur.fetchone()[0]
        cur.execute(
            "insert into app.workspaces (slug, name, created_by) values ('t', 'T', %s)"
            " returning id",
            (user,),
        )
        cur.execute(
            "insert into app.follows (workspace_id, person_id, added_by) values (%s, %s, %s)",
            (cur.fetchone()[0], dup, user),
        )
        web.commit()
    finally:
        web.close()

    totals, kept = merge_duplicates(conn)
    assert totals["people_kept"] == 1 and totals["people_deleted"] == 1
    assert kept == [dup]
    assert _rows(conn, "select merged_into::text from core.people where id = %s", (dup,)) == [
        (senators["Hunt"],)
    ]
    assert set(_references(conn, dup).values()) == {0}
    assert _senate(conn) == (49, 49)
    state = _state(conn)
    assert merge_duplicates(conn) == (Counter(), [])
    assert _state(conn) == state


def test_dry_run_changes_nothing(
    fresh: tuple[Any, LocalRawStore], monkeypatch: pytest.MonkeyPatch
) -> None:
    conn, store = fresh
    _open_states_senators(conn)
    monkeypatch.setattr(roster, "_person", _old_person)
    roster.run_roster(conn, FixtureClient(FIXTURES), store, "2025-26", kind="replay")
    monkeypatch.undo()
    state = _state(conn)
    totals, _ = merge_duplicates(conn, dry_run=True)
    assert totals["pairs"] == 2
    assert _state(conn) == state
