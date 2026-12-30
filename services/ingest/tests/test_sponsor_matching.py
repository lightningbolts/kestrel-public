"""Sponsors matched to members, for Washington, California, and Illinois (decision 0102).

- Washington: each WSLWS sponsor carries the member Id that roll calls carry, so the committer
  finds the person through core.person_source_ids.
- Open States (California, Illinois): the reader now reads opencivicdata_billsponsorship, and
  the committer finds the person through core.people.ocd_person_id, or else by a name only one
  member of the chamber and session has.
- Rows stored before a person could be matched are linked in place, with no event, and copies
  of one sponsor are removed. A bill that existed with no sponsors gets its first list quietly.

The Open States rows are recorded from the 2026-11 dump (tests/fixtures/openstates); the WSLWS
payload is the recorded 6024 fixture. No test calls a live source.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.adapters.wa_wslws.parse import _sponsors
from kestrel_ingest.openstates.backfill import DumpManifest, backfill_state, ensure_jurisdiction
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.openstates.source import _Chambers, sponsor_snaps
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import CommitResult, commit_snapshot, link_sponsors
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import start_run, store_raw
from kestrel_ingest.snapshot import ActionSnap, BillSnapshot, SponsorSnap

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_sponsor_test"
FIXTURES = Path(__file__).parent / "fixtures"
WA, CA, IL = JURISDICTIONS["wa"], JURISDICTIONS["ca"], JURISDICTIONS["il"]
TZ = "America/Los_Angeles"
MANIFEST = DumpManifest(
    url="https://data.openstates.org/postgres/monthly/2026-11-public.pgdump",
    sha256="00" * 32,
    bytes=1,
    object_key="openstates/postgres/2026-11-public.pgdump",
    fetched_at="2026-11-19T00:00:00+00:00",
)


def os_rows(name: str) -> dict[str, list[dict[str, Any]]]:
    rows: dict[str, list[dict[str, Any]]] = json.loads((FIXTURES / "openstates" / name).read_text())
    return rows


# --- parsing, no database ----------------------------------------------------------------------


def test_wa_sponsors_carry_the_member_id_and_chamber() -> None:
    xml = (FIXTURES / "wa_wslws" / "2025-26" / "6024" / "sponsors.xml").read_bytes()
    first = _sponsors(xml)[0]
    assert (first.name_raw, first.kind, first.source_member_id, first.chamber_id) == (
        "Gildon",
        "primary",
        "29101",
        "wa-upper",
    )


def sponsorship_rows(name: str, identifier: str) -> list[tuple[Any, ...]]:
    rows = os_rows(name)
    (bill_id,) = [b["id"] for b in rows["opencivicdata_bill"] if b["identifier"] == identifier]
    return [
        (s["bill_id"], s["name"], s["primary"], s["person_id"], s["organization_id"])
        for s in rows["opencivicdata_billsponsorship"]
        if s["bill_id"] == bill_id
    ]


def test_openstates_primary_flag_makes_the_primary_sponsor() -> None:
    # California: the author flagged primary is the primary sponsor; another author is not.
    snaps = sponsor_snaps(
        _Chambers(CA, {}), sponsorship_rows("ca_20252026_sponsors.json", "AB 1057")
    )
    assert [(s.name_raw, s.kind, s.ordinal) for s in snaps] == [
        ("Michelle Rodriguez", "primary", 0),
        ("Bains", "cosponsor", 1),
    ]
    assert all(s.ocd_person_id and s.ocd_person_id.startswith("ocd-person/") for s in snaps)


def test_openstates_sponsors_are_ordered_primary_first_then_by_name() -> None:
    snaps = sponsor_snaps(_Chambers(IL, {}), sponsorship_rows("il_104th_sponsors.json", "HB 1016"))
    assert [(s.name_raw, s.kind) for s in snaps] == [
        ("John M. Cabello", "primary"),
        ("Daniel J. Ugaste", "cosponsor"),
        ("Janet Yang Rohr", "cosponsor"),
        ("Tony M. McCombie", "cosponsor"),
    ]
    # Open States matched no person for Ugaste; the committer tries his name.
    assert snaps[1].ocd_person_id is None


# --- the committer -----------------------------------------------------------------------------


def admin(sql: str) -> None:
    conn = pg8000.dbapi.connect(host=HOST, database="postgres", user="kestrel", password="kestrel")
    conn.autocommit = True
    try:
        conn.cursor().execute(sql)
    finally:
        conn.close()


def connect(user: str) -> Any:
    # Local development passwords: docs/decisions/0001-k01-local-database.md
    return pg8000.dbapi.connect(host=HOST, database=SCRATCH, user=user, password=user)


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
    owner = connect("kestrel")
    try:
        cur = owner.cursor()
        cur.execute((FIXTURES / "openstates" / "os_tables.sql").read_text())
        for name in ("ca_20252026_sponsors.json", "il_104th_sponsors.json"):
            for table, records in os_rows(name).items():
                cur.execute(
                    f"insert into os.{table} select * from"
                    f" json_populate_recordset(null::os.{table}, %s::json)",
                    (json.dumps(records),),
                )
        owner.commit()
    finally:
        owner.close()
    c = connect("kestrel_normalizer")
    try:
        for j in (WA, CA, IL):
            ensure_jurisdiction(c, j, {})
        c.cursor().execute(
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
            " start_date, end_date) values (%s, '2025-2026', '2025-2026 Regular Session',"
            " 'biennium', true, '2025-01-13', '2026-03-12') on conflict do nothing",
            (WA.id,),
        )
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(SCRATCH)


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> LocalRawStore:
    return LocalRawStore(tmp_path_factory.mktemp("raw"))


def person(
    conn: Any,
    full_name: str,
    chamber_id: str,
    *,
    ocd_id: str | None = None,
    member_id: str | None = None,
) -> str:
    given, _, family = full_name.partition(" ")
    ((person_id,),) = query(
        conn,
        "insert into core.people (full_name, given_name, family_name, sort_name, ocd_person_id)"
        " values (%s, %s, %s, %s, %s) returning id::text",
        full_name,
        given,
        family,
        f"{family}, {given}",
        ocd_id,
    )
    query(
        conn,
        "insert into core.person_roles (person_id, chamber_id, party, start_date)"
        " values (%s, %s, 'Democratic', '2024-12-02')",
        person_id,
        chamber_id,
    )
    if member_id:
        query(
            conn,
            "insert into core.person_source_ids (source, source_id, person_id)"
            " values ('wa-wslws', %s, %s)",
            member_id,
            person_id,
        )
    return str(person_id)


_bodies = iter(range(1_000_000))


def commit(conn: Any, store: LocalRawStore, snap: BillSnapshot) -> tuple[CommitResult, int]:
    """One live run of the snapshot's source, with its own raw object; returns the run id."""
    run_id = start_run(conn, snap.source, snap.jurisdiction_id, "live")
    raw = RawObject(
        RawRef(snap.source, snap.source_key),
        (
            RawPart(
                name="body",
                url=f"test://{snap.source}/{snap.source_key}",
                fetched_at=datetime.now(UTC),
                http_status=200,
                media_type="application/json",
                body=f"{snap.source} {next(_bodies)}".encode(),
            ),
        ),
    )
    raw_id = store_raw(conn, store, run_id, raw)["body"]
    conn.commit()
    result = commit_snapshot(
        conn, snap, run_id=run_id, run_kind="live", raw_object_id=raw_id, timezone=TZ
    )
    return result, run_id


