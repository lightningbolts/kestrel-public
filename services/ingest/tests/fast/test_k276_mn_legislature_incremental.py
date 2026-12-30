"""K-276 Minnesota live runs fetch only what changed (decision 0354).

Fixtures: tests/fixtures/mn_revisor, recorded once from the real sources (rule 14), played as
in the K-130 tests (`test_k130_mn_revisor_db`): Thursday, May 14, 2026, with each bill first
served as it stood before that day. No test calls a live source.

Checked here: a run whose journal indexes did not change fetches no bill page; a journal that
names one changed bill fetches that bill and writes exactly its new events; the same payloads
again write nothing, and a journal-named bill is read only at its few set times; the hot
rotation reads only bills core shows acting lately; the sweep rotates through every bill and
comes round in its cycle; a failed bill is retried under its per-run cap and dropped after its
attempts; and a bill that failed in the backfill is written silently when it commits.
"""

from __future__ import annotations

from collections import Counter
from datetime import timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.mn_legislature import actions
from kestrel_ingest.adapters.mn_legislature.actions import run_live
from kestrel_ingest.adapters.mn_legislature.parse import JOURNAL_LIST_URL
from kestrel_ingest.adapters.mn_legislature.revisor import (
    API,
    HOUSE_JOURNALS_URL,
    MN,
    SOURCE,
)
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from fast.kit import Recorded, assert_changes, assert_idempotent, count, run_events
from fast.test_k130_mn_revisor_db import (
    BILLS,
    DAY,
    MORNING,
    NIGHT,
    OTHER_EVENTS,
    Revisor,
    expected_events,
    journal_routes,
    morning,
    seed,
)
from fast.test_k130_mn_revisor_db import backfill as run_backfill

INDEXES = [HOUSE_JOURNALS_URL, JOURNAL_LIST_URL]
HF3521 = BILLS["bills/2025-2026/HF3521.xml.gz"]
HOUSE_JOURNAL = next(u for u in journal_routes(DAY) if u.endswith("J0514075.htm"))


def bill_urls(site: Revisor) -> list[str]:
    return [u for u in site.urls if u.startswith(API)]


def state(conn: Any) -> dict[str, Any]:
    return dict(load_cursor(conn, SOURCE, MN).value)


def one_bill_journal() -> Revisor:
    """The morning's site, with May 14's House journal posted, naming only HF 3521, and HF 3521
    as it stood that night. The Senate list is unchanged."""
    site = morning()
    tonight = journal_routes(DAY)
    site.routes[HOUSE_JOURNALS_URL] = tonight[HOUSE_JOURNALS_URL]
    site.routes[HOUSE_JOURNAL] = Recorded(
        b"<html><body><p>H. F. No. 3521 was read for the first time.</p></body></html>",
        "text/html",
        etag='"j1"',
    )
    url, body = HF3521
    site.routes[url] = Recorded(body, "text/xml")
    return site


def hf3521_events() -> Counter[tuple[str, str]]:
    want = expected_events() + OTHER_EVENTS
    return Counter({k: n for k, n in want.items() if k[0] == "HF 3521"})


# --- the change list -------------------------------------------------------------------------


