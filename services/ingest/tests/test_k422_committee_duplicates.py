"""K-422: one committee row per committee across sources (decision 0480).

- The Open States people repository carries two files for Ohio House Finance (two
  `ocd-organization` ids, one name, one roster): the import keeps one row.
- The Ohio fast adapter then names "Finance" under its own key, in its committees, an action,
  and a hearing: all of them take the stored row, and the same payload twice writes nothing.
- A hearing whose committee key is new but whose name fits a stored committee links to it.
- One name in two chambers, or a subcommittee and a top committee of one name, stay apart.
- The repair command folds three stored copies into the canonical row: seats merge on the
  unique key, hearings, sponsors, and actions move, the copies retire, nothing is deleted, no
  event is written, and a second run changes nothing.

Snapshots and committee files are built in the test; no test calls a live source.
"""

from __future__ import annotations

import io
import os
import tarfile
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

import pg8000.dbapi
import pytest
import yaml
from kestrel_ingest.backfill.rawstore import DirStore, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.people import committees as states
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import CommitResult, commit_snapshot, write_committees
from kestrel_ingest.pipeline.committee_dedupe import fold_jurisdiction
from kestrel_ingest.pipeline.committee_identity import group_of
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import start_run, store_raw
from kestrel_ingest.snapshot import ActionSnap, BillSnapshot, CommitteeSnap, HearingSnap

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
OH = "ocd-jurisdiction/country:us/state:oh/government"
NC = "ocd-jurisdiction/country:us/state:nc/government"
TODAY = date(2026, 11, 27)
TZ = "America/New_York"
FINANCE_A = "ocd-organization/519539ad-d251-42c7-b9b2-3c0e8b2328c0"
FINANCE_B = "ocd-organization/a430e51f-c797-407d-b85d-c41660229b2b"
SENATE_FINANCE = "ocd-organization/00000000-0000-4000-8000-000000000422"
SUB_FINANCE = "ocd-organization/00000000-0000-4000-8000-000000000423"
SOLAR_FINANCE = "oh-solar/cmte_h_finance_1"


def test_groups_split_by_chamber_and_reduce_the_name() -> None:
    assert group_of("oh-lower", "Finance") == group_of("oh-lower", "Committee on Finance")
    assert group_of("oh-lower", "Finance") != group_of("oh-upper", "Finance")
    assert group_of(None, "Ways & Means") == group_of(None, "Ways and Means Committee")


# --- database ---------------------------------------------------------------------------------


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
    name = f"{BASE}_t{uuid.uuid4().hex[:8]}"
    for attempt in range(10):  # the template must have no open connections
        try:
            admin(f"create database {name} template {BASE}")
            break
        except pg8000.dbapi.DatabaseError:
            if attempt == 9:
                raise
            time.sleep(0.5)
    # Local development passwords: docs/decisions/0001-k01-local-database.md
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        for abbr in ("oh", "nc"):
            ensure_state(c, abbr)
        c.commit()
        for jur, ident in ((OH, "136"), (NC, "2025")):
            query(
                c,
                "insert into core.sessions (jurisdiction_id, identifier, name, kind,"
                " bill_numbering, start_date) values (%s, %s, %s, 'biennium', true,"
                " '2025-01-06')",
                jur,
                ident,
                f"{ident} General Assembly",
            )
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> LocalRawStore:
    return LocalRawStore(tmp_path_factory.mktemp("raw"))