def wa_snap(number: int, sponsors: tuple[SponsorSnap, ...], title: str = "School safety") -> Any:
    return BillSnapshot(
        source="wa-wslws",
        source_key=f"2025-26/SB {number}",
        jurisdiction_id=WA.id,
        session_identifier="2025-2026",
        bill_type="SB",
        base_number=number,
        identifier=f"SB {number}",
        origin_chamber_id="wa-upper",
        title=title,
        introduced_on=date(2025, 1, 13),
        actions=(
            ActionSnap(
                acted_on=date(2025, 1, 13),
                chamber_id="wa-upper",
                description="First reading, referred to Education.",
                classification=("introduction", "referral-committee"),
            ),
        ),
        sponsors=sponsors,
    )


def sponsors(conn: Any, bill_id: str) -> list[tuple[Any, ...]]:
    return query(
        conn,
        "select id::text, name_raw, kind, person_id::text, added_on from core.bill_sponsors"
        " where bill_id = %s order by ordinal, name_raw, id",
        bill_id,
    )


def sponsor_events(conn: Any, run_id: int) -> list[Any]:
    return query(
        conn,
        "select payload->>'name', payload->>'change' from core.bill_events"
        " where run_id = %s and type = 'sponsor.changed' order by 1",
        run_id,
    )


