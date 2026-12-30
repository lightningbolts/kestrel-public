"""K-262: a Colorado live run fetches only what changed (decision 0341).

On the recorded 2026 memorial pages (fixtures/co_leg/README.md, rule 14), through `ReplayHttp`,
which fails on any URL that was not recorded:

* a listing with no change fetches no bill page;
* a changed bill costs its bill page and only the vote pages not already stored, and writes its
  events;
* failed bills are retried at most `RETRY_PER_RUN` a run, and a backfill failure stays silent;
* the sweep fetches a few committed bills a run, in rotation, reading their vote pages back.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.co_leg import live
from kestrel_ingest.adapters.co_leg.parse import CO, SOURCE
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from . import kit
from .co_leg_fixtures import MEMORIAL, bill_url
from .kit import ReplayHttp
from .test_k122_co_leg_db import NOW, SEARCH, before_routes, routes

MEMORIALS = ["HM26-1001", "HM26-1002", "SJM26-001", "SJM26-002", "SJM26-003", "SM26-001"]
BILL_PAGES = {bill_url(b) for b in MEMORIALS}


def run(conn: Any, http: ReplayHttp, store: LocalRawStore, days: float, sweep: int = 0) -> Any:
    return live.run(conn, http, store, NOW + timedelta(days=days), extra=MEMORIAL, sweep=sweep)


def votes(urls: list[str]) -> list[str]:
    return [u for u in urls if "/votes/" in u or "/bill_votes/" in u]


@pytest.fixture
def co(conn: Any) -> Any:
    ensure_state(conn, "co")
    conn.commit()
    return conn


def test_a_listing_with_no_change_fetches_no_bill_page(co: Any, store: LocalRawStore) -> None:
    run(co, ReplayHttp(routes()), store, 0)
    http = ReplayHttp(routes())
    later = run(co, http, store, 1)
    kit.assert_idempotent(co, later)
    assert http.urls == [SEARCH]
    assert not BILL_PAGES & set(http.urls)
    assert later.counts["bills"] == 0 and later.counts["requests"] == 1


def test_a_changed_bill_fetches_its_page_and_new_votes_only(co: Any, store: LocalRawStore) -> None:
    run(co, ReplayHttp(before_routes()), store, 0)
    raw = kit.count(co, "select count(*) from ingest.raw_objects")
    http = ReplayHttp(routes())
    after = run(co, http, store, 1)
    # The search, the two changed bills, and the one roll call posted since (28728). SJM26-002's
    # roll call 28613 is read back from the raw store.
    assert http.urls == [
        SEARCH,
        bill_url("SJM26-002"),
        bill_url("HM26-1002"),
        "https://leg.colorado.gov/bill_votes/28728",
    ]
    assert after.counts["votes_reused"] == 1
    # Raw first (rule 3): everything fetched is stored, and nothing read back is stored again.
    assert kit.count(co, "select count(*) from ingest.raw_objects") == raw + 4
    kit.assert_changes(
        co,
        after,
        [
            ("HM 1002", "action.added"),
            ("HM 1002", "vote.recorded"),
            ("SJM 2", "action.added"),
            ("SJM 2", "stage.changed"),
        ],
    )


def test_a_vote_page_read_back_is_fetched_again_after_reuse_days(
    co: Any, store: LocalRawStore
) -> None:
    run(co, ReplayHttp(before_routes()), store, 0)
    # The pages were fetched more than REUSE_DAYS before the next run.
    cur = co.cursor()
    cur.execute(
        "update ingest.raw_objects set fetched_at = %s",
        (NOW - timedelta(days=live.REUSE_DAYS),),
    )
    co.commit()
    http = ReplayHttp(routes())
    after = run(co, http, store, 1)
    assert "https://leg.colorado.gov/bill_votes/28613" in http.urls
    assert after.counts["votes_reused"] == 0


def test_failed_bills_are_retried_under_a_cap_and_a_backfill_failure_stays_silent(
    co: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """K-254 failed 115 backfill bills, and every live run fetched them all again, every vote
    page included: 1272 pages, 37 minutes. Now a run retries `RETRY_PER_RUN`, fewest attempts
    first, and a bill that failed in the backfill is still written as a backfill."""
    monkeypatch.setattr(live, "RETRY_PER_RUN", 2)
    broken = routes()
    for b in MEMORIALS[:4]:
        del broken[bill_url(b)]
    first = run(co, ReplayHttp(broken), store, 0)
    assert first.status == "partial"
    assert sorted(load_cursor(co, SOURCE, CO).value["retry"]) == MEMORIALS[:4]

    http = ReplayHttp(routes())
    second = run(co, http, store, 1)
    assert second.counts["bills_changed"] == 0
    assert second.counts["bills"] == 2 and second.counts["retries_waiting"] == 2
    assert [u for u in http.urls if u in BILL_PAGES] == [bill_url(b) for b in MEMORIALS[:2]]
    # History: the run is live, but the retried bills are written as a backfill, so no events
    # and so no deliveries (rule 5).
    assert second.status == "succeeded" and second.counts["events"] == 0
    retry = load_cursor(co, SOURCE, CO).value["retry"]
    assert sorted(retry) == MEMORIALS[2:4]

    third = run(co, ReplayHttp(routes()), store, 2)
    assert third.counts["bills"] == 2 and "retries_waiting" not in third.counts
    assert third.status == "succeeded" and third.counts["events"] == 0
    assert kit.count(co, "select count(*) from core.bill_events") == 0
    assert load_cursor(co, SOURCE, CO).value["retry"] == {}
    assert kit.count(co, "select count(*) from core.bills where jurisdiction_id = %s", CO) == 6


def test_the_sweep_fetches_a_few_bills_a_run_in_rotation(co: Any, store: LocalRawStore) -> None:
    run(co, ReplayHttp(routes()), store, 0)
    fetched: list[list[str]] = []
    for day in (1, 2, 3, 4):
        http = ReplayHttp(routes())
        result = run(co, http, store, day, sweep=4)
        kit.assert_idempotent(co, result)
        assert result.counts["bills_swept"] == 4
        # Each swept bill costs its page: its vote pages are read back from the raw store.
        assert votes(http.urls) == []
        fetched.append([u for u in http.urls if u in BILL_PAGES])
    pages = [bill_url(b) for b in MEMORIALS]
    assert fetched == [pages[0:4], pages[4:6] + pages[0:2], pages[2:6], pages[0:4]]
    assert load_cursor(co, SOURCE, CO).value["swept"] == MEMORIALS[3]


def test_the_sweep_catches_a_vote_posted_after_its_action(co: Any, store: LocalRawStore) -> None:
    """HM26-1002's roll call was posted after the bill was read, and the listing shows no new
    action for it, so only the sweep sees it."""
    first = before_routes()
    # The search already shows HM26-1002's last action: the listing will not change.
    first[SEARCH] = routes()[SEARCH]
    first.pop(bill_url("SJM26-002"))
    first[bill_url("SJM26-002")] = routes()[bill_url("SJM26-002")]
    run(co, ReplayHttp(first), store, 0)
    http = ReplayHttp(routes())
    swept = run(co, http, store, 1, sweep=len(MEMORIALS))
    assert swept.counts["bills_changed"] == 0
    assert "https://leg.colorado.gov/bill_votes/28728" in http.urls
    kit.assert_changes(co, swept, [("HM 1002", "action.added"), ("HM 1002", "vote.recorded")])


def test_the_default_sweep_size_follows_the_session(co: Any, store: LocalRawStore) -> None:
    run(co, ReplayHttp(routes()), store, 0)
    out = live.run(co, ReplayHttp(routes()), store, NOW + timedelta(days=1), extra=MEMORIAL)
    assert out.counts["bills_swept"] == min(live.SWEEP_OUT_OF_SESSION, len(MEMORIALS))
