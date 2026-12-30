"""K-420: Nevada between sessions checks its two bill trees at every idle start and walks every
bill overview once a day (decision 0478).

An idle start reads both houses' bill trees (the run reads them anyway) and only the bills new
to them. The pass through every Overview runs on the first live start of each Pacific day
(`swept_on`). On the K-135 fixtures recorded once from NELIS; ReplayHttp answers only recorded
URLs (rule 14).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from kestrel_ingest.adapters.nv_nelis import endpoints
from kestrel_ingest.adapters.nv_nelis.live import run_live
from kestrel_ingest.adapters.nv_nelis.parse import NV, SOURCE
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from fast.kit import ReplayHttp, assert_idempotent, count, run_events
from fast.nv_nelis_fixtures import KEYS, SLUG, bill_urls, routes
from fast.test_k135_nv_nelis_db import seed

BACKFILL = datetime(2026, 11, 27, 4, 0, tzinfo=UTC)  # 8 PM Pacific, November 26
SWEEP = datetime(2026, 11, 27, 4, 5, tzinfo=UTC)  # the day's first idle start: the pass
CHECK = datetime(2026, 11, 27, 4, 10, tzinfo=UTC)  # the next idle start: the cheap check
NEXT_DAY = datetime(2026, 11, 28, 4, 0, tzinfo=UTC)  # 8 PM Pacific, November 27

SOME = ["AB 1", "SB 10"]
TREES = [endpoints.tree(SLUG, node) for node in endpoints.TREE_NODES.values()]


def run(conn: Any, http: ReplayHttp, store: LocalRawStore, now: datetime) -> Any:
    return run_live(conn, http, store, now=now, slug=SLUG)


def raw_rows(conn: Any) -> int:
    return count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE)


def bills_state(conn: Any) -> str:
    cur = conn.cursor()
    cur.execute(
        "select coalesce(string_agg(b::text, '|' order by b.id), '') from core.bills b"
        " where b.jurisdiction_id = %s",
        (NV,),
    )
    out = str(cur.fetchone()[0])
    conn.commit()
    return out


def swept_today(conn: Any, http: ReplayHttp, store: LocalRawStore) -> None:
    """The backfill out of session, then the day's first idle start, which walks every bill:
    the same overviews, so nothing is written."""
    first = run(conn, http, store, BACKFILL)
    assert first is not None and first.status == "succeeded", first and first.errors
    swept = run(conn, http, store, SWEEP)
    assert_idempotent(conn, swept)
    assert swept.counts["swept"] == len(SOME) and swept.counts["requests"] == 2 + len(SOME)
    assert load_cursor(conn, SOURCE, NV).value["swept_on"] == "2026-11-26"


def test_nevada_runs_at_the_default_idle_pace() -> None:
    assert idle_every(SOURCE) == fast.IDLE


def test_an_idle_start_with_no_change_reads_only_the_two_trees(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    http = routes(SOME)
    swept_today(conn, http, store)
    raw, bills = raw_rows(conn), bills_state(conn)
    http.urls.clear()
    result = run(conn, http, store, CHECK)
    assert_idempotent(conn, result)
    assert result.counts["requests"] == 2 and http.urls == TREES
    assert result.counts["lists_unchanged"] == 2 and result.counts["swept"] == 0
    # Rule 4: nothing but the run log.
    assert raw_rows(conn) == raw and bills_state(conn) == bills


def test_an_idle_start_whose_tree_changed_reads_only_the_new_bill(
    conn: Any, store: LocalRawStore
) -> None:
    """AR 1 appears in the Assembly tree, and AB 1's overview gains a day of history. The idle
    start stores the changed tree and reads AR 1 alone; AB 1 waits for the day's pass."""
    seed(conn)
    swept_today(conn, routes(SOME, as_of={"AB 1": date(2025, 4, 14)}), store)
    http = routes([*SOME, "AR 1"])
    result = run(conn, http, store, CHECK)
    assert result is not None and result.status == "succeeded", result.errors
    assert result.counts["lists_unchanged"] == 1 and result.counts["trees_changed"] == 1
    assert result.counts["swept"] == 0 and result.counts["bills_read"] == 1
    # The trees, then AR 1's tabs and roll calls only: no other bill's overview.
    assert http.urls[:3] == [*TREES, endpoints.tab(SLUG, KEYS["AR 1"], "Overview")]
    assert set(http.urls[2:]) <= set(bill_urls(KEYS["AR 1"]))
    assert len(http.urls) == result.counts["requests"]
    events = run_events(conn, result.run_id)
    assert ("AR 1", "bill.introduced") in events
    assert all(bill == "AR 1" for bill, _ in events)


def test_a_start_a_pacific_day_later_walks_every_bill(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    swept_today(conn, routes(SOME, as_of={"AB 1": date(2025, 4, 14)}), store)
    quiet = run(conn, routes(SOME), store, CHECK)  # AB 1 changed, but no pass today
    assert_idempotent(conn, quiet)
    assert quiet.counts["requests"] == 2
    http = routes(SOME)
    result = run(conn, http, store, NEXT_DAY)
    assert result is not None and result.status == "succeeded", result.errors
    assert result.counts["swept"] == len(SOME) and result.counts["changed"] == 1
    assert http.urls[:2] == TREES
    assert {endpoints.tab(SLUG, KEYS[b], "Overview") for b in SOME} <= set(http.urls)
    events = run_events(conn, result.run_id)
    assert ("AB 1", "action.added") in events
    assert all(bill == "AB 1" for bill, _ in events)
    assert load_cursor(conn, SOURCE, NV).value["swept_on"] == "2026-11-27"
