"""K-282: New York live runs fetch only what changed (decision 0360).

On the K-107 fixtures (the recorded Assembly pages and the hand-written Open Legislation shapes,
see the fixtures' README), through `ReplayHttp`, which fails on any URL it was not given, so no
test reaches a live source (rule 14).

Checked here: a feed with no change fetches no bill page; a changed bill is fetched and writes
exactly its new events, with its settled Assembly page read back from the raw store; a second
read of the same payloads stores and writes nothing, and under new code goes through the
committer and still writes nothing; the sweep rotates; failed bills are retried under the cap,
and one that failed in the backfill stays silent; a live read runs between backfill slices; a
late Assembly roll call is caught by the recheck.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.ny_nysenate import endpoints
from kestrel_ingest.adapters.ny_nysenate import live as ny
from kestrel_ingest.adapters.ny_nysenate.live import run_live
from kestrel_ingest.adapters.ny_nysenate.parse import NY, SOURCE
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    count,
    run_events,
    run_kind,
)
from fast.test_k107_ny_db import FIXTURES, KEY, T0, T1, T2, feed, in_session, routes

ASSEMBLY = endpoints.assembly_votes(2025, "A3005")
FLOOR = "id='jump_to_Floor&nbspVotes'"


def start(
    conn: Any,
    store: LocalRawStore,
    http: ReplayHttp,
    now: datetime,
    sweep: int = 0,
    backfill_slice: float = ny.BACKFILL_SLICE,
) -> RunResult | None:
    return run_live(conn, http, store, key=KEY, now=now, sweep=sweep, backfill_slice=backfill_slice)


def bill_url(print_no: str) -> str:
    return endpoints.keyed(endpoints.bill(2025, print_no), KEY)


def bill_fetches(http: ReplayHttp) -> list[str]:
    return [u for u in http.urls if "/bills/2025/" in u and "idsOnly" not in u]


def raw_rows(conn: Any) -> int:
    return count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE)


def backfilled(conn: Any, store: LocalRawStore, http: ReplayHttp | None = None) -> None:
    in_session(conn)
    result = start(conn, store, http or routes(), T0)
    assert result is not None and result.status == "succeeded", result and result.errors


def test_a_feed_with_no_change_fetches_no_bill_page(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    before = raw_rows(conn)
    http = routes(feed=feed(T0, T1, "updates-quiet.json"))
    result = start(conn, store, http, T1)
    assert_idempotent(conn, result)
    assert result is not None and result.counts["requests"] == 1
    assert bill_fetches(http) == [] and ASSEMBLY not in http.urls
    # An empty feed page is not stored (K-900, decision 0803; rule 4): no raw row at all.
    assert raw_rows(conn) == before


def test_a_changed_bill_writes_exactly_its_new_events(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    http = routes("after", feed(T0, T1, "updates-s1234.json"))
    result = start(conn, store, http, T1)
    assert_changes(
        conn,
        result,
        [("S 1234", "action.added"), ("S 1234", "stage.changed"), ("S 1234", "vote.recorded")],
    )
    assert result is not None
    # The feed, S1234 and A3005: A3005's bytes are the committed ones, so it writes nothing, and
    # its Assembly page, read long after its vote, comes back from the raw store.
    assert result.counts["requests"] == 3
    assert sorted(bill_fetches(http)) == sorted([bill_url("A3005"), bill_url("S1234")])
    assert ASSEMBLY not in http.urls
    assert result.counts["assembly_reused"] == 1
    assert result.counts["bills_same"] == 1 and result.counts["changed"] == 1


def test_a_second_read_of_the_same_payloads_writes_nothing(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    backfilled(conn, store)
    start(conn, store, routes("after", feed(T0, T1, "updates-s1234.json")), T1)
    before = raw_rows(conn)
    # The sweep reads all three bills again: the same bytes, so nothing is stored or committed.
    again = start(conn, store, routes("after", feed(T1, T2, "updates-quiet.json")), T2, sweep=3)
    assert_idempotent(conn, again)
    assert again is not None and again.counts["bills_swept"] == 3
    assert again.counts["bills_same"] == 3 and again.counts["fetched"] == 0
    # An empty feed page is not stored (K-900, decision 0803; rule 4): no raw row at all.
    assert raw_rows(conn) == before
    # Under new code the same payloads go through the committer, which finds no change.
    monkeypatch.setattr(ny, "code_version", lambda: "new-code")
    t3 = T2 + timedelta(minutes=2)
    third = start(conn, store, routes("after", feed(T2, t3, "updates-quiet.json")), t3, sweep=3)
    assert_idempotent(conn, third)
    assert third is not None and third.counts["bills_same"] == 0
    assert third.counts["unchanged"] == 3 and third.counts["changed"] == 0


def test_the_sweep_rotates(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    first = routes(feed=feed(T0, T1, "updates-quiet.json"))
    start(conn, store, first, T1, sweep=2)
    second = routes(feed=feed(T1, T2, "updates-quiet.json"))
    start(conn, store, second, T2, sweep=2)
    # Key order: 2025/A3005, 2025/A500, 2025/S1234, then round again.
    assert sorted(bill_fetches(first)) == sorted([bill_url("A3005"), bill_url("A500")])
    assert sorted(bill_fetches(second)) == sorted([bill_url("S1234"), bill_url("A3005")])
    assert load_cursor(conn, SOURCE, NY).value["swept"] == "2025/A3005"


def test_failed_bills_are_retried_under_the_cap(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    backfilled(conn, store)
    monkeypatch.setattr(ny, "RETRY_PER_RUN", 1)
    http = routes("after", feed(T0, T1, "updates-s1234.json"))
    del http.routes[bill_url("S1234")]
    del http.routes[bill_url("A3005")]
    first = start(conn, store, http, T1)
    assert first is not None and first.status == "partial"
    assert sorted(e["ref"] for e in first.errors) == ["2025/A3005", "2025/S1234"]
    # One retry a run, fewest attempts first, then in bill order: A3005, then S1234.
    second = routes("after", feed(T1, T2, "updates-quiet.json"))
    retried = start(conn, store, second, T2)
    assert retried is not None and retried.counts["retries_waiting"] == 1
    assert bill_fetches(second) == [bill_url("A3005")]
    t3 = T2 + timedelta(minutes=2)
    third = routes("after", feed(T2, t3, "updates-quiet.json"))
    last = start(conn, store, third, t3)
    assert bill_fetches(third) == [bill_url("S1234")]
    assert_changes(
        conn,
        last,
        [("S 1234", "action.added"), ("S 1234", "stage.changed"), ("S 1234", "vote.recorded")],
    )
    assert load_cursor(conn, SOURCE, NY).value["retry"] == {}


def test_a_bill_that_failed_in_the_backfill_stays_silent(conn: Any, store: LocalRawStore) -> None:
    http = routes()
    del http.routes[bill_url("S1234")]
    in_session(conn)
    first = start(conn, store, http, T0)
    assert first is not None and [e["ref"] for e in first.errors] == ["2025/S1234"]
    # The feed shows S1234; it is written at last, as history, with no event (rule 5).
    later = start(conn, store, routes("after", feed(T0, T1, "updates-s1234.json")), T1)
    assert later is not None and later.status == "succeeded", later and later.errors
    assert run_events(conn, later.run_id) == []
    assert later.counts["changed"] == 1
    assert load_cursor(conn, SOURCE, NY).value["retry"] == {}


def test_a_live_read_runs_between_backfill_slices(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ny, "BACKFILL_CHUNK", 2)
    in_session(conn)
    first = start(conn, store, routes(), T0, backfill_slice=0)
    assert first is not None and first.counts["backfill_left"] == 1  # A500 and A3005 written
    http = routes("after", feed(T0, T1, "updates-s1234.json"))
    second = start(conn, store, http, T1, backfill_slice=0)
    assert second is not None and run_kind(conn, second.run_id) == "backfill"
    live_id = second.run_id - 1
    assert run_kind(conn, live_id) == "live"
    cur = conn.cursor()
    cur.execute("select counts from ingest.runs where id = %s", (live_id,))
    live_counts = cur.fetchone()[0]
    conn.commit()
    # The feed's S1234 waits for the backfill; A3005, already written, is read live.
    assert live_counts["updates_backfill_pending"] == 2
    assert live_counts["bills_changed"] == 1 and live_counts["bills_same"] == 1
    assert bill_fetches(http) == [bill_url("A3005"), bill_url("S1234")]
    assert run_events(conn, second.run_id) == [] and run_events(conn, live_id) == []
    assert "backfill" not in load_cursor(conn, SOURCE, NY).value


def test_a_late_assembly_roll_call_is_caught_by_the_recheck(
    conn: Any, store: LocalRawStore
) -> None:
    """A3005's newest Assembly vote action is dated 2025-04-29. The first read of its Assembly
    page that day shows the committee votes only; the floor roll call is posted later."""
    full = (FIXTURES / "assembly-2025-A3005.html").read_bytes()
    text = full.decode("utf-8")
    early = text[: text.index(FLOOR)].encode("utf-8")
    ta = datetime(2025, 4, 30, 14, 0, tzinfo=UTC)
    in_session(conn)
    http = routes()
    http.routes[ASSEMBLY] = Recorded(early, "text/html")
    start(conn, store, http, ta)
    assert "2025/A3005" in load_cursor(conn, SOURCE, NY).value["assembly"]
    # The stored page was read the evening of the vote, so it may still change.
    conn.cursor().execute(
        "update ingest.raw_objects set fetched_at = '2025-04-29 22:00+00' where url = %s",
        (ASSEMBLY,),
    )
    conn.commit()

    soon = ta + timedelta(hours=1)
    quiet = routes(feed=feed(ta, soon, "updates-quiet.json"))
    result = start(conn, store, quiet, soon)
    assert result is not None and result.counts["bills_rechecked"] == 0  # checked an hour ago

    later = soon + ny.RECHECK_EVERY
    recheck = routes(feed=feed(soon, later, "updates-quiet.json"))
    result = start(conn, store, recheck, later)
    assert result is not None and result.counts["bills_rechecked"] == 1
    assert ASSEMBLY in recheck.urls
    assert_changes(conn, result, [("A 3005", "vote.recorded")])