def test_a_wa_sponsor_is_linked_by_member_id(conn: Any, store: LocalRawStore) -> None:
    gildon = person(conn, "Chris Gildon", "wa-upper", member_id="29101")
    snap = wa_snap(
        7001,
        (
            SponsorSnap(
                name_raw="Gildon",
                kind="primary",
                ordinal=0,
                source_member_id="29101",
                chamber_id="wa-upper",
            ),
            # WSLWS lists some sponsors twice; the bill stores one row.
            SponsorSnap(
                name_raw="Gildon",
                kind="primary",
                ordinal=0,
                source_member_id="29101",
                chamber_id="wa-upper",
            ),
        ),
    )
    result, run_id = commit(conn, store, snap)
    rows = sponsors(conn, result.bill_id)
    assert [(r[1], r[2], r[3]) for r in rows] == [("Gildon", "primary", gildon)]
    # A new bill announces its sponsor, once.
    assert sponsor_events(conn, run_id) == [("Gildon", "add")]


def test_stored_rows_are_linked_in_place_and_copies_go_quietly(
    conn: Any, store: LocalRawStore
) -> None:
    wilson = person(conn, "Claire Wilson", "wa-upper", member_id="29090")
    old = (
        SponsorSnap(name_raw="C. Wilson", kind="primary", ordinal=0),
        SponsorSnap(name_raw="Nobody", kind="cosponsor", ordinal=1),
    )
    result, _ = commit(conn, store, wa_snap(7002, old))
    # The parser before decision 0102 stored a sponsor WSLWS listed twice as two rows.
    query(
        conn,
        "insert into core.bill_sponsors (bill_id, name_raw, kind, ordinal)"
        " values (%s, 'C. Wilson', 'primary', 0)",
        result.bill_id,
    )
    (first_id, *_), *_ = sponsors(conn, result.bill_id)

    new = (
        SponsorSnap(
            name_raw="C. Wilson",
            kind="primary",
            ordinal=0,
            source_member_id="29090",
            chamber_id="wa-upper",
        ),
        SponsorSnap(name_raw="Nobody", kind="cosponsor", ordinal=1, source_member_id="99999"),
    )
    result, run_id = commit(conn, store, wa_snap(7002, new))
    rows = sponsors(conn, result.bill_id)
    assert [(r[1], r[3]) for r in rows] == [("C. Wilson", wilson), ("Nobody", None)]
    assert rows[0][0] == first_id  # the stored row, linked in place
    assert sponsor_events(conn, run_id) == []


def test_first_sponsor_list_of_an_existing_bill_is_quiet(conn: Any, store: LocalRawStore) -> None:
    result, _ = commit(conn, store, wa_snap(7003, ()))
    first = (SponsorSnap(name_raw="Gildon", kind="primary", ordinal=0, source_member_id="29101"),)
    result, run_id = commit(conn, store, wa_snap(7003, first))
    assert [(r[1], r[4]) for r in sponsors(conn, result.bill_id)] == [("Gildon", None)]
    assert sponsor_events(conn, run_id) == []
    # A sponsor added later is news.
    later = (*first, SponsorSnap(name_raw="C. Wilson", kind="cosponsor", ordinal=1))
    result, run_id = commit(conn, store, wa_snap(7003, later))
    assert sponsor_events(conn, run_id) == [("C. Wilson", "add")]


def test_link_sponsors_links_stored_rows_by_a_unique_name(conn: Any, store: LocalRawStore) -> None:
    jessica = person(conn, "Jessica Wilson", "wa-lower")
    stored = (
        SponsorSnap(name_raw="J. Wilson", kind="primary", ordinal=0),
        SponsorSnap(name_raw="Wilson", kind="cosponsor", ordinal=1),  # two Wilsons: nobody
        SponsorSnap(name_raw="Gildon", kind="cosponsor", ordinal=2),
    )
    # Committed with person ids withheld, as rows stored before decision 0102.
    result, _ = commit(conn, store, wa_snap(7004, stored, title="Stored before"))
    query(conn, "update core.bill_sponsors set person_id = null where bill_id = %s", result.bill_id)
    query(
        conn,
        "insert into core.bill_sponsors (bill_id, name_raw, kind, ordinal)"
        " values (%s, 'Gildon', 'cosponsor', 2)",
        result.bill_id,
    )
    (gildon,) = query(
        conn, "select person_id::text from core.person_source_ids where source_id = '29101'"
    )[0]
    before = query(conn, "select count(*) from core.bill_events")

    counts = link_sponsors(conn.cursor(), WA.id)
    conn.commit()
    assert counts["copies_deleted"] >= 1
    rows = {r[1]: r[3] for r in sponsors(conn, result.bill_id)}
    assert rows == {"J. Wilson": jessica, "Wilson": None, "Gildon": gildon}
    assert len(sponsors(conn, result.bill_id)) == 3
    assert query(conn, "select count(*) from core.bill_events") == before


