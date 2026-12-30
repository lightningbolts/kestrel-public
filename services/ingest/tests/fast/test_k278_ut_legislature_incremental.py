"""K-278 Utah live runs read only the bills that are due (decision 0356).

The payloads are the K-132 recordings (tests/fixtures/ut_legislature/README.md), served as each
bill stood at a time, through the K-132 test helpers. No test calls the site (rule 14).

* A run whose change list shows nothing new, with no bill due, reads the listing and no bill.
* A bill on a floor calendar is due every run; it is fetched, and writes exactly its new events.
* The same payloads again write nothing.
* The sweep reads the bills checked longest ago, a few a run, and catches a change no list
  shows. A filed bill is swept at most every three days.
* A bill that failed in the backfill is retried a few a run, and is still written silently.
* A live run starts no bill after its time budget, and the bills it did not reach stay due.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.ut_legislature import live as ut_live
from kestrel_ingest.adapters.ut_legislature.live import (
    CYCLE_REQUESTS,
    HOT,
    MAX_ATTEMPTS,
    State,
    plan,
)
from kestrel_ingest.adapters.ut_legislature.parse import bill_url, listing_url
from kestrel_ingest.pipeline.runs import load_cursor

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)
from fast.test_k132_ut_legislature_db import (
    BILLS,
    SESSION,
    T0,
    T1,
    bill_at,
    routes,
    run,
)

QUIET = datetime(2026, 3, 2, 9, 0)  # Mountain: no fixture bill but S.B. 296 has moved lately
# S.B. 296 sits on a floor calendar then, and H.B. 3 is not numbered until March 6.
CALM = [n for n in BILLS if n not in ("SB0296", "HB0003")]


def bills_read(http: ReplayHttp) -> list[str]:
    return [u.rsplit("/", 1)[1].removesuffix(".json") for u in http.urls if u.endswith(".json")]


def cursor(conn: Any) -> dict[str, Any]:
    from kestrel_ingest.adapters.ut_legislature.parse import SOURCE, UT

    return load_cursor(conn, SOURCE, UT).value


class Clock:
    """A monotonic clock that moves `step` seconds each time it is read."""

    def __init__(self, step: float) -> None:
        self.t = 0.0
        self.step = step

    def __call__(self) -> float:
        self.t += self.step
        return self.t


# --- the listing and the due bills ------------------------------------------------------------


def test_a_listing_with_no_change_fetches_no_bill_page(conn: Any, store: Any) -> None:
    assert_silent_backfill(conn, run(conn, store, QUIET, ReplayHttp(routes(QUIET, CALM))))
    http = ReplayHttp(routes(QUIET, CALM))
    result = run(conn, store, QUIET + timedelta(minutes=61), http, sweep=0)
    assert_idempotent(conn, result)
    assert http.urls == [listing_url(SESSION)]  # one request: the hourly listing
    assert result is not None and result.counts["requests"] == 1
    assert result.counts["changed"] == 0 and result.counts["watch"] == 0


def test_nothing_due_and_no_listing_due_makes_no_request(conn: Any, store: Any) -> None:
    run(conn, store, QUIET, ReplayHttp(routes(QUIET, CALM)))
    http = ReplayHttp(routes(QUIET, CALM))
    result = run(conn, store, QUIET + timedelta(minutes=5), http, sweep=0)
    assert result is not None and http.urls == [] and result.counts["requests"] == 0


def test_a_changed_bill_is_fetched_and_writes_exactly_its_new_events(conn: Any, store: Any) -> None:
    run(conn, store, T0, ReplayHttp(routes(T0)))
    http = ReplayHttp(routes(T1))
    result = run(conn, store, T1, http, sweep=0)
    # S.B. 296 is on the House 3rd Reading Calendar: due every run. Nothing else is due.
    assert bills_read(http) == ["SB0296"]
    assert_changes(
        conn,
        result,
        [
            ("SB 296", "action.added"),  # House/ 3rd reading
            ("SB 296", "action.added"),  # House/ floor amendment
            ("SB 296", "action.added"),  # House/ passed 3rd reading
            ("SB 296", "action.added"),  # House/ to Senate
            ("SB 296", "stage.changed"),
            ("SB 296", "vote.recorded"),  # 63-0-12
        ],
    )


def test_a_second_run_over_the_same_payloads_writes_nothing(conn: Any, store: Any) -> None:
    run(conn, store, T0, ReplayHttp(routes(T0)))
    run(conn, store, T1, ReplayHttp(routes(T1)), sweep=0)
    # New ETags on the same bodies: each bill read is fetched, stored and committed again.
    http = ReplayHttp(routes(T1, salt="again"))
    result = run(conn, store, T1 + timedelta(minutes=5), http)
    assert_idempotent(conn, result)
    assert result is not None and result.counts["changed"] == 0
    assert result.counts["unchanged"] == len(bills_read(http)) >= 1
    # And with the same ETags, every bill read costs a 304 and stores nothing.
    raw = count(conn, "select count(*) from ingest.raw_objects")
    http = ReplayHttp(routes(T1, salt="again"))
    result = run(conn, store, T1 + timedelta(minutes=10), http)
    assert_idempotent(conn, result)
    assert result is not None and result.counts["not_modified"] == len(bills_read(http)) >= 1
    assert count(conn, "select count(*) from ingest.raw_objects") == raw


# --- the sweep ----------------------------------------------------------------------------------


def test_the_sweep_rotates_through_the_bills_checked_longest_ago(conn: Any, store: Any) -> None:
    run(conn, store, QUIET, ReplayHttp(routes(QUIET, CALM)))
    # H.B. 1 and S.B. 37 are open; H.B. 5, H.J.R. 1, H.R. 1 and H.C.R. 1 are filed.
    first = ReplayHttp(routes(QUIET, CALM))
    run(conn, store, QUIET + timedelta(minutes=5), first, sweep=1)
    second = ReplayHttp(routes(QUIET, CALM))
    run(conn, store, QUIET + timedelta(minutes=10), second, sweep=1)
    third = ReplayHttp(routes(QUIET, CALM))
    run(conn, store, QUIET + timedelta(minutes=15), third, sweep=1)
    assert [bills_read(first), bills_read(second), bills_read(third)] == [
        ["HB0001"],
        ["SB0037"],
        ["HB0001"],  # filed bills wait three days; the open ones go round
    ]
    # Three days on, the filed bills are swept too, checked longest ago first.
    later = ReplayHttp(routes(QUIET, CALM))
    run(conn, store, QUIET + timedelta(days=3, minutes=5), later, sweep=6)
    assert set(bills_read(later)) == set(CALM)


def test_the_sweep_catches_a_change_no_list_shows(conn: Any, store: Any) -> None:
    run(conn, store, QUIET, ReplayHttp(routes(QUIET, CALM)))
    # H.B. 1's title is corrected with no action and no new version: only the sweep sees it.
    data = json.loads(bill_at("HB0001", QUIET) or b"")
    data["shortTitle"] = "Public Education Base Budget Amendments (corrected)"
    changed = routes(QUIET, CALM)
    changed[bill_url(SESSION, "HB0001")] = Recorded(json.dumps(data).encode(), etag='"new"')
    http = ReplayHttp(changed)
    result = run(conn, store, QUIET + timedelta(minutes=5), http, sweep=1)
    assert bills_read(http) == ["HB0001"]
    assert result is not None and result.counts["changed"] == 1
    cur = conn.cursor()
    cur.execute("select title from core.bills where identifier = 'HB 1'")
    assert cur.fetchone()[0].endswith("(corrected)")
    conn.commit()


# --- retries ------------------------------------------------------------------------------------


@pytest.fixture
def two_retries(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(ut_live, "RETRY_PER_RUN", 2)
    yield


def test_a_failed_bill_is_retried_under_its_cap_and_stays_silent(
    conn: Any, store: Any, two_retries: None
) -> None:
    broken = routes(T0)
    failing = ["HB0005", "HJR001", "HR0001"]
    for n in failing:
        broken[bill_url(SESSION, n)] = Recorded(b"", status=503)
    result = run(conn, store, T0, ReplayHttp(broken))
    assert result is not None and result.status == "partial"
    state = cursor(conn)
    assert sorted(state["retry"]) == sorted(failing) and sorted(state["silent"]) == failing

    # The next run retries two (fewest attempts, then bill number); the third waits.
    http = ReplayHttp(routes(T0))
    result = run(conn, store, T0 + timedelta(minutes=5), http, sweep=0)
    assert result is not None
    assert [n for n in bills_read(http) if n in failing] == ["HB0005", "HJR001"]
    assert result.counts["retries_waiting"] == 1
    # They committed as a backfill: their history raises no event (rule 5).
    assert run_events(conn, result.run_id) == []
    state = cursor(conn)
    assert state["retry"] == {"HR0001": 1} and state["silent"] == ["HR0001"]

    http = ReplayHttp(routes(T0))
    result = run(conn, store, T0 + timedelta(minutes=10), http, sweep=0)
    assert result is not None and "HR0001" in bills_read(http)
    assert run_events(conn, result.run_id) == []
    assert cursor(conn)["retry"] == {} and cursor(conn)["silent"] == []


def test_a_bill_that_keeps_failing_is_dropped_after_its_attempts(conn: Any, store: Any) -> None:
    run(conn, store, T0, ReplayHttp(routes(T0)))
    broken = routes(T1)
    broken[bill_url(SESSION, "SB0296")] = Recorded(b"", status=500)
    for i in range(MAX_ATTEMPTS):
        result = run(conn, store, T1 + timedelta(minutes=5 * i), ReplayHttp(broken), sweep=0)
        assert result is not None and result.status == "partial"
    assert "SB0296" not in cursor(conn)["retry"]
    assert any("gave up" in e["error"] for e in result.errors)


# --- time ---------------------------------------------------------------------------------------


def test_a_live_run_stops_on_time_and_the_rest_stay_due(conn: Any, store: Any) -> None:
    run(conn, store, QUIET, ReplayHttp(routes(QUIET, CALM)))
    # Each clock read is 150 seconds on: the run starts one bill inside its 240 seconds.
    http = ReplayHttp(routes(QUIET, CALM))
    result = run(conn, store, QUIET + timedelta(minutes=5), http, sweep=6, clock=Clock(150))
    assert result is not None and result.counts["stopped_early"] == 1
    assert bills_read(http) == ["HB0001"]
    # S.B. 37, not reached, is now the bill checked longest ago: the next run reads it first.
    http = ReplayHttp(routes(QUIET, CALM))
    run(conn, store, QUIET + timedelta(minutes=10), http, sweep=6)
    assert bills_read(http) == ["SB0037", "HB0001"]


# --- the plan, without a database -----------------------------------------------------------------

NOW = datetime(2026, 2, 17, 18, 0, tzinfo=UTC)  # 11:00 Mountain, a floor day
TODAY = date(2026, 2, 17)


def synthetic(n: int, **hint: Any) -> dict[str, dict[str, Any]]:
    return {f"HB{i:04d}": dict(hint) for i in range(1, n + 1)}


def test_the_plan_reads_only_due_bills_and_stays_in_budget() -> None:
    seen_now = (NOW - timedelta(minutes=5)).isoformat()
    long_ago = (NOW - timedelta(days=2)).isoformat()
    bills = {
        **{k: {**v, "seen": seen_now} for k, v in synthetic(40, cal=True).items()},
        **{
            f"SB{i:04d}": {"last": "2026-01-20 10:00:00.000", "seen": long_ago}
            for i in range(1, 900)
        },
    }
    state = State(session="2026GS", bills=bills, checked_at=seen_now)
    picks = plan(
        state, now=NOW, today=TODAY, budget=CYCLE_REQUESTS, queued=set(), watched=[], sweep=4
    )
    assert len(picks.bills) == CYCLE_REQUESTS
    assert len(picks.due) == CYCLE_REQUESTS - 4 and picks.waiting == 40 - (CYCLE_REQUESTS - 4)
    assert len(picks.sweep) == 4 and all(n.startswith("SB") for n in picks.sweep)


def test_the_most_overdue_bill_comes_first() -> None:
    bills = {
        "HB0001": {"cal": True, "seen": (NOW - timedelta(minutes=6)).isoformat()},
        "HB0002": {"cal": True, "seen": (NOW - timedelta(minutes=30)).isoformat()},
        "HB0003": {"last": "2026-02-17 10:30:00.000", "seen": (NOW - HOT).isoformat()},
        "HB0004": {"seen": (NOW - timedelta(minutes=12)).isoformat()},  # watched
    }
    state = State(session="2026GS", bills=bills)
    picks = plan(state, now=NOW, today=TODAY, budget=20, queued=set(), watched=["HB0004"], sweep=0)
    # 30/5, then 12/10 and 6/5 (both 1.2, by number); H.B. 3 (15 minutes) is not due.
    assert picks.due == ["HB0002", "HB0001", "HB0004"]


def test_queued_and_retried_bills_keep_their_share() -> None:
    bills = {k: {**v, "seen": None} for k, v in synthetic(50, cal=True).items()}
    state = State(session="2026GS", bills=bills, retry={"SB0001": 2}, queue=["SB0002"])
    picks = plan(state, now=NOW, today=TODAY, budget=20, queued={"SB0003"}, watched=[], sweep=4)
    assert picks.retry == ["SB0001"] and picks.queue == ["SB0002", "SB0003"]
    assert len(picks.due) == 17 and picks.sweep == []