def people_archive(docs: list[dict[str, Any]]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for d in docs:
            body = yaml.safe_dump(d).encode()
            chamber = d.get("chamber", "legislature")
            name = d["name"].replace(" ", "-")
            info = tarfile.TarInfo(
                f"people-main/data/oh/committees/{chamber}-{name}-{d['id'][-36:]}.yml"
            )
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    return buf.getvalue()


def committee_doc(org_id: str, name: str, chamber: str, parent: str | None = None) -> dict:
    doc: dict[str, Any] = {
        "id": org_id,
        "jurisdiction": "ocd-jurisdiction/country:us/state:oh/government",
        "classification": "subcommittee" if parent else "committee",
        "name": name,
        "chamber": chamber,
        "sources": [{"url": "https://ohiohouse.gov/committees/finance"}],
        "members": [],
    }
    if parent:
        doc["parent"] = parent
    return doc


def import_people(conn: Any, tmp: Any) -> Run:
    archive = people_archive(
        [
            committee_doc(FINANCE_A, "Finance", "lower"),
            committee_doc(FINANCE_B, "Finance", "lower"),
            committee_doc(SENATE_FINANCE, "Finance", "upper"),
            # The second file's subcommittee, named like a top committee.
            committee_doc(SUB_FINANCE, "Finance", "lower", parent=FINANCE_B),
        ]
    )
    run = Run(conn, "openstates-people-committees", "backfill", commit_every=None)
    raw = record_raw(conn, DirStore(tmp), run.id, run.adapter, states.ARCHIVE, archive)
    states.importer(today=TODAY, states={"oh"})(conn, run, [raw])
    run.finish()
    assert run.errors == []
    conn.commit()
    return run


_bodies = iter(range(1_000_000))


def commit(conn: Any, store: LocalRawStore, snap: BillSnapshot, body: str | None = None) -> Any:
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
                body=(body or f"{snap.source} {next(_bodies)}").encode(),
            ),
        ),
    )
    raw_id = store_raw(conn, store, run_id, raw)["body"]
    conn.commit()
    result: CommitResult = commit_snapshot(
        conn, snap, run_id=run_id, run_kind="live", raw_object_id=raw_id, timezone=TZ
    )
    conn.commit()
    return result


def solar_bill(number: int, hearing_key: str, hearing_committee: str) -> BillSnapshot:
    return BillSnapshot(
        source="oh-solar",
        source_key=f"oh-solar/136/hb{number}",
        jurisdiction_id=OH,
        session_identifier="136",
        bill_type="HB",
        base_number=number,
        identifier=f"HB {number}",
        origin_chamber_id="oh-lower",
        title="Appropriations; make",
        introduced_on=date(2025, 2, 3),
        actions=(
            ActionSnap(
                acted_on=date(2025, 2, 4),
                chamber_id="oh-lower",
                description="Referred to committee",
                classification=("referral-committee",),
                committee_source_key=SOLAR_FINANCE,
            ),
        ),
        committees=(
            CommitteeSnap(source_key=SOLAR_FINANCE, name="Finance", chamber_id="oh-lower"),
        ),
        hearings=(
            HearingSnap(
                source_key=f"oh-solar/hearing/{number}",
                chamber_id="oh-lower",
                committee_source_key=hearing_key,
                committee_name=hearing_committee,
                starts_at=datetime(2025, 2, 11, 14, 0, tzinfo=UTC),
            ),
        ),
    )


def finance_rows(conn: Any, jur: str = OH) -> list[tuple[Any, ...]]:
    return query(
        conn,
        "select id::text, chamber_id, source_key, active, parent_id::text from core.committees"
        " where jurisdiction_id = %s and lower(name) = 'finance' order by source_key",
        jur,
    )


def table_counts(conn: Any) -> dict[str, int]:
    out = {}
    for t in (
        "core.committees",
        "core.committee_members",
        "core.bill_events",
        "core.hearings",
        "core.bill_actions",
        "core.bill_sponsors",
    ):
        ((n,),) = query(conn, f"select count(*) from {t}")
        out[t] = int(n)
    return out


