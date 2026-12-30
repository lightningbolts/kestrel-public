"""K-223: Congress CBO cost estimates as link-only fiscal notes, read from stored BILLSTATUS
payloads only (decision 0301). Uses the recorded K-07 BILLSTATUS fixtures."""

from __future__ import annotations

import io
import uuid
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore, record_raw
from kestrel_ingest.backfill.seed import US, ensure_us
from kestrel_ingest.backfill.sources import billstatus_urls
from kestrel_ingest.fiscal import cbo
from test_k07_live_db import DB, HOST, admin_sql

from scripts.testing import scratch_db as scratch_dbs

BILLSTATUS = Path(__file__).parent / "fixtures" / "k07" / "billstatus"
HR4464 = (BILLSTATUS / "BILLSTATUS-119hr4464.xml").read_bytes()
HR9613 = (BILLSTATUS / "BILLSTATUS-119hr9613.xml").read_bytes()
HR1945 = (BILLSTATUS / "BILLSTATUS-119hr1945.xml").read_bytes()
PER_BILL = "https://www.govinfo.gov/bulkdata/BILLSTATUS/119/hr/BILLSTATUS-119hr4464.xml"


def test_estimates_reads_each_cbo_item() -> None:
    bill = cbo.estimates(HR4464)
    assert bill is not None
    assert (bill.congress, bill.bill_type, bill.number) == ("119", "HR", 4464)
    (est,) = bill.estimates
    assert est.url == "https://www.cbo.gov/publication/62871"
    assert est.published_on is not None and est.published_on.isoformat() == "2026-10-20"
    assert est.description.startswith("As ordered reported by the House Committee on the Budget")
    assert cbo.source_key(bill, est) == "119/HR4464/62871"


def test_current_congress() -> None:
    from datetime import date

    assert cbo.current_congress(date(2026, 11, 28)) == 119
    assert cbo.current_congress(date(2027, 1, 4)) == 120


@pytest.fixture
def conn() -> Iterator[Any]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        seed(c)
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


def one(conn: Any, sql: str, *args: Any) -> Any:
    cur = conn.cursor()
    cur.execute(sql, args)
    row = cur.fetchone()
    conn.commit()
    return None if row is None else row[0]


def seed(conn: Any) -> None:
    ensure_us(conn)
    run_id = one(
        conn,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values ('seed', %s, 'backfill', 'succeeded', 't') returning id",
        US,
    )
    session = one(
        conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date) values (%s, '119', '119th Congress', 'regular', true, '2025-01-03')"
        " returning id",
        US,
    )
    for number in (4464, 9613):  # H.R. 1945 is not stored
        one(
            conn,
            "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
            " identifier, title, stage, content_hash, changed_at, last_run_id)"
            " values (%s, %s, 'HR', %s, %s, 'A bill', 'introduced', %s, now(), %s) returning id",
            US,
            session,
            number,
            f"H.R. {number}",
            str(number).encode(),
            run_id,
        )


def store_billstatus(conn: Any, raw_store: DirStore, url: str, payload: bytes) -> None:
    run_id = one(
        conn,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values ('govinfo-billstatus', %s, 'backfill', 'succeeded', 't') returning id",
        US,
    )
    record_raw(conn, raw_store, run_id, cbo.BILLSTATUS_SOURCE, url, payload)
    conn.commit()


def bulk_zip(*files: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for i, f in enumerate(files):
            z.writestr(f"BILLSTATUS-{i}.xml", f)
    return out.getvalue()


def packages(conn: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(
        "select p.source_key, b.base_number, p.parse_status, p.status, p.version_key,"
        " p.published_on::text, p.source_url from core.fiscal_note_packages p"
        " join core.bills b on b.id = p.bill_id where p.source = 'us-cbo' order by p.source_key"
    )
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows


def test_links_come_from_stored_billstatus_only(conn: Any, tmp_path: Path) -> None:
    raw_store = DirStore(tmp_path / "raw")
    store_billstatus(conn, raw_store, billstatus_urls(119)[0], bulk_zip(HR4464, HR9613, HR1945))
    newer = HR4464.replace(b"on September 16, 2026", b"on September 17, 2026")
    store_billstatus(conn, raw_store, PER_BILL, newer)

    run = cbo.run_links(conn, raw_store, [119])
    assert not run.errors
    assert run.counts["bill_not_stored"] == 1  # H.R. 1945
    rows = packages(conn)
    assert [(r[0], r[1], r[2], r[3]) for r in rows] == [
        ("119/HR4464/62871", 4464, "link_only", "published"),
        ("119/HR9613/62843", 9613, "link_only", "published"),
    ]
    # The per-bill file stored after the zip wins.
    assert rows[0][4].endswith("on September 17, 2026")
    assert rows[0][5] == "2026-10-20"
    assert rows[0][6] == "https://www.cbo.gov/publication/62871"
    # Never a parsed note, never an event (decision 0301).
    assert one(conn, "select count(*) from core.fiscal_notes") == 0
    assert one(conn, "select count(*) from core.bill_events") == 0

    changed = one(conn, "select max(changed_at) from core.fiscal_note_packages")
    again = cbo.run_links(conn, raw_store, [119])
    assert not again.errors and again.counts["files"] == 0  # nothing stored since
    assert one(conn, "select max(changed_at) from core.fiscal_note_packages") == changed

    # A newer per-bill file with the same estimate writes nothing (rule 4).
    store_billstatus(conn, raw_store, PER_BILL, newer + b"\n")
    third = cbo.run_links(conn, raw_store, [119])
    assert third.counts["files"] == 1 and third.counts["unchanged"] == 1
    assert one(conn, "select max(changed_at) from core.fiscal_note_packages") == changed
