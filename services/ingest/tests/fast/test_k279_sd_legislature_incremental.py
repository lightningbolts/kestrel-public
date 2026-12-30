"""K-279: South Dakota live runs read only what changed (decision 0357).

Every response is recorded (tests/fixtures/sd_legislature). As in test_k142_sd_db, the poll
serves the recorded BillStatus cut down to the eight recorded bills, and a bill's "before" side
is its recorded entry with the actions from February 6, 2026 on taken out, and its versions
printed from then on left out. No test calls the site (rule 14).
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

import pg8000
import pytest
from kestrel_ingest.adapters.sd_legislature import live
from kestrel_ingest.adapters.sd_legislature import parse as p
from kestrel_ingest.adapters.sd_legislature.live import run_live
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)
from fast.test_k142_sd_db import CUT, EXPECTED, RECORDED, body, open_session, recorded_bills

DAY = datetime(2026, 2, 20, 18, 0, tzinfo=UTC)  # noon in Pierre, in session
BEFORE = datetime(2026, 2, 6, 6, 0, tzinfo=UTC)  # midnight in Pierre, February 6


def _cut(bill: dict[str, Any]) -> dict[str, Any]:
    kept = [a for a in bill["ActionLogs"] if p.local_date(a["ActionDate"]) < CUT]
    return {**bill, "ActionLogs": kept}


def serve(cut: Iterable[str] = (), failing: Iterable[str] = ()) -> ReplayHttp:
    """The recorded responses, with the bills in `cut` as they stood before February 6, and
    the detail of each bill in `failing` answering HTTP 500."""
    cut, failing = set(cut), set(failing)
    bills = [_cut(b) if p.bill_key(b) in cut else b for b in recorded_bills()]
    routes = {
        p.sessions_url(): Recorded(body(p.sessions_url())),
        p.bill_status_url(71): Recorded(json.dumps([b for b in bills if b["ActionLogs"]]).encode()),
    }
    for bill in recorded_bills():
        key, bill_id = p.bill_key(bill), int(bill["BillId"])
        detail = Recorded(body(p.bill_url(bill_id)))
        routes[p.bill_url(bill_id)] = Recorded(b"", status=500) if key in failing else detail
        versions = json.loads(body(p.versions_url(bill_id)))
        if key in cut:
            versions = [v for v in versions if p.local_date(v["DocumentDate"]) < CUT]
        routes[p.versions_url(bill_id)] = Recorded(json.dumps(versions).encode())
        for vote in p.vote_ids(bill):
            routes[p.vote_url(vote)] = Recorded(body(p.vote_url(vote)))
    return ReplayHttp(routes)


def ids() -> dict[str, int]:
    return {p.bill_key(b): int(b["BillId"]) for b in recorded_bills()}


def bill_pages(http: ReplayHttp) -> list[str]:
    """The bill pages a run requested: details, versions and roll calls."""
    return [u for u in http.urls if u not in (p.sessions_url(), p.bill_status_url(71))]


def read_bills(http: ReplayHttp) -> list[str]:
    """The bills whose detail a run requested, by key."""
    by_url = {p.bill_url(i): k for k, i in ids().items()}
    return sorted(by_url[u] for u in http.urls if u in by_url)


def raw_urls(conn: Any, run_id: int) -> list[str]:
    cur = conn.cursor()
    cur.execute("select url from ingest.raw_objects where run_id = %s order by url", (run_id,))
    urls = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return urls


def committed(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """The bills each `run_refs` call is handed: the ones sent to the committer."""
    seen: list[list[str]] = []
    real = live.run_refs

    def spy(conn: Any, adapter: Any, store: Any, run_id: int, kind: Any, refs: Any, **kw: Any):
        refs = list(refs)
        seen.append([r.key.split("/", 1)[1] for r in refs])
        return real(conn, adapter, store, run_id, kind, refs, **kw)

    monkeypatch.setattr(live, "run_refs", spy)
    return seen


def statements(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    real = pg8000.dbapi.Cursor.execute

    def spy(self: Any, operation: str, *args: Any, **kw: Any) -> Any:
        seen.append(operation)
        return real(self, operation, *args, **kw)

    monkeypatch.setattr(pg8000.dbapi.Cursor, "execute", spy)
    return seen


def backfill(conn: Any, store: LocalRawStore, http: ReplayHttp | None = None) -> None:
    open_session(conn)
    assert_silent_backfill(conn, run_live(conn, http or serve(), store, now=BEFORE))


def events_of(bill: str) -> list[tuple[str, str]]:
    return sorted(e for e in EXPECTED if e[0] == bill)


# --- the listing decides what is read ----------------------------------------------------------


def test_a_listing_with_no_change_fetches_no_bill_page(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    backfill(conn, store)
    seen = committed(monkeypatch)
    # The same day: one request, nothing stored, nothing committed.
    http = serve()
    same_day = run_live(conn, http, store, now=BEFORE + timedelta(minutes=5))
    assert_idempotent(conn, same_day)
    assert same_day is not None and http.urls == [p.bill_status_url(71)]
    assert same_day.counts["unchanged_polls"] == 1 and same_day.counts["bills_changed"] == 0
    assert raw_urls(conn, same_day.run_id) == [] and seen == []
    # A later day with the sweep off: Sessions (read once a day) and the poll, no bill page,
    # and no statement touches a bill.
    sql = statements(monkeypatch)
    http = serve()
    later = run_live(conn, http, store, now=DAY, sweep=0)
    sql = list(sql)
    assert_idempotent(conn, later)
    assert later is not None and bill_pages(http) == [] and seen == []
    assert raw_urls(conn, later.run_id) == [p.sessions_url()]
    assert not [s for s in sql if "core.bill_source_ids" in s or "core.bills" in s]


def test_a_changed_bill_is_read_and_writes_exactly_its_new_events(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    backfill(conn, store, serve(cut=["HB 1001"]))
    seen = committed(monkeypatch)
    http = serve()
    after = run_live(conn, http, store, now=DAY, sweep=0)
    assert after is not None and after.status == "succeeded", after and after.errors
    assert after.counts["bills_changed"] == 1 and seen == [["HB 1001"]]
    assert sorted(run_events(conn, after.run_id)) == events_of("HB 1001")
    # Only HB 1001's pages: its detail, its versions, and the roll calls it did not have.
    # The roll calls stored by the backfill are read back from the raw store.
    hb = next(b for b in recorded_bills() if p.bill_key(b) == "HB 1001")
    old = set(p.vote_ids(_cut(hb)))
    new = [p.vote_url(v) for v in p.vote_ids(hb) if v not in old]
    assert old and new
    assert sorted(bill_pages(http)) == sorted([p.bill_url(26699), p.versions_url(26699), *new])
    assert after.counts["votes_reused"] == len(old)
    # Raw first (rule 3): every page fetched is stored, and nothing read back is stored twice.
    stored = [p.sessions_url(), p.bill_status_url(71), *bill_pages(http)]
    assert sorted(raw_urls(conn, after.run_id)) == sorted(stored)


def test_a_second_run_over_the_same_payloads_writes_nothing(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Idempotency (rule 4): forget every digest, so all eight bills are read again. Each one
    hashes the same as its stored row: nothing reaches the committer and nothing is stored,
    and every roll call is read back instead of fetched."""
    backfill(conn, store)
    cursor = load_cursor(conn, p.SOURCE, p.SD).value
    save_cursor(conn, p.SOURCE, p.SD, Cursor({**cursor, "bills": {}}))
    seen = committed(monkeypatch)
    http = serve()
    again = run_live(conn, http, store, now=BEFORE + timedelta(minutes=5), sweep=0)
    assert_idempotent(conn, again)
    assert again is not None and again.counts["bills_changed"] == 8
    assert again.counts["hash_skipped"] == 8 == again.counts["unchanged"]
    assert seen == [] and raw_urls(conn, again.run_id) == []
    assert len(bill_pages(http)) == 16  # a detail and a versions list each; no roll call
    assert again.counts["votes_reused"] == 25
    assert sorted(load_cursor(conn, p.SOURCE, p.SD).value["bills"]) == RECORDED


