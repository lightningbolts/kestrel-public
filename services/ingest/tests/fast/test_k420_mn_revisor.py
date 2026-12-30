"""K-420: Minnesota between sessions checks its journal indexes at every idle start and sweeps
once a day (decision 0478).

An idle start is the two journal indexes (the Senate list answers 304 when unchanged; the House
index sends no validators, so the same bytes are neither stored nor parsed again), any journal
a changed index adds, and the bills that journal names. The retries, the hot rotation and the
`ROTATION_IDLE` sweep run on the first live start of each Central day only (`swept_on`). On the
K-130 fixtures recorded once from the Revisor and both chambers; the House index is served, as
recorded, with no ETag or Last-Modified. No test calls a live source (rule 14).
"""

from __future__ import annotations

from collections import Counter
from datetime import timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.mn_legislature import actions
from kestrel_ingest.adapters.mn_legislature.actions import run_live
from kestrel_ingest.adapters.mn_legislature.parse import JOURNAL_LIST_URL
from kestrel_ingest.adapters.mn_legislature.revisor import API, HOUSE_JOURNALS_URL, MN, SOURCE
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from fast.kit import Recorded, assert_changes, assert_idempotent, count, run_events
from fast.test_k130_mn_revisor_db import (
    BILLS,
    DAY,
    MORNING,
    OTHER_EVENTS,
    Revisor,
    expected_events,
    journal_routes,
    morning,
    seed,
)

INDEXES = [HOUSE_JOURNALS_URL, JOURNAL_LIST_URL]
HF3521 = BILLS["bills/2025-2026/HF3521.xml.gz"]
HOUSE_JOURNAL = next(u for u in journal_routes(DAY) if u.endswith("J0514075.htm"))
SWEEP = MORNING + timedelta(minutes=15)  # the day's first idle start: the sweep
CHECK = MORNING + timedelta(minutes=30)  # the next idle start: the cheap check
CHANGE = MORNING + timedelta(minutes=45)  # an idle start after a new House journal
NEXT_DAY = MORNING + timedelta(days=1)


def as_recorded(site: Revisor) -> Revisor:
    """The House journal index as the real one answers: no validators (the manifest)."""
    page = site.routes[HOUSE_JOURNALS_URL]
    site.routes[HOUSE_JOURNALS_URL] = Recorded(page.body, page.media_type)
    return site


def raw_rows(conn: Any) -> int:
    return count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE)


def bills_state(conn: Any) -> str:
    cur = conn.cursor()
    cur.execute(
        "select coalesce(string_agg(b::text, '|' order by b.id), '') from core.bills b"
        " where b.jurisdiction_id = %s",
        (MN,),
    )
    out = str(cur.fetchone()[0])
    conn.commit()
    return out


def bill_urls(site: Revisor) -> list[str]:
    return [u for u in site.urls if u.startswith(API)]


def known_bills(conn: Any) -> int:
    held = load_cursor(conn, SOURCE, MN).value["sessions"]["2025-2026"]["bills"]
    return sum(1 for v in held.values() if v[0])


def swept_today(conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch) -> Revisor:
    """The silent backfill out of session, then the day's first idle start, which sweeps every
    known bill (under `ROTATION_IDLE`): the same bytes, so nothing is written."""
    monkeypatch.setattr(actions, "MISS_RUN", 2)
    monkeypatch.setattr(actions, "HOT_PER_RUN", 100)  # every hot bill in one run
    seed(conn, end="2026-05-13")
    site = as_recorded(morning())
    first = run_live(conn, site, store, now=MORNING)
    assert first is not None and first.status == "succeeded", first and first.errors
    site.urls.clear()
    swept = run_live(conn, site, store, now=SWEEP)
    assert swept is not None and swept.status == "succeeded", swept and swept.errors
    assert_idempotent(conn, swept)
    # The hot rotation (bills acting lately) and the sweep together read every known bill.
    assert swept.counts["swept"] + swept.counts["hot_read"] == known_bills(conn) > 40
    assert load_cursor(conn, SOURCE, MN).value["swept_on"] == DAY.isoformat()
    site.urls.clear()
    return site


def test_minnesota_runs_at_its_cron_pace() -> None:
    assert idle_every("mn-revisor") == timedelta(minutes=15)


def test_an_idle_start_with_no_change_reads_only_the_two_indexes(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = swept_today(conn, store, monkeypatch)
    raw_before, bills_before = raw_rows(conn), bills_state(conn)
    result = run_live(conn, site, store, now=CHECK)
    assert result is not None and result.status == "succeeded", result and result.errors
    # The House index's bytes match `index_sha`, the Senate list answers 304: two requests.
    assert site.urls == INDEXES
    assert result.counts["requests"] == 2
    assert result.counts["lists_unchanged"] == 2
    assert result.counts["swept"] == 0 and result.counts["hot_read"] == 0
    assert_idempotent(conn, result)
    assert raw_rows(conn) == raw_before
    assert bills_state(conn) == bills_before


def test_an_idle_start_after_a_new_journal_reads_the_bills_it_names(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = swept_today(conn, store, monkeypatch)
    # May 14's House journal is posted, naming only HF 3521, which changed.
    site.routes[HOUSE_JOURNALS_URL] = Recorded(
        journal_routes(DAY)[HOUSE_JOURNALS_URL].body, "text/html"
    )
    site.routes[HOUSE_JOURNAL] = Recorded(
        b"<html><body><p>H. F. No. 3521 was read for the first time.</p></body></html>",
        "text/html",
        etag='"j1"',
    )
    url, body = HF3521
    site.routes[url] = Recorded(body, "text/xml")
    result = run_live(conn, site, store, now=CHANGE)
    assert result is not None and result.status == "succeeded", result and result.errors
    assert site.urls == [*INDEXES, HOUSE_JOURNAL, url]
    assert result.counts["journals_read"] == 1 and result.counts["changed"] == 1
    assert result.counts["swept"] == 0
    want = Counter(
        {k: n for k, n in (expected_events() + OTHER_EVENTS).items() if k[0] == "HF 3521"}
    )
    assert want
    assert Counter(run_events(conn, result.run_id)) == want
    assert_changes(conn, result, sorted(want.elements()))


def test_a_start_a_central_day_later_runs_the_full_sweep(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = swept_today(conn, store, monkeypatch)
    assert run_live(conn, site, store, now=CHECK) is not None
    site.urls.clear()
    result = run_live(conn, site, store, now=NEXT_DAY)
    assert result is not None and result.status == "succeeded", result and result.errors
    known = known_bills(conn)
    assert result.counts["swept"] + result.counts["hot_read"] == known
    assert len(bill_urls(site)) == known
    assert site.urls[:2] == INDEXES
    assert_idempotent(conn, result)
    assert load_cursor(conn, SOURCE, MN).value["swept_on"] == (DAY + timedelta(days=1)).isoformat()