def test_openstates_backfill_loads_and_links_ca_and_il_sponsors(conn: Any) -> None:
    rows = os_rows("ca_20252026_sponsors.json")["opencivicdata_billsponsorship"]
    kalra_ocd = next(s["person_id"] for s in rows if s["name"] == "Kalra")
    kalra = person(conn, "Ash Kalra", "ca-lower", ocd_id=kalra_ocd)
    avila = person(conn, "Anamarie Ávila Farías", "ca-lower")  # no OCD id: matched by name
    il_rows = os_rows("il_104th_sponsors.json")["opencivicdata_billsponsorship"]
    cabello_ocd = next(s["person_id"] for s in il_rows if s["name"] == "John M. Cabello")
    cabello = person(conn, "John M. Cabello", "il-lower", ocd_id=cabello_ocd)
    before = query(conn, "select count(*) from core.bill_events")

    for j in (CA, IL):
        source, target = connect("kestrel_normalizer"), connect("kestrel_normalizer")
        try:
            backfill_state(source, target, j, MANIFEST, "test")
        finally:
            source.close()
            target.close()

    linked = query(
        conn,
        "select b.identifier, s.name_raw, s.kind, s.person_id::text from core.bill_sponsors s"
        " join core.bills b on b.id = s.bill_id where s.person_id is not null"
        " order by 1, 2",
    )
    assert ("AB 1022", "Kalra", "primary", kalra) in linked
    assert ("AB 1232", "Ávila Farías", "primary", avila) in linked
    assert ("HB 1016", "John M. Cabello", "primary", cabello) in linked
    assert ("HB 1026", "John M. Cabello", "primary", cabello) in linked
    ((ca_rows,),) = query(
        conn,
        "select count(*) from core.bill_sponsors s join core.bills b on b.id = s.bill_id"
        " where b.jurisdiction_id = %s",
        CA.id,
    )
    assert ca_rows == len(rows)
    # A backfill announces nothing (AGENTS.md rule 5).
    assert query(conn, "select count(*) from core.bill_events") == before


def test_a_state_loaded_before_sponsors_gets_them_silently(conn: Any) -> None:
    """Decision 0111: a state the backfill loaded before it read sponsors (decision 0102) has
    bills with no sponsor rows and a hash that predates them. --missing-sponsors picks it, and
    only it; the rerun writes the sponsors as a backfill, with no events, and the state is then
    no longer picked."""
    from kestrel_ingest.openstates.backfill import sponsorless_states

    expected = query(
        conn,
        "select b.identifier, s.name_raw, s.kind, s.ordinal from core.bill_sponsors s"
        " join core.bills b on b.id = s.bill_id where b.jurisdiction_id = %s order by 1, 4",
        CA.id,
    )
    assert expected  # the load test above wrote them
    in_ca = "select id from core.bills where jurisdiction_id = %s"
    query(conn, f"delete from core.bill_sponsors where bill_id in ({in_ca})", CA.id)
    query(  # the hash the reader gave before it read sponsors
        conn,
        "update core.bill_source_ids set content_hash = decode('00', 'hex')"
        f" where source = 'openstates' and bill_id in ({in_ca})",
        CA.id,
    )
    before = query(conn, "select count(*) from core.bill_events")
    source, target = connect("kestrel_normalizer"), connect("kestrel_normalizer")
    try:
        assert sponsorless_states(source, target, [CA, IL]) == [CA]
        again = backfill_state(source, target, CA, MANIFEST, "test")
        assert again["events"] == 0 and again["updated"] >= 1
        assert sponsorless_states(source, target, [CA, IL]) == []
    finally:
        source.close()
        target.close()
    after = query(
        conn,
        "select b.identifier, s.name_raw, s.kind, s.ordinal from core.bill_sponsors s"
        " join core.bills b on b.id = s.bill_id where b.jurisdiction_id = %s order by 1, 4",
        CA.id,
    )
    assert after == expected
    assert query(conn, "select count(*) from core.bill_events") == before