def test_one_finance_across_open_states_files_and_the_fast_adapter(
    conn: Any, store: LocalRawStore, tmp_path: Any
) -> None:
    import_people(conn, tmp_path)
    rows = finance_rows(conn)
    by_key = {r[2]: r for r in rows}
    # The two Open States files are one row; the Senate's Finance and the subcommittee stand.
    assert FINANCE_B not in by_key
    house = by_key[FINANCE_A]
    assert house[1] == "oh-lower" and house[3] is True and house[4] is None
    assert by_key[SENATE_FINANCE][1] == "oh-upper"
    assert by_key[SUB_FINANCE][4] == house[0]  # under the row the second file folded into

    # An import again writes no committee.
    before = table_counts(conn)
    import_people(conn, tmp_path)
    assert table_counts(conn)["core.committees"] == before["core.committees"]

    snap = solar_bill(1, SOLAR_FINANCE, "Finance")
    body = "oh-solar hb1 fixed body"
    commit(conn, store, snap, body)
    rows = finance_rows(conn)
    assert SOLAR_FINANCE not in {r[2] for r in rows}
    active_house = [r for r in rows if r[1] == "oh-lower" and r[4] is None and r[3]]
    assert [r[0] for r in active_house] == [house[0]]
    ((action_committee,),) = query(
        conn,
        "select a.committee_id::text from core.bill_actions a join core.bills b on b.id = a.bill_id"
        " where b.jurisdiction_id = %s and b.identifier = 'HB 1'",
        OH,
    )
    assert action_committee == house[0]
    ((hearing_committee,),) = query(
        conn, "select committee_id::text from core.hearings where source_key = 'oh-solar/hearing/1'"
    )
    assert hearing_committee == house[0]

    # The same payload twice, then a new fetch of it: nothing new.
    after = table_counts(conn)
    commit(conn, store, snap, body)
    commit(conn, store, snap)
    assert table_counts(conn) == after
    cur = conn.cursor()
    assert write_committees(cur, OH, snap.committees, None, 1) == {SOLAR_FINANCE: house[0]}
    conn.commit()
    assert table_counts(conn) == after


def test_a_new_hearing_key_links_the_stored_committee_by_name(
    conn: Any, store: LocalRawStore
) -> None:
    ((stored,),) = query(
        conn, "select id::text from core.committees where source_key = %s", FINANCE_A
    )
    commit(conn, store, solar_bill(2, "oh-solar/cmte_h_fin_new", "House Finance Committee"))
    ((linked,),) = query(
        conn, "select committee_id::text from core.hearings where source_key = 'oh-solar/hearing/2'"
    )
    assert linked == stored
    assert (
        query(conn, "select 1 from core.committees where source_key = 'oh-solar/cmte_h_fin_new'")
        == []
    )


def test_one_name_in_two_chambers_or_a_subcommittee_stays_apart(conn: Any) -> None:
    run_id = start_run(conn, "oh-solar", OH, "live")
    cur = conn.cursor()
    ids = write_committees(
        cur,
        OH,
        [
            CommitteeSnap(
                source_key="oh-solar/cmte_s_finance_1", name="Finance", chamber_id="oh-upper"
            ),
            # A snapshot carries a subcommittee's parent with it.
            CommitteeSnap(source_key=SOLAR_FINANCE, name="Finance", chamber_id="oh-lower"),
            CommitteeSnap(
                source_key="oh-solar/cmte_h_finance_sub",
                name="Finance",
                chamber_id="oh-lower",
                classification="subcommittee",
                parent_source_key=SOLAR_FINANCE,
            ),
        ],
        None,
        run_id,
    )
    conn.commit()
    (senate,) = query(
        conn, "select id::text from core.committees where source_key = %s", SENATE_FINANCE
    )
    (house,) = query(conn, "select id::text from core.committees where source_key = %s", FINANCE_A)
    assert ids["oh-solar/cmte_s_finance_1"] == senate[0] != house[0]
    sub = ids["oh-solar/cmte_h_finance_sub"]
    assert sub not in (senate[0], house[0])
    ((parent,),) = query(conn, "select parent_id::text from core.committees where id = %s", sub)
    assert parent == house[0]  # its parent key resolved to the stored House Finance


# --- the repair --------------------------------------------------------------------------------


