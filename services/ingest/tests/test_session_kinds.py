"""Stored special sessions get kind 'special', quietly (K-96, decision 0116).

Open States leaves some special sessions unclassified (Georgia's 2026_ss) or files them as
primary (Minnesota's 2025s1), and the backfill stored them as 'regular'. `session_kinds` sets
their kind through the normalizer role, the one writer of core (AGENTS.md rule 2). It changes no
bill and records no event (rule 5), and a second run changes nothing.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.openstates import session_kinds
from kestrel_ingest.openstates.backfill import ensure_jurisdiction
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import start_run, store_raw
from kestrel_ingest.snapshot import ActionSnap, BillSnapshot

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_session_kinds_test"
GA, MN, OK = JURISDICTIONS["ga"], JURISDICTIONS["mn"], JURISDICTIONS["ok"]

# (jurisdiction, identifier, name, stored kind, start, end): stored as the backfill stored them.
SESSIONS = (
    (GA, "2025_26", "2025-2026 Regular Session", "biennium", "2025-01-13", "2026-04-02"),
    (GA, "2026_ss", "2026 Special Session", "regular", "2026-06-17", "2026-12-13"),
    (MN, "2025-2026", "2025-2026 Regular Session", "biennium", "2025-01-14", "2026-05-20"),
    (MN, "2025s1", "2025, First Special Session", "regular", "2025-06-08", "2025-12-31"),
    (OK, "2024", "2024 Regular Session", "regular", "2024-02-05", "2024-05-31"),
    (OK, "2024S3", "2024 Third Special Session", "regular", "2024-01-29", "2024-01-30"),
)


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
def conn(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Any]:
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
        for j in (GA, MN, OK):
            ensure_jurisdiction(c, j, {})
        for j, identifier, name, kind, start, end in SESSIONS:
            c.cursor().execute(
                "insert into core.sessions (jurisdiction_id, identifier, name, kind,"
                " bill_numbering, start_date, end_date) values (%s, %s, %s, %s, true,"
                " %s::date, %s::date)",
                (j.id, identifier, name, kind, start, end),
            )
        c.commit()
        _commit_bill(c, LocalRawStore(tmp_path_factory.mktemp("raw")))
        yield c
    finally:
        c.close()
        scratch_dbs.release(SCRATCH)


def _commit_bill(conn: Any, store: LocalRawStore) -> None:
    """One live bill in Georgia's special session, so the session has events to keep."""
    snap = BillSnapshot(
        source="openstates",
        source_key="ocd-bill/ga-ss-1",
        jurisdiction_id=GA.id,
        session_identifier="2026_ss",
        bill_type="HB",
        base_number=1,
        identifier="HB 1",
        title="A bill",
        origin_chamber_id="ga-lower",
        actions=(
            ActionSnap(acted_on=date(2026, 6, 17), chamber_id="ga-lower", description="Read"),
        ),
    )
    run_id = start_run(conn, snap.source, snap.jurisdiction_id, "live")
    raw = RawObject(
        RawRef(snap.source, snap.source_key),
        (
            RawPart(
                name="body",
                url="test://openstates/ga-ss-1",
                fetched_at=datetime.now(UTC),
                http_status=200,
                media_type="application/json",
                body=b"ga 2026_ss HB 1",
            ),
        ),
    )
    raw_id = store_raw(conn, store, run_id, raw)["body"]
    conn.commit()
    commit_snapshot(
        conn, snap, run_id=run_id, run_kind="live", raw_object_id=raw_id, timezone=GA.timezone
    )
    conn.commit()


def kinds(conn: Any) -> dict[tuple[str, str], str]:
    return {
        (abbr, identifier): kind
        for abbr, identifier, kind in query(
            conn,
            "select j.abbr, s.identifier, s.kind from core.sessions s"
            " join core.jurisdictions j on j.id = s.jurisdiction_id",
        )
    }


def counts(conn: Any) -> tuple[Any, ...]:
    """Events, deliveries, and bills, read as the superuser (the normalizer cannot read app)."""
    del conn
    su = pg8000.dbapi.connect(host=HOST, database=SCRATCH, user="kestrel", password="kestrel")
    try:
        return query(
            su,
            "select (select count(*) from core.bill_events), (select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end),"  # noqa: E501
            " (select max(changed_at) from core.bills), (select count(*) from core.bills)",
        )[0]
    finally:
        su.close()


def test_dry_run_changes_nothing(conn: Any) -> None:
    before = kinds(conn)
    fixed = session_kinds.run(conn, dry_run=True)
    assert {(abbr, identifier) for abbr, identifier, _ in fixed} == {
        ("ga", "2026_ss"),
        ("mn", "2025s1"),
        ("ok", "2024S3"),
    }
    assert kinds(conn) == before


def test_special_sessions_become_special_and_write_no_events(conn: Any) -> None:
    before = counts(conn)
    assert before[0] > 0  # the Georgia bill's events are there to keep
    fixed = session_kinds.run(conn)
    assert sorted(fixed) == [
        ("ga", "2026_ss", "regular"),
        ("mn", "2025s1", "regular"),
        ("ok", "2024S3", "regular"),
    ]
    assert kinds(conn) == {
        ("ga", "2025_26"): "biennium",
        ("ga", "2026_ss"): "special",
        ("mn", "2025-2026"): "biennium",
        ("mn", "2025s1"): "special",
        ("ok", "2024"): "regular",
        ("ok", "2024S3"): "special",
    }
    assert counts(conn) == before  # no event, no delivery, no bill changed


def test_a_second_run_changes_nothing(conn: Any) -> None:
    before = counts(conn)
    assert session_kinds.run(conn) == []
    assert counts(conn) == before


def test_main_needs_the_normalizer_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KESTREL_NORMALIZER_DATABASE_URL", raising=False)
    assert session_kinds.main([]) == 2
