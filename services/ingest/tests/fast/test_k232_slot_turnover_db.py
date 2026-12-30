"""K-232 against a scratch database (decision 0310): a first load stops at a saved cursor once
its time is up, gives its connection (and its kc-slot slot) back, and the next start resumes it
as a backfill, with no events, until it is done.

The payload is New Jersey's recorded `DB2026_TEXT.zip` (tests/fixtures/nj_njleg_bills, 41
bills). No test calls the site (rule 14)."""

from __future__ import annotations

from typing import Any

import pytest
from kestrel_ingest.adapters.nj_njleg import bills_live
from kestrel_ingest.adapters.nj_njleg.bills import NJ
from kestrel_ingest.lease import LeasedConnection, OutOfTime
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from wa_wslws.conftest import connect

from fast import kit
from fast.test_k117_nj_bills_db import NOW, after, seed, site


def bills(conn: Any) -> int:
    return kit.count(conn, "select count(*) from core.bills where jurisdiction_id = %s", NJ)


def test_a_first_load_runs_in_chunks_and_resumes_silently(
    conn: Any, scratch_db: str, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(conn)
    monkeypatch.setattr(bills_live, "SAVE_EVERY", 10)
    monkeypatch.setenv("KESTREL_BACKFILL_SECONDS", "0.000001")  # every saved cursor is the end
    starts: list[dict[str, int]] = []
    leases: list[LeasedConnection] = []
    while True:
        held = LeasedConnection(lambda: connect(scratch_db))
        leases.append(held)
        try:
            [result] = bills_live.run_bills(held, site(after()), store, now=NOW)
        except OutOfTime as stop:
            result = stop.result
        finally:
            held.close()
        if not result.counts["stopped_for_time"]:
            break
        starts.append(dict(result.counts))
        assert len(starts) < 10, "the backfill never finished"
    # Ten bills a start; the fifth writes the last bill, and its last saved cursor (the one that
    # stops it) marks the backfill done. The sixth start is the live poll.
    assert [s["changed"] for s in starts] == [10, 10, 10, 10, 1]
    assert [s.get("unchanged", 0) for s in starts] == [0, 10, 20, 30, 40]
    assert "changed" not in result.counts and result.counts["files_unchanged"] == 1
    assert bills(conn) == 41
    assert kit.count(conn, "select count(*) from core.bill_events") == 0
    kinds = "select kind, count(*) from ingest.runs where adapter = %s group by 1"
    cur = conn.cursor()
    cur.execute(kinds, (bills_live.SOURCE,))
    assert dict(cur.fetchall()) == {"backfill": 5, "live": 1}
    conn.commit()
    # Each start closed its connection when it ended.
    assert all(not held.connected for held in leases)


def test_without_a_time_limit_the_first_load_is_one_run(
    conn: Any, scratch_db: str, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(conn)
    monkeypatch.setattr(bills_live, "SAVE_EVERY", 10)
    monkeypatch.setenv("KESTREL_BACKFILL_SECONDS", "0")
    held = LeasedConnection(lambda: connect(scratch_db))
    [result] = bills_live.run_bills(held, site(after()), store, now=NOW)
    held.close()
    assert result.counts["changed"] == 41 and "stopped_for_time" not in result.counts
    assert result.counts["db_connects"] == 1  # no request waited long enough to release