def seed_copies(conn: Any) -> tuple[list[str], list[str], str]:
    """Three stored copies of NC House "Pensions": two Open States rows and a fast adapter's,
    with seats (one on both Open States rows), hearings, a sponsor, and an action."""
    ((session,),) = query(conn, "select id::text from core.sessions where jurisdiction_id = %s", NC)
    copies = []
    # Fixed ids: uuid v7 ids made in one millisecond are not in order, and A must be oldest.
    for n, key in enumerate(("ocd-organization/nc-a", "ocd-organization/nc-b", "nc-fast/pensions")):
        ((cid,),) = query(
            conn,
            "insert into core.committees (id, jurisdiction_id, chamber_id, name, kind, source_key)"
            " values (%s, %s, 'nc-lower', 'Pensions', 'policy', %s) returning id::text",
            f"00000000-0000-7000-8000-00000000042{n}",
            NC,
            key,
        )
        copies.append(str(cid))
    people = []
    for name in ("Ann Chair", "Bo Member"):
        ((pid,),) = query(
            conn,
            "insert into core.people (full_name, sort_name) values (%s, %s) returning id::text",
            name,
            name,
        )
        people.append(str(pid))
    a, b, c = copies
    for committee, person, role in (
        (a, people[0], "chair"),
        (b, people[0], "chair"),
        (b, people[1], "member"),
    ):
        query(
            conn,
            "insert into core.committee_members (committee_id, person_id, session_id, role)"
            " values (%s, %s, %s, %s)",
            committee,
            person,
            session,
            role,
        )
    ((bill,),) = query(
        conn,
        "insert into core.bills (session_id, jurisdiction_id, bill_type, base_number, identifier,"
        " origin_chamber_id, title, stage, content_hash, changed_at) values (%s, %s, 'HB', 9,"
        " 'HB 9', 'nc-lower', 'Pensions', 'introduced', '\\x00', now())"
        " returning id::text",
        session,
        NC,
    )
    query(
        conn,
        "insert into core.bill_sponsors (bill_id, name_raw, kind, ordinal, committee_id, entity)"
        " values (%s, 'Pensions Committee', 'primary', 1, %s, 'committee')",
        bill,
        c,
    )
    for n, committee in enumerate((b, c)):
        query(
            conn,
            "insert into core.hearings (jurisdiction_id, session_id, chamber_id, committee_id,"
            " starts_at, source_key, content_hash) values (%s, %s, 'nc-lower', %s, now(), %s,"
            " '\\x00')",
            NC,
            session,
            committee,
            f"nc/k422/hearing/{n}",
        )
    return copies, people, bill


def references(conn: Any, copies: list[str]) -> dict[str, list[str]]:
    return {
        "members": sorted(
            f"{c}:{r}"
            for c, r in query(
                conn,
                "select committee_id::text, role from core.committee_members"
                " where committee_id = any(%s::uuid[])",
                copies,
            )
        ),
        "hearings": sorted(
            str(r[0])
            for r in query(
                conn,
                "select committee_id::text from core.hearings where source_key like 'nc/k422/%%'",
            )
        ),
        "sponsors": sorted(
            str(r[0])
            for r in query(
                conn,
                "select committee_id::text from core.bill_sponsors"
                " where name_raw = 'Pensions Committee'",
            )
        ),
    }


def test_the_repair_folds_three_copies_and_runs_once(conn: Any) -> None:
    copies, _, _ = seed_copies(conn)
    a, b, _ = copies
    before = table_counts(conn)
    counts = fold_jurisdiction(conn.cursor(), NC)
    conn.commit()
    # A has seats and an Open States key, and is the oldest: canonical.
    assert counts["committees_retired"] == 2
    assert counts["committee_members"] == 1  # B's member seat; B's chair seat is A's already
    assert counts["hearings"] == 2
    assert counts["bill_sponsors"] == 1
    refs = references(conn, copies)
    assert refs["hearings"] == [a, a]
    assert refs["sponsors"] == [a]
    assert refs["members"] == sorted([f"{a}:chair", f"{a}:member", f"{b}:chair"])
    active = query(
        conn,
        "select id::text from core.committees where jurisdiction_id = %s and active"
        " and parent_id is null",
        NC,
    )
    assert [r[0] for r in active] == [a]
    after = table_counts(conn)
    assert after == before  # nothing deleted, no event written

    again = fold_jurisdiction(conn.cursor(), NC)
    conn.commit()
    assert sum(again.values()) == 0
    assert references(conn, copies) == refs
    assert table_counts(conn) == after
