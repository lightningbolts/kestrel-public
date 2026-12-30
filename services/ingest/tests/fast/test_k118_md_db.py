"""K-118 Maryland fast adapter against a scratch database (decisions 0149, 0151 and 0254).

The source is played from fixtures recorded once from mgaleg.maryland.gov (fast/md_kit.py). A
bill "before" is its recorded page with the history rows from a date on taken out, and its
master list record with the fields that changed since put back; the "after" is the recording.
No test calls the source (rule 14).

The floor proceedings are served only while a chamber sits, so their format is not recorded
yet (TASKS.md K-118): the floor tests serve a made-up page that names bills. The runner reads
only bill numbers out of it, so the test does not depend on the layout.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.md_mgaleg import endpoints
from kestrel_ingest.adapters.md_mgaleg.live import ATTEMPTS, BUDGET, State, run_live
from kestrel_ingest.adapters.md_mgaleg.parse import MD, SOURCE
from kestrel_ingest.pipeline.precedence import PRIMARY_SOURCE
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast import md_kit as k
from fast.kit import (
    Recorded,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

OUT = datetime(2026, 11, 20, 15, 0, tzinfo=UTC)  # after sine die: out of session
SITTING = datetime(2026, 2, 6, 17, 0, tzinfo=UTC)  # noon in Annapolis, February 6, 2026


def state(conn: Any) -> State:
    return State.load(load_cursor(conn, SOURCE, MD).value)


def put_state(conn: Any, s: State) -> None:
    save_cursor(conn, SOURCE, MD, s.cursor())
    conn.commit()


def raws(conn: Any) -> int:
    return count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE)


def before_records(numbers: tuple[str, ...], cleared: set[str]) -> list[dict[str, Any]]:
    """The master list with no chapter yet for the bills in `cleared`."""
    return [
        {**r, "ChapterNumber": ""} if r["BillNumber"] in cleared else r for r in k.master(numbers)
    ]


# --- backfill ------------------------------------------------------------------------------------


def test_the_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    http = k.source()
    result = run_live(conn, http, store, now=OUT)
    assert_silent_backfill(conn, result)
    assert result is not None and result.counts["changed"] == len(k.SAMPLE)
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", MD) == 13
    # Every payload was stored raw: the list, each page, each roll call (rule 3).
    assert raws(conn) == 1 + len(k.SAMPLE) + 43
    assert (
        count(
            conn,
            "select count(*) from core.votes v join core.bills b on b.id = v.bill_id"
            " where b.jurisdiction_id = %s",
            MD,
        )
        == 43
    )
    s = state(conn)
    assert s.backfill is None and s.code == "2026RS" and len(s.digests) == len(k.SAMPLE)
    assert len(s.sheets) == 30  # every floor sheet, for reuse
    # Out of session, the change check is not made.
    assert http.posts == []


def test_a_stopped_backfill_resumes_silently(conn: Any, store: LocalRawStore) -> None:
    broken = k.source()
    broken.routes[endpoints.details("HB0390", k.CODE)] = Recorded(b"", "text/html", status=503)
    first = run_live(conn, broken, store, now=OUT)
    assert first is not None and run_events(conn, first.run_id) == []
    assert state(conn).silent == ["HB0390"]
    # The next run is due a day later, live; the bill the backfill missed stays silent.
    later = run_live(conn, k.source(), store, now=OUT + timedelta(days=1))
    assert later is not None and later.status == "succeeded", later and later.errors
    assert run_events(conn, later.run_id) == []
    assert state(conn).silent == []
    assert (
        count(
            conn,
            "select count(*) from core.bills where bill_type = 'HB' and"
            " base_number = 390 and jurisdiction_id = %s",
            MD,
        )
        == 1
    )


# --- idempotency ---------------------------------------------------------------------------------


def test_the_same_list_twice_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    run_live(conn, k.source(), store, now=OUT)
    stored = raws(conn)
    # Out of session the runner runs at its idle pace (decision 0461).
    assert run_live(conn, k.source(), store, now=OUT + timedelta(minutes=2)) is None
    # A day later: the list answers 304, nothing else is read.
    http = k.source()
    result = run_live(conn, http, store, now=OUT + timedelta(days=1))
    assert_idempotent(conn, result)
    assert result is not None and result.counts["master_unchanged"] == 1
    assert http.urls == [k.master_url()]
    # Republished with a new ETag and status stamp but no change: still nothing.
    restamped = [{**r, "StatusCurrentAsOf": "2026-11-28T08:00:00"} for r in k.master()]
    http = k.source(records=restamped, etag='"list-2"')
    result = run_live(conn, http, store, now=OUT + timedelta(days=2))
    assert_idempotent(conn, result)
    assert result is not None and result.counts["master_changed"] == 0
    assert http.urls == [k.master_url()]
    assert raws(conn) == stored + 1  # the republished list only


def test_the_same_pages_twice_write_no_events(conn: Any, store: LocalRawStore) -> None:
    run_live(conn, k.source(), store, now=OUT)
    s = state(conn)
    s.pending = list(k.SAMPLE)  # read every bill again from the same payloads
    put_state(conn, s)
    http = k.source()
    result = run_live(conn, http, store, now=OUT + timedelta(days=1))
    assert_idempotent(conn, result)
    assert result is not None and result.counts["changed"] == 0
    # Floor sheets already stored are read back from the raw store, not fetched again.
    assert not any("/votes/" in u for u in http.urls)
    assert sum("/votes_comm/" in u for u in http.urls) == 13


# --- change detection ----------------------------------------------------------------------------


def test_a_changed_record_and_page_write_exactly_the_new_events(
    conn: Any, store: LocalRawStore
) -> None:
    numbers = ("HB0007", "HB0862", "HB0390")
    cut = date(2026, 4, 6)
    pages = {n: k.cut_page(n, cut) for n in ("HB0007", "HB0862")}
    run_live(
        conn,
        k.source(numbers, pages=pages, records=before_records(numbers, {"HB0007", "HB0862"})),
        store,
        now=OUT,
    )
    http = k.source(numbers, etag='"list-2"')
    result = run_live(conn, http, store, now=OUT + timedelta(days=1))
    assert result is not None and result.counts["master_changed"] == 2
    assert not any("hb0390" in u for u in http.urls)  # its record did not change
    assert_changes(conn, result, EXPECTED_AFTER_APRIL_6)


# HB 7: the Senate third reading (April 6) with its roll call, "Returned Passed", and the
# Governor's signature (chapter 30). HB 862: the Senate committee report, second and third
# readings with the roll call, the veto, both overrides with their roll calls, and the
# enactment. Each stage change is an event; enactment and veto are named.
EXPECTED_AFTER_APRIL_6 = [
    *[("HB 7", "action.added")] * 3,
    ("HB 7", "bill.enacted"),
    *[("HB 7", "stage.changed")] * 2,
    ("HB 7", "vote.recorded"),
    *[("HB 862", "action.added")] * 11,
    ("HB 862", "bill.enacted"),
    ("HB 862", "bill.vetoed"),
    *[("HB 862", "stage.changed")] * 3,
    *[("HB 862", "vote.recorded")] * 3,
]


# --- the floor -----------------------------------------------------------------------------------


def sitting_cursor(conn: Any, store: LocalRawStore, http: k.MarylandHttp) -> None:
    """A finished backfill made during the session, a minute before."""
    result = run_live(conn, http, store, now=SITTING - timedelta(minutes=1))
    assert_silent_backfill(conn, result)


def proceedings(*bills: str) -> Recorded:
    """A stand-in for the proceedings page (its real layout is recorded in January)."""
    items = "".join(f"<li>{b} - Third Reading Passed</li>" for b in bills)
    return Recorded(f"<html><body><ul>{items}</ul></body></html>".encode(), "text/html")


def test_a_floor_action_is_read_in_the_same_run(conn: Any, store: LocalRawStore) -> None:
    numbers = ("HB0001", "HB0390")
    day = date(2026, 2, 6)
    sitting_cursor(conn, store, k.source(numbers, pages={"HB0001": k.cut_page("HB0001", day)}))
    after = k.cut_page("HB0001", day + timedelta(days=1))  # the third reading, 12:30 PM
    http = k.source(
        numbers,
        pages={"HB0001": after},
        proceedings={"house": proceedings("HB 1", "HB 9999")},
        checks={"house": {"ProceedingsChanged": True}, "senate": {"ProceedingsChanged": False}},
    )
    result = run_live(conn, http, store, now=SITTING)
    assert result is not None and result.status == "succeeded", result and result.errors
    # The master list was read a minute ago: not due. The floor named HB 1, so it was read.
    assert k.master_url() not in http.urls
    assert result.counts["floor_bills"] == 1 and result.counts["floor_unknown_bills"] == 1
    assert_changes(conn, result, EXPECTED_THIRD_READING)
    assert len(http.posts) == 2
    # The proceedings were stored raw before they were read (rule 3).
    assert (
        count(
            conn,
            "select count(*) from ingest.raw_objects where source = %s and url like %s",
            SOURCE,
            "%GetProceedings/house%",
        )
        == 1
    )
    # The same proceedings a minute later: unchanged, no bill read.
    http2 = k.source(
        numbers,
        pages={"HB0001": after},
        proceedings={"house": proceedings("HB 1", "HB 9999")},
        checks={"house": {"ProceedingsChanged": True}, "senate": {"ProceedingsChanged": False}},
    )
    again = run_live(conn, http2, store, now=SITTING + timedelta(minutes=1))
    assert_idempotent(conn, again)
    assert again is not None and again.counts["proceedings_unchanged"] == 1
    assert not any("Details" in u for u in http2.urls)


# The House third reading of HB 1 (97-30): the action, its roll call, and the stage change.
EXPECTED_THIRD_READING = [
    ("HB 1", "action.added"),
    ("HB 1", "stage.changed"),
    ("HB 1", "vote.recorded"),
]


def test_the_proceedings_are_reread_within_five_minutes(conn: Any, store: LocalRawStore) -> None:
    # The change check may say nothing changed (its meaning in session is unconfirmed): the
    # proceedings are read anyway once FLOOR_RECHECK has passed, so the bound holds.
    numbers = ("HB0390",)
    sitting_cursor(conn, store, k.source(numbers))
    quiet = {c: {"ProceedingsChanged": False} for c in endpoints.CHAMBERS}
    http = k.source(numbers, checks=quiet)
    first = run_live(conn, http, store, now=SITTING)
    # The backfill read nothing of the floor, so both chambers are due; neither is sitting.
    assert first is not None and first.counts["proceedings_unavailable"] == 2
    assert first.status == "succeeded" and first.errors == []
    http = k.source(numbers, checks=quiet)
    run_live(conn, http, store, now=SITTING + timedelta(minutes=2))
    assert not any("GetProceedings" in u for u in http.urls)
    http = k.source(numbers, checks=quiet)
    run_live(conn, http, store, now=SITTING + timedelta(minutes=4))
    assert sum("GetProceedings" in u for u in http.urls) == 2


def test_the_budget_leaves_the_rest_for_the_next_start(
    conn: Any, store: LocalRawStore, monkeypatch: Any
) -> None:
    from kestrel_ingest.adapters.md_mgaleg import live

    numbers = ("HB0001", "HB0390", "HB0007")
    sitting_cursor(conn, store, k.source(numbers))
    s = state(conn)
    s.pending = ["HB0390", "HB0007"]
    put_state(conn, s)
    monkeypatch.setattr(live, "BACKFILL_CHUNK", 1)
    ticks = iter([0.0, 0.0])  # the start, then one chunk inside the budget; then spent
    http = k.source(
        numbers,
        proceedings={"house": proceedings("HB 1")},
        checks={"house": {"ProceedingsChanged": True}, "senate": {"ProceedingsChanged": False}},
    )
    result = run_live(conn, http, store, now=SITTING, clock=lambda: next(ticks, BUDGET))
    assert result is not None and result.status == "succeeded", result and result.errors
    # The floor bill went first; the others wait in the cursor for the next start.
    details = [u for u in http.urls if "Details" in u]
    assert details == [endpoints.details("HB0001", k.CODE)]
    assert state(conn).pending == ["HB0390", "HB0007"]
    assert result.counts["pending"] == 2


def test_a_failing_bill_is_retried_then_reported(conn: Any, store: LocalRawStore) -> None:
    numbers = ("HB0390",)
    run_live(conn, k.source(numbers), store, now=OUT)
    s = state(conn)
    s.pending = ["HB0390"]
    put_state(conn, s)
    for day in range(1, ATTEMPTS + 1):
        http = k.source(numbers)
        http.routes[endpoints.details("HB0390", k.CODE)] = Recorded(b"", "text/html", status=503)
        result = run_live(conn, http, store, now=OUT + timedelta(days=day))
        assert result is not None
        if day < ATTEMPTS:
            assert result.status == "succeeded" and state(conn).retry == {"HB0390": day}
    assert result is not None
    assert result.status == "partial" and "gave up" in result.errors[0]["error"]
    assert state(conn).retry == {}


# --- registry ------------------------------------------------------------------------------------


def test_maryland_is_the_primary_source(conn: Any) -> None:
    assert PRIMARY_SOURCE[MD] == SOURCE
    assert (
        count(
            conn,
            "select count(*) from ingest.freshness_targets where adapter = %s"
            " and target = interval '5 minutes' and in_session_only",
            SOURCE,
        )
        == 1
    )
