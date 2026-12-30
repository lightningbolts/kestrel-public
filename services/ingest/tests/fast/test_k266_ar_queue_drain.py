"""K-266 Arkansas bills drain their queue out of session (decision 0348).

Production on 2026-11-28: run 5376 started 11 minutes before K-225's migration added
`core.bill_sponsors.entity` (decision 0328), so its 69 bills failed on `s.entity` and went to
`retry`, and the 240 second budget left 173 more queued. Out of session the runner started once
a day and read about 70 bills a start, so the queue would have taken four days. Now a queued bill
that has not failed yet keeps the runner due at every start; bills that only wait for a retry keep
the idle pace (5 minutes since decision 0461). The scratch database is built from this commit's
migrations, so the retried bills also go through the sponsor matcher's `s.entity` query and
succeed. Same fixtures as K-140; no test calls the site.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.ar_arkleg.bills import AR, SOURCE, recent_url
from kestrel_ingest.adapters.ar_arkleg.bills_live import State, run_bills
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast import test_k140_ar_bills_db as ar
from fast.kit import Recorded, ReplayHttp, assert_changes

QUIET = date(2026, 11, 25)  # out of session, and the list has no lines
NOON = datetime(2026, 11, 25, 18, 0, tzinfo=UTC)


def after_the_failed_run(
    conn: Any, store: LocalRawStore, retry: dict[str, int], ago: timedelta = timedelta(hours=1)
) -> None:
    """The cursor as run 5376 left it: checked `ago` (an hour), bills queued, some failed."""
    ar.backfill(conn, store)
    state = State.load(load_cursor(conn, SOURCE, AR).value)
    state.polled_on = QUIET.isoformat()
    state.checked_at = (NOON - ago).isoformat()
    state.queue = [f"{ar.CODE}/{n}" for n in ("HB1220", "SB16", "HB1464")]
    state.retry = {f"{ar.CODE}/{n}": k for n, k in retry.items()}
    save_cursor(conn, SOURCE, AR, Cursor(state.value()))


def quiet_site() -> ReplayHttp:
    http = ar.site(ar.DAY)  # the bill pages as of 2025-02-12
    http.routes[recent_url(QUIET)] = Recorded(ar.fixture("recent-2026-11-25.html.gz"))
    return http


def test_a_queue_left_by_the_budget_keeps_the_runner_due(conn: Any, store: LocalRawStore) -> None:
    after_the_failed_run(conn, store, {"HB1220": 1})  # HB 1220 failed on s.entity
    result = run_bills(conn, quiet_site(), store, now=NOON)
    assert_changes(
        conn,
        result,
        [
            ("HB 1220", "action.added"),
            ("HB 1220", "action.added"),
            ("SB 16", "action.added"),
            ("SB 16", "bill.enacted"),
            ("SB 16", "stage.changed"),
            ("HB 1464", "action.added"),
            ("HB 1464", "action.added"),
            ("HB 1464", "bill.introduced"),
            ("HB 1464", "stage.changed"),
            ("HB 1464", "version.added"),
            ("HB 1464", "sponsor.changed"),
            ("HB 1464", "sponsor.changed"),
        ],
    )
    state = State.load(load_cursor(conn, SOURCE, AR).value)
    assert state.queue == [] and state.retry == {}
    # The queue is empty: back to the idle pace.
    assert run_bills(conn, quiet_site(), store, now=NOON + timedelta(minutes=2)) is None


def test_bills_that_only_wait_for_a_retry_keep_the_idle_pace(
    conn: Any, store: LocalRawStore
) -> None:
    retry = {"HB1220": 1, "SB16": 1, "HB1464": 1}
    after_the_failed_run(conn, store, retry, ago=timedelta(minutes=2))
    assert run_bills(conn, quiet_site(), store, now=NOON) is None
    state = State.load(load_cursor(conn, SOURCE, AR).value)
    state.checked_at = (NOON - timedelta(days=1)).isoformat()  # the next idle start comes round
    save_cursor(conn, SOURCE, AR, Cursor(state.value()))
    result = run_bills(conn, quiet_site(), store, now=NOON)
    assert result is not None and result.status == "succeeded", result and result.errors
    state = State.load(load_cursor(conn, SOURCE, AR).value)
    assert state.queue == [] and state.retry == {}