def test_a_listing_with_no_change_fetches_no_bill_page(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_backfill(conn, store, monkeypatch)
    raw_before = count(conn, "select count(*) from ingest.raw_objects")
    site = morning()
    result = run_live(conn, site, store, now=MORNING + timedelta(hours=1), hot=0, sweep=0)
    assert result is not None and result.status == "succeeded", result and result.errors
    # Two conditional GETs, both 304: no journal, no bill page, nothing stored.
    assert site.urls == INDEXES
    assert result.counts["requests"] == 2
    assert_idempotent(conn, result)
    assert count(conn, "select count(*) from ingest.raw_objects") == raw_before


def test_a_changed_bill_is_fetched_and_writes_exactly_its_new_events(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_backfill(conn, store, monkeypatch)
    site = one_bill_journal()
    result = run_live(conn, site, store, now=NIGHT, hot=0, sweep=0)
    assert result is not None and result.status == "succeeded", result and result.errors
    assert site.urls == [*INDEXES, HOUSE_JOURNAL, HF3521[0]]
    assert result.counts["journals_read"] == 1 and result.counts["changed"] == 1
    want = hf3521_events()
    assert want  # the night's HF 3521 has actions its morning copy lacks
    assert Counter(run_events(conn, result.run_id)) == want
    assert_changes(conn, result, sorted(want.elements()))


def test_the_same_payloads_again_write_nothing(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_backfill(conn, store, monkeypatch)
    site = one_bill_journal()
    run_live(conn, site, store, now=NIGHT, hot=0, sweep=0)
    raw_before = count(conn, "select count(*) from ingest.raw_objects")
    reads = []
    # The named bill is read again 30 minutes, 2 hours and 6 hours after its journal, and
    # then no more. Each read finds the same bytes and writes nothing.
    for minutes in (10, 31, 60, 121, 200, 361, 420, 600):
        site.urls.clear()
        later = run_live(conn, site, store, now=NIGHT + timedelta(minutes=minutes), hot=0, sweep=0)
        assert_idempotent(conn, later)
        assert later is not None and later.counts["changed"] == 0
        if bill_urls(site):
            assert bill_urls(site) == [HF3521[0]]
            reads.append(minutes)
    assert reads == [31, 121, 361]
    assert state(conn)["pending"] == {}
    assert count(conn, "select count(*) from ingest.raw_objects") == raw_before


def test_the_hot_rotation_reads_only_bills_acting_lately(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_backfill(conn, store, monkeypatch)
    cur = conn.cursor()
    cur.execute(
        "select bill_type || ' ' || base_number from core.bills"
        " where last_action_on between %s and %s",
        (DAY - timedelta(days=actions.HOT_DAYS), DAY),
    )
    hot = {r[0] for r in cur.fetchall()}
    conn.commit()
    assert 3 < len(hot) < count(conn, "select count(*) from core.bills")
    monkeypatch.setattr(actions, "HOT_PER_RUN", 3)
    site = morning()
    seen: list[str] = []
    for i in range(len(hot) // 3 + 2):
        site.urls.clear()
        result = run_live(conn, site, store, now=MORNING + timedelta(minutes=5 * (i + 1)), sweep=0)
        assert result is not None and result.counts["hot_read"] == min(3, len(hot))
        seen += bill_urls(site)
    names = {_name(u) for u in seen}
    # Every hot bill came round, and nothing else was read.
    assert names == hot


def _name(url: str) -> str:
    parts = url.rstrip("/").split("/")
    return f"{parts[-2]} {parts[-1]}"


# --- the sweep -------------------------------------------------------------------------------


def no_hot_bills(monkeypatch: pytest.MonkeyPatch) -> None:
    """The sweep leaves out the hot bills, which the hot rotation reads; here there are none."""
    monkeypatch.setattr(actions._Work, "hot_bills", lambda self: set())


def test_the_sweep_rotates(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_backfill(conn, store, monkeypatch)
    no_hot_bills(monkeypatch)
    every = count(conn, "select count(*) from core.bills where bill_type in ('HF', 'SF')")
    site = morning()
    first = run_live(conn, site, store, now=MORNING + timedelta(minutes=5), hot=0, sweep=10)
    assert first is not None and first.counts["swept"] == 10
    one = [_name(u) for u in bill_urls(site)]
    site.urls.clear()
    run_live(conn, site, store, now=MORNING + timedelta(minutes=10), hot=0, sweep=10)
    two = [_name(u) for u in bill_urls(site)]
    assert len(one) == len(two) == 10 and not set(one) & set(two)
    assert state(conn)["swept"] == f"2025-2026/{two[-1]}"
    # The sweep comes round every bill, then starts again from the first.
    site.urls.clear()
    run_live(conn, site, store, now=MORNING + timedelta(minutes=15), hot=0, sweep=every)
    rest = [_name(u) for u in bill_urls(site)]
    assert set(one) | set(two) | set(rest) == set(rest)
    assert rest[every - 20 :] == one + two


def test_the_sweep_comes_round_in_its_cycle(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sized by the time since the last run: with a 1 hour cycle and runs 15 minutes apart,
    four runs read every bill once."""
    run_backfill(conn, store, monkeypatch)
    no_hot_bills(monkeypatch)
    monkeypatch.setattr(actions, "SWEEP_CYCLE", timedelta(hours=1))
    every = count(conn, "select count(*) from core.bills")
    site = morning()
    read: list[str] = []
    now = MORNING
    while len(read) < every:
        now += timedelta(minutes=15)
        site.urls.clear()
        result = run_live(conn, site, store, now=now, hot=0)
        assert result is not None and result.counts["changed"] == 0
        assert result.counts["swept"] <= -(-every // 4)
        read += bill_urls(site)
    assert now == MORNING + timedelta(hours=1)
    assert len(set(read[:every])) == every


# --- retries ---------------------------------------------------------------------------------


def test_a_failed_bill_is_retried_under_its_cap(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_backfill(conn, store, monkeypatch)
    monkeypatch.setattr(actions, "RETRY_PER_RUN", 1)
    monkeypatch.setattr(actions, "MAX_ATTEMPTS", 3)
    site = morning()
    a, b = sorted(u for u in site.routes if u.startswith(API))[:2]
    good_b = site.routes[b]
    for url in (a, b):
        site.routes[url] = Recorded(b"busy", "text/html", status=503)
    now = MORNING + timedelta(minutes=5)
    first = run_live(conn, site, store, now=now, hot=0, sweep=100)
    assert first is not None and first.status == "partial"
    retry = state(conn)["retry"]
    assert {k: v["attempts"] for k, v in retry.items()} == {
        f"2025-2026/{_name(a)}": 1,
        f"2025-2026/{_name(b)}": 1,
    }
    # One retry a run: the other waits.
    site.urls.clear()
    second = run_live(conn, site, store, now=now + timedelta(minutes=5), hot=0, sweep=0)
    assert second is not None
    assert second.counts["retried"] == 1 and second.counts["retries_waiting"] == 1
    assert bill_urls(site) == [a]
    # b answers again: it is retried (fewest attempts first), written, and leaves the list.
    site.routes[b] = good_b
    site.urls.clear()
    third = run_live(conn, site, store, now=now + timedelta(minutes=10), hot=0, sweep=0)
    assert third is not None and bill_urls(site) == [b]
    assert list(state(conn)["retry"]) == [f"2025-2026/{_name(a)}"]
    # a fails a third time and is given up, with an error.
    site.urls.clear()
    fourth = run_live(conn, site, store, now=now + timedelta(minutes=15), hot=0, sweep=0)
    assert fourth is not None and bill_urls(site) == [a]
    assert any("gave up after 3 tries" in e["error"] for e in fourth.errors)
    assert state(conn)["retry"] == {}
    site.urls.clear()
    run_live(conn, site, store, now=now + timedelta(minutes=20), hot=0, sweep=0)
    assert bill_urls(site) == []


def test_a_bill_that_failed_in_the_backfill_is_written_silently(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HF 5144, the first number above the bills core holds, fails while the backfill probes
    it. A later live run writes it as a backfill: no bill.introduced (rule 5)."""
    monkeypatch.setattr(actions, "MISS_RUN", 2)
    seed(conn)
    url, body = BILLS["bills/2025-2026/HF5144.xml.gz"]
    site = morning()
    site.routes[url] = Recorded(b"busy", "text/html", status=503)
    first = run_live(conn, site, store, now=MORNING)
    assert first is not None and first.status == "partial"
    assert state(conn)["backfill"]["2025-2026"]["done"] is True
    assert state(conn)["retry"]["2025-2026/HF 5144"]["backfill"] is True
    site.routes[url] = Recorded(body, "text/xml")
    later = run_live(conn, site, store, now=MORNING + timedelta(minutes=5), hot=0, sweep=0)
    assert later is not None and later.status == "succeeded", later.errors
    assert later.counts["changed"] == 1
    assert run_events(conn, later.run_id) == []
    assert state(conn)["retry"] == {}
    assert (
        count(conn, "select count(*) from core.bills where bill_type = 'HF' and base_number = 5144")
        == 1
    )
