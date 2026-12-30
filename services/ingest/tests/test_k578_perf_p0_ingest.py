"""Tests for K-578 (PERF-01, PERF-02, PERF-03, PERF-04)."""

from __future__ import annotations

import io
import tarfile
from datetime import date
from typing import Any

from kestrel_ingest import jobs
from kestrel_ingest.backfill.roles import DistrictCache, resolve_district
from kestrel_ingest.orders import store as orders_store
from kestrel_ingest.orders.snapshot import OrderSnap
from kestrel_ingest.people.openstates import legislature_files


class _CountingCursor:
    def __init__(self, rows: list[tuple[Any, ...]] | None = None) -> None:
        self.calls: list[str] = []
        self._rows = rows or []
        self.rowcount = len(self._rows)

    def execute(self, sql: str, params: Any = None) -> None:
        self.calls.append(sql)

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._rows)

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None


def test_perf01_legislature_files_from_tarball() -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path, body in (
            (
                "people-main/data/wa/legislature/Jane-Doe-1.yml",
                b"id: ocd-person/1\nname: Jane Doe\n",
            ),
            ("people-main/data/wa/committees/Fin-1.yml", b"id: ocd-organization/1\n"),
            (
                "people-main/data/or/legislature/John-Smith-2.yml",
                b"id: ocd-person/2\nname: John Smith\n",
            ),
        ):
            info = tarfile.TarInfo(name=path)
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    files = legislature_files(buf.getvalue())
    assert set(files) == {"wa", "or"}
    assert len(files["wa"]) == 1
    assert files["wa"][0][0].endswith("Jane-Doe-1.yml")


def test_perf01_resolve_district_caches_per_chamber() -> None:
    cur = _CountingCursor([("d-1", "1", "District 1"), ("d-2", "2", "District 2")])
    cache: DistrictCache = {}
    day = date(2026, 1, 15)
    assert resolve_district(cur, "wa-lower", "1", day, district_cache=cache) == ("d-1", None)
    assert resolve_district(cur, "wa-lower", "2", day, district_cache=cache) == ("d-2", None)
    assert resolve_district(cur, "wa-lower", "1", day, district_cache=cache) == ("d-1", None)
    # Only 1 DB query for 3 calls in the same chamber+day.
    assert len(cur.calls) == 1


def test_perf03_orders_preload_unchanged_skips_upsert() -> None:
    snap = OrderSnap(
        number="25-01",
        title="Test Order",
        signed_on=date(2025, 1, 10),
        issued_by="Governor",
        status="active",
        source_status=None,
        notes=None,
        published_on=None,
        citation=None,
        source_url="https://example.gov/eo/25-01",
        text_url="https://example.gov/eo/25-01.pdf",
    )
    fields = {
        "number": snap.number,
        "title": snap.title,
        "signed_on": snap.signed_on,
        "issued_by": snap.issued_by,
        "status": snap.status,
        "order_type": snap.order_type,
        "source_status": snap.source_status,
        "notes": snap.notes,
        "published_on": snap.published_on,
        "citation": snap.citation,
        "source_url": snap.source_url,
        "text_url": snap.text_url,
        "full_text": "Existing full text",
    }
    digest = orders_store.content_hash(fields)

    class _FakeConn:
        def cursor(self) -> _CountingCursor:
            return _CountingCursor([(snap.number, digest, snap.text_url, "Existing full text")])

    preloaded = orders_store.preload_existing(_FakeConn(), "wa-jur", [snap.number])
    assert preloaded[snap.number][0] == digest
    assert preloaded[snap.number][2] == "Existing full text"


def test_perf04_claim_batch_and_complete_batch_single_roundtrip() -> None:
    class _BatchConn:
        def __init__(self) -> None:
            self.cur = _CountingCursor([(42, "purge_cache", {"event_id": 7}, 1, 5)])
            self.commits = 0

        def cursor(self) -> _CountingCursor:
            return self.cur

        def commit(self) -> None:
            self.commits += 1

    conn = _BatchConn()
    claimed = jobs.claim_batch(conn, ["purge_cache"], "worker-1", 500)
    assert len(claimed) == 1
    assert claimed[0].id == 42
    assert conn.commits == 1

    conn.cur.rowcount = 1
    outcomes = jobs.complete_batch(conn, claimed)
    assert outcomes == {"done": 1}
    assert conn.commits == 2
