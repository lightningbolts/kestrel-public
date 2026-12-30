"""K-272 South Carolina live runs fetch only what changed (decision 0350).

The recorded payloads (tests/fixtures/sc_statehouse) are played as the site stood on a day, as
in the K-133 tests (`sc_fixtures`). No test calls the live source (rule 14).

Checked here: a listing with no change fetches no bill page and writes nothing; a changed bill is
the one page fetched and writes exactly its new events, and the same payloads again write
nothing; a recheck whose page has the same bytes stores nothing; the sweep reads a few recent
bills a run, in rotation, and catches a version printed after the recheck; a failed bill is
retried under its cap per run, from its day's report when the window no longer lists it, and is
dropped after `MAX_ATTEMPTS` runs.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.sc_statehouse import live, parse
from kestrel_ingest.adapters.sc_statehouse.live import run_live
from kestrel_ingest.adapters.sc_statehouse.parse import SC, SOURCE
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast import sc_fixtures as sc
from fast.kit import assert_idempotent, count, run_events
from fast.test_k133_sc_db import LATER, MAY5, MAY7, MAY_EVENTS

MAY8 = datetime(2026, 5, 8, 14, 0, tzinfo=UTC)  # 10 AM Eastern on May 8: no sweep is due yet
SWEEP = LATER + timedelta(hours=21)  # past SWEEP_AFTER from the recheck run's reads


def page(code: str) -> str:
    return parse.page_url(sc.YEAR, parse.bill_ref(code))


def pages(site: sc.Site) -> list[str]:
    return [u for u in site.urls if "/bills/" in u]


def raws(conn: Any) -> int:
    return count(conn, "select count(*) from ingest.raw_objects")


def stored_pages(conn: Any) -> int:
    return count(conn, "select count(*) from ingest.raw_objects where url like %s", "%/bills/%")


def settled(conn: Any, store: LocalRawStore, **kw: Any) -> None:
    """The backfill on May 5, the May 7 live run, and its rechecks an hour on."""
    run_live(conn, sc.Site(date(2026, 5, 5)), store, now=MAY5)
    run_live(conn, sc.Site(date(2026, 5, 7), **kw), store, now=MAY7)
    run_live(conn, sc.Site(date(2026, 5, 7), **kw), store, now=LATER)
    assert load_cursor(conn, SOURCE, SC).value["recheck"] == {}


def test_a_listing_with_no_change_fetches_no_bill_page(conn: Any, store: LocalRawStore) -> None:
    settled(conn, store)
    before = raws(conn)
    site = sc.Site(date(2026, 5, 7))
    result = run_live(conn, site, store, now=LATER + timedelta(minutes=5))
    assert_idempotent(conn, result)
    assert pages(site) == [] and len(site.urls) == 2  # the two reports only
    assert result is not None and result.counts["reports_unchanged"] == 2
    assert raws(conn) == before


def test_a_recheck_of_an_unchanged_page_stores_nothing(conn: Any, store: LocalRawStore) -> None:
    run_live(conn, sc.Site(date(2026, 5, 5)), store, now=MAY5)
    run_live(conn, sc.Site(date(2026, 5, 7)), store, now=MAY7)
    before = stored_pages(conn)
    site = sc.Site(date(2026, 5, 7))
    result = run_live(conn, site, store, now=LATER)
    assert_idempotent(conn, result)
    # Each of the six pages is read once and matches the SHA-256 the commit kept.
    assert result is not None and result.counts["rechecks"] == 6
    assert result.counts["pages_unchanged"] == 6 and len(pages(site)) == 6
    assert stored_pages(conn) == before
    assert load_cursor(conn, SOURCE, SC).value["recheck"] == {}


def test_a_changed_bill_is_the_one_page_fetched(conn: Any, store: LocalRawStore) -> None:
    settled(conn, store)
    # May 8: only S 1043 acted (read a third time). The window (May 7 to 8) lists all six, and
    # only S 1043's entry changed.
    site = sc.Site(date(2026, 5, 8))
    result = run_live(conn, site, store, now=MAY8)
    assert result is not None and result.status == "succeeded"
    assert result.counts["bills_changed"] == 1
    assert pages(site) == [page("S1043")]
    assert len(site.urls) == 3
    assert run_events(conn, result.run_id) == [
        ("S 1043", "action.added"),
        ("S 1043", "stage.changed"),
    ]
    # The same payloads again: the reports' bytes match, so nothing is fetched beyond them,
    # nothing is stored, and nothing is written.
    before = raws(conn)
    again = sc.Site(date(2026, 5, 8))
    result = run_live(conn, again, store, now=MAY8 + timedelta(minutes=5))
    assert_idempotent(conn, result)
    assert len(again.urls) == 2
    assert raws(conn) == before
    # An hour on, S 1043's recheck reads its page once and writes nothing.
    later = sc.Site(date(2026, 5, 8))
    result = run_live(conn, later, store, now=MAY8 + timedelta(hours=1, minutes=5))
    assert_idempotent(conn, result)
    assert pages(later) == [page("S1043")]
    assert raws(conn) == before


def test_the_sweep_reads_a_few_recent_bills_in_rotation(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "SWEEP_PER_RUN", 4)
    settled(conn, store)
    before = raws(conn)
    seen: list[list[str]] = []
    for i in range(3):
        site = sc.Site(date(2026, 5, 7))
        result = run_live(conn, site, store, now=SWEEP + timedelta(minutes=5 * i))
        assert_idempotent(conn, result)
        seen.append(pages(site))
    # Four pages, then the other two, then none: each recent bill once, least recently read
    # first, and nothing stored for a page with the same bytes.
    assert [len(s) for s in seen] == [4, 2, 0]
    assert sorted(seen[0] + seen[1]) == sorted(page(c) for c in sc.BILLS)
    assert raws(conn) == before
    # A bill whose latest action is older than SWEEP_DAYS is not swept, and leaves the cursor.
    old = datetime(2026, 5, 22, 14, 0, tzinfo=UTC)
    site = sc.Site(date(2026, 5, 7))
    result = run_live(conn, site, store, now=old)
    assert result is not None and pages(site) == []
    assert load_cursor(conn, SOURCE, SC).value["active"] == {}


def test_the_sweep_catches_a_version_printed_after_the_recheck(
    conn: Any, store: LocalRawStore
) -> None:
    # The May 7 version of H 5641 and H 5668 is listed only after the recheck.
    settled(conn, store, page_day=date(2026, 5, 6))
    site = sc.Site(date(2026, 5, 7))
    results = [run_live(conn, site, store, now=SWEEP + timedelta(minutes=5 * i)) for i in range(2)]
    events = sorted(e for r in results if r is not None for e in run_events(conn, r.run_id))
    assert events == [("H 5641", "version.added"), ("H 5668", "version.added")]
    assert len(pages(site)) == 6


def test_a_failed_bill_is_retried_under_its_cap(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "RETRY_PER_RUN", 2)
    run_live(conn, sc.Site(date(2026, 5, 5)), store, now=MAY5)
    failing = {page(c): 503 for c in ("H4813", "H5641", "S26")}
    result = run_live(conn, sc.Site(date(2026, 5, 7), fail=failing), store, now=MAY7)
    assert result is not None and result.status == "partial"
    assert sorted(load_cursor(conn, SOURCE, SC).value["retry"]) == ["H4813", "H5641", "S26"]
    # The next start retries two of the three; the third waits for the run after.
    first = sc.Site(date(2026, 5, 7))
    result = run_live(conn, first, store, now=MAY7 + timedelta(minutes=5))
    assert result is not None and result.status == "succeeded"
    assert pages(first) == [page("H4813"), page("H5641")]
    assert {e[0] for e in run_events(conn, result.run_id)} == {"H 4813", "H 5641"}
    assert load_cursor(conn, SOURCE, SC).value["retry"] == {
        "S26": {"attempts": 1, "on": "2026-05-07"}
    }
    second = sc.Site(date(2026, 5, 7))
    result = run_live(conn, second, store, now=MAY7 + timedelta(minutes=10))
    assert result is not None and pages(second) == [page("S26")]
    assert run_events(conn, result.run_id) == [("S 26", "action.added")]
    assert load_cursor(conn, SOURCE, SC).value["retry"] == {}


def test_a_retry_the_window_no_longer_lists_reads_its_day(conn: Any, store: LocalRawStore) -> None:
    run_live(conn, sc.Site(date(2026, 5, 5)), store, now=MAY5)
    run_live(conn, sc.Site(date(2026, 5, 7), fail={page("H4813"): 503}), store, now=MAY7)
    # The runs of May 8 went by without it (the cursor is through May 8).
    cursor = load_cursor(conn, SOURCE, SC)
    save_cursor(conn, SOURCE, SC, type(cursor)({**cursor.value, "through": "2026-05-08"}))
    site = sc.Site(date(2026, 5, 9))
    result = run_live(conn, site, store, now=datetime(2026, 5, 9, 14, 0, tzinfo=UTC))
    assert result is not None and result.status == "succeeded"
    # The window stays May 8 to 9 (it lists only S 1043); H 4813 comes from the House report of
    # May 7, its latest action's day, with its whole history, and writes its events once.
    reports = [u for u in site.urls if "statusact.php" in u]
    assert reports == [
        parse.report_url(sc.YEAR, "H", date(2026, 5, 8), date(2026, 5, 9)),
        parse.report_url(sc.YEAR, "S", date(2026, 5, 8), date(2026, 5, 9)),
        parse.report_url(sc.YEAR, "H", date(2026, 5, 7), date(2026, 5, 7)),
    ]
    assert result.counts["day_reports"] == 1
    events = run_events(conn, result.run_id)
    assert [e for e in events if e[0] == "H 4813"] == sorted(
        e for e in MAY_EVENTS if e[0] == "H 4813"
    )
    assert load_cursor(conn, SOURCE, SC).value["retry"] == {}


def test_a_bill_that_keeps_failing_is_dropped(conn: Any, store: LocalRawStore) -> None:
    run_live(conn, sc.Site(date(2026, 5, 5)), store, now=MAY5)
    failing = {page("H4813"): 503}
    for i in range(live.MAX_ATTEMPTS):
        site = sc.Site(date(2026, 5, 7), fail=failing)
        result = run_live(conn, site, store, now=MAY7 + timedelta(minutes=5 * i))
        assert result is not None and page("H4813") in site.urls
    assert result is not None
    assert {"ref": "H4813", "error": f"gave up after {live.MAX_ATTEMPTS} runs"} in result.errors
    assert load_cursor(conn, SOURCE, SC).value["retry"] == {}
    assert count(conn, "select count(*) from core.bills where identifier = 'H 4813'") == 1
    # Dropped: it is not fetched again until its report entry changes.
    site = sc.Site(date(2026, 5, 7), fail=failing)
    run_live(conn, site, store, now=MAY7 + timedelta(hours=2))
    assert page("H4813") not in site.urls
