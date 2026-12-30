"""K-1210 Michigan: a bill the feed names again is read page first (decision 0979).

The feed goes on naming a bill for days after its last action, in every 5-minute build, so the
runner read the same bills in full 12 times an hour. The feed's entry cannot say that nothing
changed: in a month of stored builds, 666 reads found a change behind an entry that had not. The
bill page can. Checked here on the K-111 payloads: an unchanged page costs one request and stores
nothing; a changed page writes exactly the events a full read writes; a change the calls give one
or two builds after the page is still found at that build; only the page's own content counts; a
page that shows no bill is never trusted; a bill that failed is read in full until it is right; and
the daily sweep still reads every recent bill in full.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.mi_legislature import live
from kestrel_ingest.adapters.mi_legislature.fiscal import page_url
from kestrel_ingest.adapters.mi_legislature.live import State, page_hash
from kestrel_ingest.adapters.mi_legislature.parse import FEED_URL, OPS, service_url
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
)
from fast.test_k111_mi_db import (
    FEED_BILLS,
    NOW,
    _name,
    cursor,
    hb4135_before,
    in_session,
    read,
    routes,
    run,
)
from fast.test_k263_mi_gaps import HB4135_EVENTS

BILL = "2025-HB-4135"
PAGE = page_url(_name(BILL))
BEFORE = {BILL: hb4135_before()}
STEP = timedelta(minutes=4)  # inside the feed's window, so no start is a gap
N = len(FEED_BILLS)


def page(edit: Callable[[bytes], bytes] = lambda b: b) -> bytes:
    return edit(read(f"{BILL}-page.html.gz"))


def old_page(body: bytes) -> bytes:
    """The page before the House concurred: other content inside <main>."""
    assert body.count(b"</main>") == 1
    return body.replace(b"</main>", b"<p>before</p></main>")


class Site:
    """The recorded site, a new feed build at each start."""

    def __init__(self, conn: Any, store: LocalRawStore) -> None:
        self.conn, self.store, self.n = conn, store, 0
        in_session(conn)
        assert_silent_backfill(conn, run(conn, self.http(BEFORE, page(old_page)), store, NOW))

    def http(self, override: Any, body: bytes) -> ReplayHttp:
        stamp = f"Thu, 26 Nov 2026 20:{self.n:02d}:30 GMT"
        http = routes(FEED_BILLS, built=stamp, override=override)
        http.routes[FEED_URL] = replace(http.routes[FEED_URL], etag=f'"{self.n}"')
        http.routes[PAGE] = Recorded(body, "text/html")
        return http

    def build(self, override: Any = BEFORE, body: bytes | None = None) -> RunResult:
        self.n += 1
        self.seen = self.http(override, page(old_page) if body is None else body)
        return run(self.conn, self.seen, self.store, NOW + self.n * STEP)

    def settle(self) -> None:
        """The first build reads every bill in full, and so do the next SETTLE_READS."""
        for _ in range(1 + live.SETTLE_READS):
            result = self.build()
            assert_idempotent(self.conn, result)
            assert result.counts["requests"] == 1 + live.FULL_CALLS * N
        assert cursor(self.conn)["settle"] == {}


@pytest.fixture
def site(conn: Any, store: LocalRawStore) -> Site:
    return Site(conn, store)


def test_an_unchanged_page_costs_one_request_and_stores_nothing(site: Site) -> None:
    site.settle()
    result = site.build()
    assert_idempotent(site.conn, result)
    assert result.counts["feed_probed"] == result.counts["feed_same"] == N
    assert result.counts["requests"] == 1 + N
    # Only the new feed build is stored.
    stored = "select count(*) from ingest.raw_objects where run_id = %s"
    assert count(site.conn, stored, result.run_id) == 1
    assert cursor(site.conn)["retry"] == {}


def test_a_changed_page_is_read_in_full_in_the_same_run(site: Site) -> None:
    site.settle()
    result = site.build({}, page())
    assert_changes(site.conn, result, HB4135_EVENTS)
    assert result.counts["feed_same"] == N - 1
    assert result.counts["requests"] == 1 + N + len(OPS)  # the page it read first is used
    assert site.seen.urls.count(PAGE) == 1
    # Rule 3: all five payloads of the changed bill are stored, with the feed.
    stored = "select count(*) from ingest.raw_objects where run_id = %s"
    assert count(site.conn, stored, result.run_id) == 1 + live.FULL_CALLS


@pytest.mark.parametrize("later", range(1, live.SETTLE_READS + 1))
def test_a_change_the_calls_give_after_the_page_is_found(site: Site, later: int) -> None:
    site.settle()
    for _ in range(later):
        assert_idempotent(site.conn, site.build(BEFORE, page()))
    assert_changes(site.conn, site.build({}, page()), HB4135_EVENTS)


def test_the_banner_does_not_count_and_the_content_does(site: Site) -> None:
    site.settle()

    def banner(body: bytes) -> bytes:
        assert body.count(b"<main") == 1
        return old_page(body).replace(b"<main", b"<span>House adjourned until</span><main")

    assert site.build(body=page(banner)).counts["feed_same"] == N
    assert page_hash(page(banner)) == page_hash(page(old_page)) != page_hash(page())


def test_a_page_that_shows_no_bill_is_never_trusted(site: Site) -> None:
    """A maintenance page is the same at every build. The calls still find the change."""
    down = b"<html><main><h1>Down for maintenance</h1></main></html>"
    assert page_hash(down) is None and page_hash(b"") is None
    site.settle()
    for _ in range(live.SETTLE_READS + 2):
        site.build(BEFORE, down)
        assert BILL not in cursor(site.conn)["pages"]
    result = site.build({}, down)
    assert BILL in {str(k) for k in cursor(site.conn)["history"]}
    assert result.counts["feed_probed"] == N - 1
    assert_changes(site.conn, result, HB4135_EVENTS)


def test_a_bill_that_failed_is_read_in_full_until_it_is_right(site: Site) -> None:
    site.settle()
    broken = {BILL: {**BEFORE[BILL], "general": b"<html>busy</html>"}}
    failed = site.build(broken, page())
    assert [e["ref"] for e in failed.errors] == [BILL]
    saved = cursor(site.conn)
    assert BILL in saved["retry"] and BILL not in saved["pages"]
    # The page has not changed since the failed read, and still the bill is read in full.
    assert_changes(site.conn, site.build({}, page()), HB4135_EVENTS)
    assert cursor(site.conn)["retry"] == {}


def test_a_page_that_cannot_be_read_is_reported_and_retried(site: Site) -> None:
    site.settle()
    site.n += 1
    http = site.http(BEFORE, page(old_page))
    http.routes[PAGE] = Recorded(b"", "text/html", status=500)
    result = run(site.conn, http, site.store, NOW + site.n * STEP)
    assert [e["ref"] for e in result.errors] == [BILL]
    assert_changes(site.conn, site.build({}, page()), HB4135_EVENTS)


def test_the_daily_sweep_still_reads_a_bill_whose_page_is_unchanged(site: Site) -> None:
    """The calls change and the page never does: no feed build finds it, the day's sweep does."""
    site.settle()
    http = site.http({}, page(old_page))
    result = run(site.conn, http, site.store, NOW + timedelta(days=1))
    more = run(site.conn, http, site.store, NOW + timedelta(days=1) + STEP)
    assert result.counts["sweep_read"] + more.counts["sweep_read"] == N
    assert http.urls.count(service_url(OPS["general"], _name(BILL))) == 1


def test_the_cursor_keeps_pages_of_recent_bills_only(site: Site) -> None:
    site.settle()
    saved = cursor(site.conn)
    assert set(saved["pages"]) == set(FEED_BILLS) == set(saved["recent"])
    state = State.load({"biennium": "2025-2026", "history": {BILL: "x"}})  # before K-1210
    assert state.pages == {} and state.settle == {}
