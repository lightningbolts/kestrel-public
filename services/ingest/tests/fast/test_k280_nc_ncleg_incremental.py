"""K-280 North Carolina live runs fetch only what changed (decision 0358).

The recorded payloads of K-112 (tests/fixtures/nc_ncleg), cut to a day by `nc_fixtures`. No test
calls the live source (rule 14).

Checked here: a run whose feeds show nothing new fetches no bill page; a bill with a new action
is the only bill fetched and writes exactly its new events; the same payloads again write nothing
and keep the stored content hash; the sweep reads one more bill each time it has earned one, in
rotation; a bill with a new action is read once more an hour later; failed bills are retried at
most `RETRY_PER_RUN` a run, fewest attempts first; and while a backfill is open, every other
start is a live run that writes only the bills the backfill already wrote.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.nc_ncleg import live, parse
from kestrel_ingest.adapters.nc_ncleg.live import run_live
from kestrel_ingest.adapters.nc_ncleg.parse import NC, SOURCE
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast import nc_fixtures as nc
from fast.kit import Recorded, ReplayHttp, assert_changes, assert_idempotent, run_events, run_kind
from fast.test_k112_nc_db import BACKFILL_FEEDS, JUNE22, JUNE25, JUNE_EVENTS, LIVE_FEEDS

# A recorded feed cut to no items: the answer for a day range with no action on these bills.
EMPTY_FEED = Recorded(nc.feed("H", date(2026, 6, 20), date(2026, 6, 22), ()), "application/rss+xml")


@dataclass
class QuietFeeds(ReplayHttp):
    """The recorded routes, and an empty action feed for any day range not recorded."""

    def get(
        self, url: str, *, etag: str | None = None, last_modified: str | None = None
    ) -> Response:
        if "ChamberActionsByDay" in url and url not in self.routes:
            self.routes[url] = EMPTY_FEED
        return super().get(url, etag=etag, last_modified=last_modified)


def bill_urls(urls: list[str]) -> list[str]:
    return [u for u in urls if "ChamberActionsByDay" not in u]


def backfill(conn: Any, store: LocalRawStore) -> None:
    result = run_live(conn, nc.replay(date(2026, 6, 22), BACKFILL_FEEDS), store, now=JUNE22)
    assert result is not None and run_kind(conn, result.run_id) == "backfill"


def hashes(conn: Any) -> dict[str, bytes]:
    cur = conn.cursor()
    cur.execute(
        "select source_key, content_hash from core.bill_source_ids where source = %s", (SOURCE,)
    )
    out = {str(k): bytes(h) for k, h in cur.fetchall()}
    conn.commit()
    return out


def edit_cursor(conn: Any, **changes: Any) -> None:
    cursor = load_cursor(conn, SOURCE, NC)
    save_cursor(conn, SOURCE, NC, type(cursor)({**cursor.value, **changes}))


def test_feeds_with_nothing_new_fetch_no_bill_page(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run_live(conn, nc.replay(date(2026, 6, 25), LIVE_FEEDS), store, now=JUNE25)
    # A minute later, as cron would start it: every action id is known, nothing to retry, no
    # recheck due, and a minute earns no sweep bill (3 stored bills a day).
    quiet = nc.replay(date(2026, 6, 25), LIVE_FEEDS)
    result = run_live(conn, quiet, store, now=JUNE25 + timedelta(minutes=1))
    assert_idempotent(conn, result)
    assert bill_urls(quiet.urls) == [], quiet.urls
    assert len(quiet.urls) == 2  # the two chamber feeds
    assert result is not None and result.counts["bills"] == 0


def test_a_changed_bill_is_the_only_one_fetched(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)

    def last_minute() -> None:  # the last run a minute ago, so the sweep has earned nothing
        edit_cursor(conn, checked_at=(JUNE25 - timedelta(minutes=1)).isoformat())

    # June 25, with only HB 83's new actions in the feeds: H34 and S876 stand as on June 22.
    routes = nc.site(date(2026, 6, 22), LIVE_FEEDS)
    routes.update(nc.site(date(2026, 6, 25), LIVE_FEEDS, bills=("H83",)))
    last_minute()
    http = ReplayHttp(routes)
    result = run_live(conn, http, store, now=JUNE25)
    assert_changes(conn, result, [e for e in JUNE_EVENTS if e[0] == "HB 83"])
    h83 = nc.ref("H83")
    # Its history, its page, and the one roll call the backfill had not read (H-722).
    assert bill_urls(http.urls) == [
        parse.history_url(nc.YEAR, h83),
        parse.page_url(nc.YEAR, h83),
        parse.roll_call_url(nc.YEAR, "H", 722),
    ]
    assert result is not None and result.counts["bills_with_new_actions"] == 1

    # The same payloads again: nothing fetched beyond the feeds, nothing written.
    before = hashes(conn)
    again = ReplayHttp(routes)
    result = run_live(conn, again, store, now=JUNE25)
    assert_idempotent(conn, result)
    assert bill_urls(again.urls) == []
    # Forced to fetch HB 83 again (its action ids forgotten), the parse hashes the same and the
    # committer writes nothing (rule 4).
    edit_cursor(conn, seen={})
    forced = ReplayHttp(routes)
    result = run_live(conn, forced, store, now=JUNE25)
    assert_idempotent(conn, result)
    assert parse.page_url(nc.YEAR, h83) in forced.urls
    assert result is not None and result.counts["unchanged"] == 1
    assert hashes(conn) == before


def test_the_sweep_reads_one_earned_bill_a_run_in_rotation(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    routes = nc.site(date(2026, 6, 22), BACKFILL_FEEDS)
    order = []
    # Three stored bills, swept once a day: each 8 hours earns one.
    every = timedelta(hours=8, minutes=1)
    for step in range(1, 5):
        http = QuietFeeds(dict(routes))
        result = run_live(conn, http, store, now=JUNE22 + every * step)
        assert_idempotent(conn, result)
        assert result is not None and result.counts["swept"] == 1
        bills = {u.rsplit("/", 1)[1] for u in bill_urls(http.urls) if "BillLookUp" in u}
        assert len(bills) == 1, http.urls
        order.extend(bills)
        # An unchanged bill costs its history and its page: its roll calls come from the store.
        assert not any("RollCallVoteTranscript" in u for u in http.urls)
    assert order == ["H34", "H83", "S876", "H34"]
    # Two minutes later, nothing is owed.
    http = QuietFeeds(dict(routes))
    run_live(conn, http, store, now=JUNE22 + every * 4 + timedelta(minutes=2))
    assert bill_urls(http.urls) == []


def test_a_bill_with_a_new_action_is_read_once_more_an_hour_later(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    routes = nc.site(date(2026, 6, 22), LIVE_FEEDS)
    routes.update(nc.site(date(2026, 6, 25), LIVE_FEEDS, bills=("H83",)))
    edit_cursor(conn, checked_at=(JUNE25 - timedelta(minutes=1)).isoformat())
    run_live(conn, ReplayHttp(routes), store, now=JUNE25)
    assert set(load_cursor(conn, SOURCE, NC).value["recheck"]) == {"H83"}
    # Before the hour: nothing. Spread out, so the sweep earns nothing either.
    edit_cursor(conn, credit=0.0)
    early = QuietFeeds(dict(routes))
    run_live(conn, early, store, now=JUNE25 + timedelta(minutes=30))
    assert bill_urls(early.urls) == []
    edit_cursor(conn, credit=0.0)
    late = QuietFeeds(dict(routes))
    result = run_live(conn, late, store, now=JUNE25 + timedelta(minutes=61))
    assert_idempotent(conn, result)
    assert result is not None and result.counts["rechecked"] == 1
    assert parse.page_url(nc.YEAR, nc.ref("H83")) in late.urls
    assert load_cursor(conn, SOURCE, NC).value["recheck"] == {}


def test_failed_bills_are_retried_under_the_cap(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "RETRY_PER_RUN", 1)
    backfill(conn, store)
    # Two bills failed earlier runs; their action ids have left the feed window.
    edit_cursor(conn, retry={"H83": {"attempts": 2}, "S876": {"attempts": 1}})
    routes = nc.site(date(2026, 6, 25), LIVE_FEEDS)
    s876 = parse.page_url(nc.YEAR, nc.ref("S876"))
    good = routes[s876]
    routes[s876] = Recorded(b"Service Unavailable", "text/html", status=503)

    first = QuietFeeds(dict(routes))
    result = run_live(conn, first, store, now=JUNE22)
    # One retry a run, fewest attempts first: S876, which fails again.
    assert result is not None and result.status == "partial"
    assert [e["ref"] for e in result.errors] == ["2025/S876"]
    assert result.counts["retry_waiting"] == 1
    assert {u.rsplit("/", 1)[1] for u in bill_urls(first.urls) if "BillLookUp" in u} == {"S876"}
    retry = load_cursor(conn, SOURCE, NC).value["retry"]
    assert retry == {"H83": {"attempts": 2}, "S876": {"attempts": 2}}

    # Tied on attempts, by bill order: H83, written live with its new actions.
    routes[s876] = good
    result = run_live(conn, QuietFeeds(dict(routes)), store, now=JUNE22)
    assert result is not None and result.status == "succeeded"
    assert {e[0] for e in run_events(conn, result.run_id)} == {"HB 83"}
    assert load_cursor(conn, SOURCE, NC).value["retry"] == {"S876": {"attempts": 2}}
    result = run_live(conn, QuietFeeds(dict(routes)), store, now=JUNE22)
    assert result is not None and result.status == "succeeded"
    assert load_cursor(conn, SOURCE, NC).value["retry"] == {}


def test_an_open_backfill_takes_every_other_start(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # One bill a backfill run, as a long first load would stop after its time.
    monkeypatch.setattr(live, "BACKFILL_CHUNK", 1)
    monkeypatch.setattr(live, "BACKFILL_RUN_SECONDS", 0.0)
    june22 = nc.replay(date(2026, 6, 22), BACKFILL_FEEDS)
    first = run_live(conn, june22, store, now=JUNE22)
    assert first is not None and run_kind(conn, first.run_id) == "backfill"
    assert first.counts["bills"] == 1 and first.counts["backfill_left"] == 2

    routes = nc.site(date(2026, 6, 25), LIVE_FEEDS)
    kinds, events = [], []
    for minutes in range(0, 10, 2):
        http = ReplayHttp(dict(routes))
        result = run_live(conn, http, store, now=JUNE25 + timedelta(minutes=minutes))
        assert result is not None and result.status == "succeeded", result.errors
        kinds.append(run_kind(conn, result.run_id))
        events.extend(run_events(conn, result.run_id))
        if kinds[-1] == "live" and len(kinds) == 1:
            # The live run reads only H34, the bill the backfill wrote; it skips the rest.
            pages = {u.rsplit("/", 1)[1] for u in bill_urls(http.urls) if "BillLookUp" in u}
            assert pages == {"H34"}
    assert kinds == ["live", "backfill", "live", "backfill", "live"]
    # HB 34's June 23 to 25 changes fired; HB 83 and SB 876 were written silently (rule 5).
    assert sorted(events) == sorted(e for e in JUNE_EVENTS if e[0] == "HB 34")
    cursor = load_cursor(conn, SOURCE, NC).value
    assert "backfill" not in cursor
    assert set(hashes(conn)) == {"2025/H34", "2025/H83", "2025/S876"}
