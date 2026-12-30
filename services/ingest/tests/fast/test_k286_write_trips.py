"""K-286: storing one bill costs a few round trips, not one per row (decision 0364).

Production reaches the database through the Supabase transaction pooler, 10 to 30 ms a round
trip from the archbox (decision 0340), so the cost of a bill is its round trips. These tests run
the Maine fixtures (tests/fixtures/me_legislature, K-139) through the shared committer on the
connection production uses (`kestrel_ingest.db.Connection`), count the waits on the server
(socket flushes) for each bill, and hold them under a ceiling:

* a changed bill: LD 127 of the live run gains four actions and four roll calls (six stored,
  nine events), LD 323 a governor's action. Before K-286 they took 72 and 22 round trips;
* the same snapshots again, unchanged: 13 and 9 before;
* the whole live run (reads, raw payloads, both bills, the cursor, the run log): 142 before.

The events must still be exactly the ones K-139 expects, so the batched writes, the deferred
writes, and the prefetched reads change the cost and nothing else.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import kestrel_ingest.pipeline.runner as runner
import pg8000.core
import pytest
from kestrel_ingest.adapters.me_legislature.live import run_live
from kestrel_ingest.db import connect
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from wa_wslws.conftest import HOST

from fast.kit import assert_changes, count
from fast.test_k139_me_db import BACKFILL, BACKFILL_AT, LIVE, LIVE_AT, in_session, replay

CHANGED_CEILING = 10  # round trips for one changed bill, its roll calls and events included
UNCHANGED_CEILING = 5  # round trips for one bill whose content hash matched
RUN_CEILING = 50  # the whole live run of two changed bills
EXPECTED = [
    ("LD 127", "action.added"),
    ("LD 127", "action.added"),
    ("LD 127", "action.added"),
    ("LD 127", "action.added"),
    ("LD 127", "stage.changed"),
    ("LD 127", "vote.recorded"),
    ("LD 127", "vote.recorded"),
    ("LD 127", "vote.recorded"),
    ("LD 127", "vote.recorded"),
    ("LD 323", "action.added"),
    ("LD 323", "bill.enacted"),
    ("LD 323", "stage.changed"),
]


class Trips:
    """Socket flushes in all, and for each bill `commit_snapshot` stores."""

    def __init__(self) -> None:
        self.total = 0
        self.current: list[int] | None = None
        self.bills: list[tuple[str, bool, int]] = []  # identifier, changed, round trips
        self.snaps: list[tuple[Any, dict[str, Any]]] = []


@pytest.fixture
def trips(monkeypatch: pytest.MonkeyPatch) -> Trips:
    t = Trips()
    real_flush = pg8000.core._flush
    real_commit = runner.commit_snapshot

    def flush(sock: Any) -> None:
        t.total += 1
        if t.current is not None:
            t.current[0] += 1
        real_flush(sock)

    def commit(conn: Any, snap: Any, **kw: Any) -> Any:
        t.snaps.append((snap, kw))
        t.current = [0]
        try:
            done = real_commit(conn, snap, **kw)
        finally:
            n, t.current = t.current[0], None
        t.bills.append((snap.identifier, done.changed, n))
        return done

    monkeypatch.setattr(pg8000.core, "_flush", flush)
    monkeypatch.setattr(runner, "commit_snapshot", commit)
    return t


@pytest.fixture
def production_conn(scratch_db: str) -> Iterator[Any]:
    c = connect(f"postgres://kestrel_normalizer:kestrel_normalizer@{HOST}:5432/{scratch_db}")
    try:
        yield c
    finally:
        c.close()


def test_a_changed_and_an_unchanged_bill_take_a_few_round_trips(
    production_conn: Any, store: LocalRawStore, trips: Trips
) -> None:
    conn = production_conn
    in_session(conn)
    run_live(conn, replay(*BACKFILL), store, now=BACKFILL_AT)
    trips.bills.clear()
    trips.snaps.clear()

    before = trips.total
    live = run_live(conn, replay(*LIVE), store, now=LIVE_AT)
    run_trips = trips.total - before
    assert_changes(conn, live, EXPECTED)
    assert [(b, changed) for b, changed, _ in trips.bills] == [("LD 127", True), ("LD 323", True)]
    for bill, _, n in trips.bills:
        assert n <= CHANGED_CEILING, f"{bill}: {n} round trips for a changed bill"
    assert run_trips <= RUN_CEILING, f"the live run took {run_trips} round trips"

    # The same snapshots again: nothing changed, nothing is written, a few reads.
    events = count(conn, "select count(*) from core.bill_events")
    trips.bills.clear()
    for snap, kw in list(trips.snaps):
        runner.commit_snapshot(conn, snap, **kw)
    assert [(b, changed) for b, changed, _ in trips.bills] == [
        ("LD 127", False),
        ("LD 323", False),
    ]
    for bill, _, n in trips.bills:
        assert n <= UNCHANGED_CEILING, f"{bill}: {n} round trips for an unchanged bill"
    assert count(conn, "select count(*) from core.bill_events") == events


def test_the_roll_calls_of_a_changed_bill_are_written_whole(
    production_conn: Any, store: LocalRawStore, trips: Trips
) -> None:
    """The batched vote writer stores every roll call of LD 127 the live run read, each with
    its own casts (one per name and position, as the one-vote writer kept them)."""
    conn = production_conn
    in_session(conn)
    run_live(conn, replay(*BACKFILL), store, now=BACKFILL_AT)
    run_live(conn, replay(*LIVE), store, now=LIVE_AT)
    snap = [s for s, _ in trips.snaps if s.identifier == "LD 127"][-1]  # the live run's
    assert len(snap.votes) == 6
    for vote in snap.votes:
        stored = count(
            conn,
            "select count(*) from core.vote_casts c join core.votes v on v.id = c.vote_id"
            " where v.source_key = %s and v.removed_at is null",
            vote.source_key,
        )
        assert stored == len({(c.name_raw, c.position) for c in vote.casts}), vote.source_key
