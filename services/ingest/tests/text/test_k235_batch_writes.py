"""K-235 (decision 0313): the text fleet loses no fetch to a lease, and its writers publish many
texts per transaction.

* Writers far slower than the fetchers: every job the fleet claimed is still its own when the
  writer gets to it (the claimer renews the lease of each job it holds), so none is `lost` and
  none is fetched twice.
* A fleet that dies stops renewing: its jobs' leases run out and another worker takes them.
* `publish_texts` writes exactly the rows that one `publish_text` call per text writes, writes
  nothing the second time, and one bad text in a batch leaves the others published.
"""

from __future__ import annotations

import hashlib
import json
import multiprocessing
import os
import signal
import threading
import time
import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.wa_wslws.parse import TZ
from kestrel_ingest.adapters.wa_wslws.replay import FixtureClient, ReplayAdapter
from kestrel_ingest.identity import WA
from kestrel_ingest.jobs import expire_leases
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.reference import ensure_wa
from kestrel_ingest.pipeline.runner import run_refs
from kestrel_ingest.pipeline.runs import finish_run, start_run
from kestrel_ingest.text import fetch
from kestrel_ingest.text.fleet import Fleet, Item
from kestrel_ingest.text.pdf_lines import BillText, PrintedLine
from wa_wslws.conftest import DB, FIXTURES, admin_sql, connect

from scripts.testing import scratch_db as scratch_dbs

from .conftest import TEXT_FIXTURES, FixtureFetcher
from .test_text_jobs import _load_bill, _rows, _versions

# --- no fetch lost to a lease ---------------------------------------------------------------------


class _SlowWriters(Fleet):
    """Each text takes its writer `per_text` seconds before it is published."""

    per_text = 1.0

    def _write_batch(self, conn: Any, items: list[Item]) -> None:
        time.sleep(self.per_text * len(items))
        super()._write_batch(conn, items)


