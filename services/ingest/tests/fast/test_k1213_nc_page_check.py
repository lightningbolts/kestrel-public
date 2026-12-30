"""K-1213 North Carolina's sweep reads a bill's page first (decision 0983).

The recorded payloads of K-112, cut to a day by `nc_fixtures`. No test calls the live source.

Checked here: once a bill's page has been read in full and has not changed since, the sweep costs
one request for it and stores nothing; a changed page is read in full in the same run, writes the
events a full read writes, and is read in full once more; every bill is read in full again after
`FULL_EVERY`; a bill that failed is not taken as read; a new parser version reads all in full; and
a bill with a new action is always read in full.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.nc_ncleg import live, parse
from kestrel_ingest.adapters.nc_ncleg.live import PAGES_CURSOR, run_live
from kestrel_ingest.adapters.nc_ncleg.parse import NC, SOURCE
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from fast import nc_fixtures as nc
from fast.kit import Recorded, assert_idempotent, count, run_events
from fast.test_k112_nc_db import BACKFILL_FEEDS, JUNE22, JUNE_EVENTS
from fast.test_k280_nc_ncleg_incremental import QuietFeeds, backfill, edit_cursor

DAY = timedelta(days=1)


def june(day: int) -> dict[str, Recorded]:
    return nc.site(date(2026, 6, day), BACKFILL_FEEDS)


def sweep(
    conn: Any, store: LocalRawStore, routes: dict[str, Recorded], now: datetime
) -> tuple[Any, list[str]]:
    """A run that has earned all three stored bills. Returns it and the bills' own requests."""
    http = QuietFeeds(dict(routes))
    result = run_live(conn, http, store, now=now)
    assert result is not None and result.counts["swept"] == 3
    return result, [u for u in http.urls if "ChamberActionsByDay" not in u]


def full(urls: list[str]) -> set[str]:
    return {u.split("/")[-2] for u in urls if "BillHistory" in u}


def settle(conn: Any, store: LocalRawStore) -> datetime:
    backfill(conn, store)
    result, urls = sweep(conn, store, june(22), JUNE22 + DAY)
    assert_idempotent(conn, result)
    assert full(urls) == {"H34", "H83", "S876"}  # the one repeat after the first read
    return JUNE22 + DAY


def test_an_unchanged_page_costs_one_request_and_stores_nothing(
    conn: Any, store: LocalRawStore
) -> None:
    now = settle(conn, store)
    cursor = load_cursor(conn, PAGES_CURSOR, NC).value
    stored = count(conn, "select count(*) from ingest.raw_objects where url like '%/BillLookUp/%'")
    result, urls = sweep(conn, store, june(22), now + DAY)
    assert result.status == "succeeded", result.errors
    assert urls == [parse.page_url(nc.YEAR, nc.ref(c)) for c in ("H34", "H83", "S876")]
    assert result.counts["swept_same"] == 3
    assert (
        count(conn, "select count(*) from ingest.raw_objects where url like '%/BillLookUp/%'")
        == stored
    )
    assert load_cursor(conn, PAGES_CURSOR, NC).value == cursor


def test_a_changed_page_is_read_in_full_at_once_and_once_more(
    conn: Any, store: LocalRawStore
) -> None:
    now = settle(conn, store)
    # HB 83 as on June 25, with nothing in the feeds: only the sweep can see it.
    routes = {**june(22), **nc.site(date(2026, 6, 25), BACKFILL_FEEDS, bills=("H83",))}
    result, urls = sweep(conn, store, routes, now + DAY)
    assert result.status == "succeeded", result.errors
    assert full(urls) == {"H83"} and result.counts["swept_same"] == 2
    assert urls.count(parse.page_url(nc.YEAR, nc.ref("H83"))) == 1  # not asked for twice
    assert sorted(run_events(conn, result.run_id)) == sorted(
        e for e in JUNE_EVENTS if e[0] == "HB 83"
    )
    again, urls = sweep(conn, store, routes, now + 2 * DAY)
    assert_idempotent(conn, again)
    assert full(urls) == {"H83"}
    assert full(sweep(conn, store, routes, now + 3 * DAY)[1]) == set()


def test_every_bill_is_read_in_full_each_week(conn: Any, store: LocalRawStore) -> None:
    now = settle(conn, store)
    seen = [len(full(sweep(conn, store, june(22), now + n * DAY)[1])) for n in range(1, 9)]
    assert seen == [0, 0, 0, 0, 0, 0, 3, 0]


def test_a_failed_bill_is_not_taken_as_read(conn: Any, store: LocalRawStore) -> None:
    now = settle(conn, store)
    routes = {**june(22), **nc.site(date(2026, 6, 25), BACKFILL_FEEDS, bills=("H83",))}
    broken = dict(routes)
    history = parse.history_url(nc.YEAR, nc.ref("H83"))
    broken[history] = Recorded(b"Service Unavailable", "text/html", status=503)
    result, _ = sweep(conn, store, broken, now + DAY)
    assert result.status == "partial"
    assert "H83" not in load_cursor(conn, PAGES_CURSOR, NC).value["p"]
    assert set(load_cursor(conn, SOURCE, NC).value["retry"]) == {"H83"}
    after = run_live(conn, QuietFeeds(dict(routes)), store, now=now + DAY + timedelta(minutes=5))
    assert after is not None and {e[0] for e in run_events(conn, after.run_id)} == {"HB 83"}


def test_a_bill_read_but_not_saved_is_not_taken_as_read(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = settle(conn, store)
    routes = {**june(22), **nc.site(date(2026, 6, 25), BACKFILL_FEEDS, bills=("H83",))}
    real = live.run_refs

    def unsaved(*args: Any, **kw: Any) -> Any:
        """Every bill is fetched and parsed, and HB 83 is reported as failed."""
        result = real(*args, **kw)
        result.errors.append({"ref": "2025/H83", "error": "the database refused it"})
        return result

    monkeypatch.setattr(live, "run_refs", unsaved)
    sweep(conn, store, routes, now + DAY)
    assert "H83" not in load_cursor(conn, PAGES_CURSOR, NC).value["p"]
    monkeypatch.setattr(live, "run_refs", real)
    # The next run has it from the retry list, in full.
    http = QuietFeeds(dict(routes))
    run_live(conn, http, store, now=now + DAY + timedelta(minutes=5))
    assert full(http.urls) == {"H83"}


def test_a_page_that_fails_is_reported_and_retried(conn: Any, store: LocalRawStore) -> None:
    now = settle(conn, store)
    routes = june(22)
    page = parse.page_url(nc.YEAR, nc.ref("S876"))
    result, _ = sweep(
        conn, store, {**routes, page: Recorded(b"", "text/html", status=503)}, now + DAY
    )
    assert [e["ref"] for e in result.errors] == ["2025/S876"]
    assert set(load_cursor(conn, SOURCE, NC).value["retry"]) == {"S876"}


def test_a_new_parser_version_reads_all_in_full(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = settle(conn, store)
    monkeypatch.setattr(live, "PAGES_VERSION", live.PAGES_VERSION + 1)
    assert len(full(sweep(conn, store, june(22), now + DAY)[1])) == 3


def test_a_new_action_is_always_read_in_full(conn: Any, store: LocalRawStore) -> None:
    now = settle(conn, store)
    edit_cursor(conn, seen={}, checked_at=now.isoformat(), through="2026-06-20")
    http = QuietFeeds(dict(june(22)))
    result = run_live(conn, http, store, now=JUNE22)
    assert result is not None and result.counts["bills_with_new_actions"] > 0
    assert len(full(http.urls)) == result.counts["bills_with_new_actions"]