def test_the_before_and_after_pair_still_writes_exactly_the_expected_events(
    conn: Any, store: LocalRawStore
) -> None:
    """The K-142 pair with the sweep on: the three unchanged bills it reads add nothing."""
    backfill(conn, store, serve(cut=RECORDED))
    after = run_live(conn, serve(), store, now=DAY)
    assert after is not None and after.status == "succeeded"
    assert after.counts["bills_changed"] == 5 and after.counts["swept"] == 3
    assert after.counts["hash_skipped"] == 3
    assert sorted(run_events(conn, after.run_id)) == sorted(EXPECTED)


# --- the sweep ----------------------------------------------------------------------------------


def test_the_sweep_rotates_through_the_bills_read_longest_ago(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    turns = []
    for minute in (0, 5, 10, 15):
        http = serve()
        run = run_live(conn, http, store, now=DAY.replace(minute=minute), sweep=3)
        assert_idempotent(conn, run)
        turns.append(read_bills(http))
    # Three bills a run, oldest read first (then by key), none twice in a day.
    assert turns == [RECORDED[0:3], RECORDED[3:6], RECORDED[6:8], []]
    # The next day it starts over from the bills read longest ago.
    http = serve()
    run_live(conn, http, store, now=DAY + timedelta(days=1), sweep=3)
    assert read_bills(http) == RECORDED[0:3]


def test_the_sweep_catches_a_change_the_listing_does_not_show(
    conn: Any, store: LocalRawStore
) -> None:
    """A version posted with no new action: the entry does not move, the sweep reads the bill,
    and its version.added is raised live."""
    open_session(conn)
    http = serve()
    hb = ids()["HB 1001"]
    versions = json.loads(body(p.versions_url(hb)))
    http.routes[p.versions_url(hb)] = Recorded(json.dumps(versions[:-1]).encode())
    assert_silent_backfill(conn, run_live(conn, http, store, now=BEFORE))
    swept = run_live(conn, serve(), store, now=DAY, sweep=1)
    assert swept is not None and swept.counts["bills_changed"] == 0
    assert swept.counts["swept"] == 1
    assert run_events(conn, swept.run_id) == [("HB 1001", "version.added")]


# --- failed bills ---------------------------------------------------------------------------


def test_a_failed_bill_is_retried_under_its_cap(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    backfill(conn, store, serve(cut=RECORDED))
    changed = ["HB 1001", "HB 1077", "SB 3", "SB 6", "SJR 501"]
    # Every changed bill fails on its detail.
    first = run_live(conn, serve(failing=changed), store, now=DAY, sweep=0)
    assert first is not None and first.status == "partial"
    assert len(first.errors) == 5 and first.counts["retry"] == 5
    retry = load_cursor(conn, p.SOURCE, p.SD).value["retry"]
    assert sorted(retry) == changed
    assert all(v["attempts"] == 1 and not v["quiet"] for v in retry.values())
    # Still failing, same entries: not changes, but retries, at most RETRY_PER_RUN a run.
    monkeypatch.setattr(live, "RETRY_PER_RUN", 2)
    http = serve(failing=changed)
    second = run_live(conn, http, store, now=DAY.replace(minute=5), sweep=0)
    assert second is not None and second.counts["bills_changed"] == 0
    assert second.counts["retried"] == 2 and second.counts["retries_waiting"] == 3
    assert read_bills(http) == ["HB 1001", "HB 1077"]
    # The next run takes the ones with fewest attempts first; the site has recovered.
    http = serve()
    third = run_live(conn, http, store, now=DAY.replace(minute=10), sweep=0)
    assert third is not None and third.status == "succeeded"
    assert read_bills(http) == ["SB 3", "SB 6"]
    retry = load_cursor(conn, p.SOURCE, p.SD).value["retry"]
    assert sorted(retry) == ["HB 1001", "HB 1077", "SJR 501"]
    rest = [third]
    for minute in (15, 20):
        run = run_live(conn, serve(), store, now=DAY.replace(minute=minute), sweep=0)
        assert run is not None and run.status == "succeeded"
        rest.append(run)
    assert load_cursor(conn, p.SOURCE, p.SD).value["retry"] == {}
    # Retried live, the five bills write exactly the events one clean run would.
    events = sorted(e for r in rest for e in run_events(conn, r.run_id))
    assert events == sorted(EXPECTED)


def test_a_bill_that_failed_in_the_backfill_is_written_quietly(
    conn: Any, store: LocalRawStore
) -> None:
    open_session(conn)
    first = run_live(conn, serve(failing=["SB 3"]), store, now=BEFORE)
    assert first is not None and first.status == "partial"
    retry = load_cursor(conn, p.SOURCE, p.SD).value["retry"]
    assert retry == {"SB 3": {"digest": retry["SB 3"]["digest"], "attempts": 1, "quiet": True}}
    later = run_live(conn, serve(), store, now=BEFORE + timedelta(minutes=5), sweep=0)
    assert later is not None and later.status == "succeeded"
    assert later.counts["retried"] == 1 and run_events(conn, later.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == 0
    assert load_cursor(conn, p.SOURCE, p.SD).value["retry"] == {}


def test_a_cursor_from_before_k279_keeps_its_quiet_bills(conn: Any, store: LocalRawStore) -> None:
    """The old cursor's `silent` list becomes quiet retries, so those bills stay backfills."""
    open_session(conn)
    run_live(conn, serve(failing=["SB 3"]), store, now=BEFORE)
    cursor = load_cursor(conn, p.SOURCE, p.SD).value
    old = {k: v for k, v in cursor.items() if k not in ("retry", "fetched")}
    save_cursor(conn, p.SOURCE, p.SD, Cursor({**old, "silent": ["SB 3"], "daily_on": None}))
    later = run_live(conn, serve(), store, now=BEFORE + timedelta(minutes=5), sweep=0)
    assert later is not None and later.status == "succeeded"
    assert later.counts["retried"] == 1 and run_events(conn, later.run_id) == []
    cursor = load_cursor(conn, p.SOURCE, p.SD).value
    assert cursor["retry"] == {} and "silent" not in cursor


def test_the_versions_recheck_is_spread_over_runs(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bills read live are rechecked the next day, at most RECHECK_PER_RUN a run in session."""
    backfill(conn, store, serve(cut=RECORDED))
    run_live(conn, serve(), store, now=DAY, sweep=0)  # five bills read live
    recent = load_cursor(conn, p.SOURCE, p.SD).value["recent"]
    assert sorted(recent) == ["HB 1001", "HB 1077", "SB 3", "SB 6", "SJR 501"]
    monkeypatch.setattr(live, "RECHECK_PER_RUN", 2)
    rechecked = []
    for minute in (0, 5, 10, 15):
        http = serve()
        run = run_live(conn, http, store, now=DAY + timedelta(days=1, minutes=minute), sweep=0)
        assert_idempotent(conn, run)
        assert run is not None and read_bills(http) == []  # versions unchanged
        rechecked.append(run.counts["versions_rechecked"])
    assert rechecked == [2, 2, 1, 0]