def test_slow_writers_lose_no_fetch_to_a_lease(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    """The writers need several leases' time for what the fetchers hand them at once. Before
    K-235 the leases ran out while the texts waited, the jobs went back to pending and were
    fetched again, and the first writes counted as `lost`."""
    _load_bill(conn, store)
    versions = _versions(conn)
    fetcher = FixtureFetcher()
    lease = timedelta(seconds=2)
    fleet = _SlowWriters(
        lambda: connect(scratch_db),
        store,
        fetcher_for=lambda _host, _pace: fetcher,
        min_interval=0.0,
        writers=1,
        write_batch=1,
        lease=lease,
        expire_every=0.1,
        renew_every=0.2,
    )
    started = time.monotonic()
    counts = fleet.run(until_idle=True)
    # The writing took well over the lease, so a lease left alone would have run out.
    assert time.monotonic() - started > 2 * lease.total_seconds()
    assert counts.get("done") == len(versions)
    assert counts.get("lost", 0) == 0
    assert not any(n for k, n in counts.items() if k.startswith("lease_expired"))
    assert len(fetcher.requests) == len(versions)  # each fetched once
    assert _rows(
        conn,
        "select status, attempts, count(*) from ingest.jobs where kind = 'fetch_text'"
        " group by 1, 2",
    ) == [("done", 1, len(versions))]


def _fleet_that_never_writes(db: str, raw_root: str) -> None:
    """A child process: fetch every job, then hold the texts unwritten until killed."""

    class NeverWrites(Fleet):
        def _write_batch(self, conn: Any, items: list[Item]) -> None:
            threading.Event().wait()

    fetcher = FixtureFetcher()
    NeverWrites(
        lambda: connect(db),
        LocalRawStore(Path(raw_root)),
        fetcher_for=lambda _host, _pace: fetcher,
        min_interval=0.0,
        writers=1,
        lease=timedelta(seconds=4),
        expire_every=0.1,
        renew_every=0.3,
    ).run()


def _wait_for(check: Any, timeout: float = 60.0) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        time.sleep(0.1)


def test_a_fleet_that_dies_leaves_its_jobs_to_another_worker(
    conn: Any, store: LocalRawStore, scratch_db: str, tmp_path: Path
) -> None:
    """The renewal is what keeps a job; a killed fleet renews nothing, so its leases run out as
    before and the next worker publishes the texts."""
    _load_bill(conn, store)
    versions = _versions(conn)
    lease = timedelta(seconds=4)
    ctx = multiprocessing.get_context("spawn")
    child = ctx.Process(target=_fleet_that_never_writes, args=(scratch_db, str(store.root)))
    child.start()
    try:
        fetched = "select count(*) from ingest.raw_objects where source = 'bill-text'"
        _wait_for(lambda: _rows(conn, fetched) == [(len(versions),)])
        # Held past two leases while it waits for a writer, and never taken back or fetched again.
        time.sleep(2 * lease.total_seconds())
        cur = conn.cursor()
        assert expire_leases(cur, ["fetch_text"], lease) == {}
        conn.commit()
        assert _rows(
            conn, "select status, count(*) from ingest.jobs where kind = 'fetch_text' group by 1"
        ) == [("running", len(versions))]
        assert _rows(conn, fetched) == [(len(versions),)]
    finally:
        assert child.pid is not None
        os.kill(child.pid, signal.SIGKILL)
        child.join(10)
    # Dead: no renewal, so the leases run out and the jobs go back to pending.
    time.sleep(lease.total_seconds() + 1)
    cur = conn.cursor()
    assert expire_leases(cur, ["fetch_text"], lease) == {"pending": len(versions)}
    conn.commit()
    counts = Fleet(
        lambda: connect(scratch_db),
        store,
        fetcher_for=lambda _host, _pace: FixtureFetcher(),
        min_interval=0.0,
    ).run(until_idle=True)
    assert counts.get("done") == len(versions)
    assert _rows(
        conn,
        "select count(*) from core.bill_versions v join core.bills b on b.id = v.bill_id"
        " where b.base_number = 1128 and v.text_object_key is null",
    ) == [(0,)]


# --- batched publishing ---------------------------------------------------------------------------

BILLS = [1128, 1710, 5998, 9018]


@pytest.fixture
def twin_dbs(scratch_db: str, store: LocalRawStore) -> Iterator[tuple[str, str]]:
    """Two databases with the same bills and the same row ids: the second is a copy of the
    first, made after the bills are loaded."""
    first = connect(scratch_db)
    try:
        ensure_wa(first, "2025-2026")
        adapter = ReplayAdapter(FixtureClient(FIXTURES))
        run_id = start_run(first, adapter.name, WA, "replay")
        refs = [adapter.ref(n) for n in BILLS]
        result = run_refs(first, adapter, store, run_id, "replay", refs, timezone=TZ)
        finish_run(first, run_id, "succeeded", dict(result.counts), result.errors)
        assert result.errors == []
    finally:
        first.close()
    second = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{second}" template "{scratch_db}"')
    try:
        yield scratch_db, second
    finally:
        scratch_dbs.release(second)


_PARSED: dict[str, BillText] = {}


def _pdf_texts() -> dict[str, tuple[BillText, str]]:
    """The recorded 1128 PDFs read as the job reads them: URL -> (text, raw object key)."""
    manifest = json.loads((TEXT_FIXTURES / "manifest.json").read_text())
    out = {}
    for name, m in sorted(manifest.items()):
        if name not in _PARSED:
            body = (TEXT_FIXTURES / name).read_bytes()
            _PARSED[name] = fetch.read_text(m["url"], body, "application/pdf")
        out[m["url"]] = (_PARSED[name], f"bill-text/{m['sha256']}")
    return out


def _publishes(db: str) -> list[fetch.Publish]:
    """One text for every version of every bill, interleaved across the bills so a batch holds
    several bills and several versions of each. A 1128 version gets its own PDF's text; the
    other bills' versions take the 1128 texts in turn, so they have line maps, sections and
    diffs too."""
    texts = _pdf_texts()
    pool = list(texts.values())
    c = connect(db)
    try:
        rows = _rows(
            c,
            "select v.id::text, v.bill_id::text, v.url, b.base_number,"
            " row_number() over (partition by v.bill_id order by v.ordinal, v.id)"
            " from core.bill_versions v join core.bills b on b.id = v.bill_id"
            " where v.url is not null order by 5, 4",
        )
    finally:
        c.close()
    out = []
    for k, (vid, bill, url, _number, _rank) in enumerate(rows):
        text, key = texts.get(url) or pool[k % len(pool)]
        out.append(
            fetch.Publish(
                bill_id=bill,
                version_id=vid,
                url=url,
                text=text,
                source_object_key=key,
                enactment=url.endswith(".SL.pdf"),
            )
        )
    assert len({p.bill_id for p in out}) >= 3 and len(out) > 2 * len(BILLS)
    return out


_SNAPSHOT = {
    "bills": "select id, content_hash, changed_at from core.bills order by id",
    "versions": "select * from core.bill_versions order by id",
    "line_maps": "select * from core.bill_version_line_maps order by version_id",
    # Section ids are new uuids each time; everything else must match.
    "sections": "select version_id, ordinal, heading, amends_cite, change_kind, body, char_start,"
    " char_end from core.bill_version_sections order by 1, 2",
    "diffs": "select from_version_id, to_version_id, diff_version, words_added, words_removed,"
    " hunks::text from core.bill_version_diffs order by 1, 2",
    "jobs": "select kind, payload::text, dedupe_key, priority, status, attempts, host"
    " from ingest.jobs order by 1, 3, 2",
    "events": "select count(*) from core.bill_events",
    "event_keys": "select count(*) from core.event_keys",
}


def _snapshot(db: str) -> dict[str, list[tuple[Any, ...]]]:
    c = connect(db)
    try:
        return {name: _rows(c, sql) for name, sql in _SNAPSHOT.items()}
    finally:
        c.close()


def _outcome(r: Any) -> Any:
    return (type(r).__name__, str(r)) if isinstance(r, Exception) else r


def _one_by_one(db: str, store: Any, items: list[fetch.Publish]) -> list[Any]:
    c = connect(db)
    out: list[Any] = []
    try:
        for p in items:
            try:
                out.append(
                    fetch.publish_text(
                        c,
                        store,
                        bill_id=p.bill_id,
                        version_id=p.version_id,
                        url=p.url,
                        text=p.text,
                        source_object_key=p.source_object_key,
                        enactment=p.enactment,
                    )
                )
            except Exception as e:  # noqa: BLE001 - compared with the batch's outcome
                out.append(e)
    finally:
        c.close()
    return out


def _batched(db: str, store: Any, items: list[fetch.Publish]) -> list[Any]:
    c = connect(db)
    try:
        return list(fetch.publish_texts(c, store, items))
    finally:
        c.close()


def test_a_batch_writes_what_one_publish_per_text_writes(
    twin_dbs: tuple[str, str], store: LocalRawStore
) -> None:
    one, batch = twin_dbs
    before = _snapshot(one)
    assert before == _snapshot(batch)
    items = _publishes(one)
    singles = _one_by_one(one, store, items)
    assert all(isinstance(r, fetch.FetchResult) and r.fetched for r in singles)
    assert sum(r.diffs for r in singles) > 0
    batched = _batched(batch, store, items)
    assert [_outcome(r) for r in batched] == [_outcome(r) for r in singles]
    after = _snapshot(batch)
    assert after == _snapshot(one)
    # Text writes no event (rules 4 and 5) and leaves every bill's hash and changed_at alone.
    assert after["events"] == before["events"] and after["bills"] == before["bills"]
    assert after["sections"] and after["line_maps"] and after["diffs"]

    # The same texts again write nothing.
    again = _batched(batch, store, items)
    assert all(isinstance(r, fetch.FetchResult) and not r.fetched for r in again)
    assert _snapshot(batch) == after


class _Refuses:
    """The text store, refusing one text."""

    def __init__(self, store: LocalRawStore, key: str) -> None:
        self.store, self.key = store, key

    def put(self, key: str, body: bytes, media_type: str | None = None) -> None:
        if key == self.key:
            raise RuntimeError("R2 PUT: HTTP 503")
        self.store.put(key, body, media_type)

    def get(self, key: str) -> bytes:
        return self.store.get(key)


def test_one_bad_text_in_a_batch_leaves_the_others_published(
    twin_dbs: tuple[str, str], store: LocalRawStore
) -> None:
    """A text the database refuses (a page number past smallint) fails the batch's statement;
    the batch falls back to one text at a time, so only that text fails. A text the store
    refuses fails before any write. The outcomes and the rows match one publish per text."""
    one, batch = twin_dbs
    items = _publishes(one)
    bad_db = items[1]
    lines = tuple(
        PrintedLine(40000, ln.line, ln.text, ln.char_start, ln.char_end) for ln in bad_db.text.lines
    )
    assert lines
    items[1] = replace(bad_db, text=BillText(bad_db.text.text + "\nUnique.", lines, 1))
    refused = replace(items[2], text=BillText(items[2].text.text + "\nRefused.", (), None))
    items[2] = refused
    key = fetch.text_key(hashlib.sha256(refused.text.text.encode("utf-8")).digest())
    refusing = _Refuses(store, key)

    singles = _one_by_one(one, refusing, items)
    batched = _batched(batch, refusing, items)
    assert [k for k, r in enumerate(batched) if isinstance(r, Exception)] == [1, 2]
    assert "out of range" in str(batched[1]) and "503" in str(batched[2])
    assert [_outcome(r) for r in batched] == [_outcome(r) for r in singles]
    after = _snapshot(batch)
    assert after == _snapshot(one)
    c = connect(batch)
    try:
        assert _rows(
            c,
            "select count(*) from core.bill_versions where text_sha256 is not null"
            " and id = any(%s::uuid[])",
            ([items[1].version_id, items[2].version_id],),
        ) == [(0,)]
        assert _rows(
            c, "select count(*) from core.bill_versions where text_sha256 is not null"
        ) == [(len(items) - 2,)]
    finally:
        c.close()
