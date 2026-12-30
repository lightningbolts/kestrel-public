"""K-1198 Idaho: between sessions a measure is read once a Mountain day (decision 0974).

The rotation out of session was written for one run a day; the runner now starts every 5
minutes. On the K-155 payloads: the day's later starts read the list alone; a change the list
does not show is found by the next day's read; a change it does show is read at once on any
start; a measure that fails until its retries run out is still read the same day, even when it was
read without error that morning; failures do not
hold back the other measures; and in session the rotation reads as before. On the last day a
year is tracked its measures are rotated all day; and a measure whose backfill failed is never
rotated, so its history writes no event.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.id_legislature import endpoints, live
from kestrel_ingest.adapters.id_legislature.live import run_live
from kestrel_ingest.adapters.id_legislature.parse import ID, SOURCE
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from fast.kit import Recorded, assert_idempotent, count, run_events
from fast.test_k155_id_legislature_db import (
    T0,
    T1,
    YEAR,
    backfill,
    bill_page,
    fetched,
    http,
    run,
    seed,
    utc,
)

NOON = datetime(2026, 4, 10, 12, 0)  # a week after sine die
MARCH = date(2026, 3, 10)  # the journals as of T1
APRIL = date(2026, 4, 9)


def test_each_measure_is_read_once_a_day_between_sessions(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run(conn, store, T1)
    first, replay = run(conn, store, (NOON, MARCH))
    everything = fetched(replay)
    assert len(everything) > 10 and first.counts["rotated"] == len(everything)
    for start in (1, 2, 3):
        again, replay = run(conn, store, (NOON + timedelta(minutes=5 * start), MARCH))
        assert_idempotent(conn, again)
        assert fetched(replay) == [] and again.counts["requests"] == 1  # the list
        assert again.counts["read_today"] == len(everything)
    # Just before local midnight: still the same day. Just after it: the next day's reads.
    _, replay = run(conn, store, (datetime(2026, 4, 10, 23, 55), MARCH))
    assert fetched(replay) == []
    _, replay = run(conn, store, (datetime(2026, 4, 11, 0, 0), MARCH))
    assert fetched(replay) == everything


def test_a_change_the_list_does_not_show_is_found_the_next_day(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    run(conn, store, T1)
    run(conn, store, (NOON, MARCH))
    tomorrow = NOON + timedelta(days=1)
    replay = http((tomorrow, MARCH))
    page = Recorded(bill_page("H0500", APRIL)[0], "text/html")
    replay.routes[endpoints.bill(YEAR, "H0500")] = page
    result = run_live(conn, replay, store, now=utc(tomorrow))
    assert result is not None
    events = run_events(conn, result.run_id)
    assert events and {bill for bill, _ in events} == {"H 500"}


def test_a_change_on_the_list_is_read_at_once(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run(conn, store, T1)
    run(conn, store, (NOON, MARCH))  # every measure has had its read of the day
    result, replay = run(conn, store, (NOON + timedelta(minutes=5), APRIL))
    assert "H0500" in fetched(replay)
    assert "H 500" in {bill for bill, _ in run_events(conn, result.run_id)}


def test_in_session_the_rotation_reads_as_before(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run(conn, store, T1)
    for minutes in (2, 4):
        result, _ = run(conn, store, (T1[0] + timedelta(minutes=minutes), T1[1]))
        assert result.counts["rotated"] == 10 and result.counts["read_today"] == 0


BUSY = Recorded(b"busy", "text/html", status=503)


def broken_start(conn: Any, store: LocalRawStore, at: datetime, numbers: list[str]) -> Any:
    replay = http((at, MARCH))
    for number in numbers:
        replay.routes[endpoints.bill(YEAR, number)] = BUSY
    result = run_live(conn, replay, store, now=utc(at))
    assert result is not None
    return result, fetched(replay)


def test_a_measure_whose_retries_run_out_is_read_the_same_day(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """H 500 fails at every start and is given up more than once. The start after it answers
    again reads it and writes the change that no list row shows."""
    monkeypatch.setattr(live, "RETRY_LIMIT", 3)
    backfill(conn, store)
    run(conn, store, T1)
    gave_up = 0
    for i in range(7):
        result, read = broken_start(conn, store, NOON + timedelta(minutes=5 * i), ["H0500"])
        assert "H0500" in read and (i == 0 or read == ["H0500"])
        gave_up += sum("gave up" in e["error"] for e in result.errors)
    assert gave_up == 2
    at = NOON + timedelta(minutes=35)
    replay = http((at, MARCH))
    page = Recorded(bill_page("H0500", APRIL)[0], "text/html")
    replay.routes[endpoints.bill(YEAR, "H0500")] = page
    result = run_live(conn, replay, store, now=utc(at))
    assert result is not None and fetched(replay) == ["H0500"]
    assert {bill for bill, _ in run_events(conn, result.run_id)} == {"H 500"}


def test_failures_do_not_hold_back_the_other_measures(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Four measures fail for two days with room for three a start. They were read longest ago,
    so they would come first at every start."""
    monkeypatch.setattr(live, "ROTATE_OUT_OF_SESSION", 3)
    monkeypatch.setattr(live, "RETRY_PER_RUN", 1)
    backfill(conn, store)
    run(conn, store, T1)
    everything = set(fetched(run(conn, store, (NOON - timedelta(days=1), MARCH), rotate=50)[1]))
    bad = sorted(everything)[:4]
    for day in (0, 1):
        read: set[str] = set()
        for i in range(10):
            at = NOON + timedelta(days=day, minutes=5 * i)
            read |= set(broken_start(conn, store, at, bad)[1])
        assert read == everything, day


def cursor(conn: Any) -> dict[str, Any]:
    value = load_cursor(conn, SOURCE, ID).value
    conn.commit()
    return value


def test_a_change_that_fails_after_a_good_read_is_not_put_off_a_day(
    conn: Any, store: LocalRawStore
) -> None:
    """H 500 is read without error at 9. Its list row changes at 10 and its page fails until its
    retries run out, by when the row is no longer news. It is read again as soon as the page
    answers, and its last committed digest was kept through the failures."""
    backfill(conn, store)
    run(conn, store, T1)
    nine = NOON - timedelta(hours=3)
    run(conn, store, (nine, MARCH))
    digest = cursor(conn)["pages"]["2026/H0500"]
    gave_up = 0
    for i in range(live.RETRY_LIMIT + 2):
        at = nine + timedelta(hours=1, minutes=5 * i)
        replay = http((at, APRIL))
        replay.routes[endpoints.bill(YEAR, "H0500")] = BUSY
        result = run_live(conn, replay, store, now=utc(at))
        assert result is not None and "H0500" in fetched(replay), i
        assert i == 0 or fetched(replay) == ["H0500"]
        gave_up += sum("gave up" in e["error"] for e in result.errors)
    held = cursor(conn)
    assert gave_up == 1 and held["pages"]["2026/H0500"] == digest
    assert "2026/H0500" not in held["fetched"]
    at = nine + timedelta(hours=3)
    result, replay = run(conn, store, (at, APRIL))
    assert fetched(replay) == ["H0500"]
    assert {bill for bill, _ in run_events(conn, result.run_id)} == {"H 500"}
    assert fetched(run(conn, store, (at + timedelta(minutes=5), APRIL))[1]) == []


def test_in_session_a_failed_read_keeps_its_place(conn: Any, store: LocalRawStore) -> None:
    """In session nothing changes: a failed measure keeps the time it was last read, so the
    rotation's order is the one it had."""
    backfill(conn, store)
    run(conn, store, T1)
    before = cursor(conn)["fetched"]["2026/H0500"]
    _, read = broken_start(conn, store, T1[0] + timedelta(minutes=5), ["H0500"])
    assert "H0500" in read and cursor(conn)["retry"] == {"2026/H0500": 1}
    assert cursor(conn)["fetched"]["2026/H0500"] == before


def corrected(conn: Any, store: LocalRawStore, at: datetime) -> tuple[Any, list[str]]:
    """A start at which H 500's page has changed and its list row has not."""
    replay = http((at, MARCH))
    page = Recorded(bill_page("H0500", APRIL)[0], "text/html")
    replay.routes[endpoints.bill(YEAR, "H0500")] = page
    result = run_live(conn, replay, store, now=utc(at))
    assert result is not None
    return result, fetched(replay)


def test_a_correction_on_a_years_last_day_is_read_that_day(conn: Any, store: LocalRawStore) -> None:
    """2026 is tracked through December 31, 2027. Its measures are read just after midnight, and
    H 500 is corrected at 9 with no list row to show it. No later day reads it, so this one does."""
    backfill(conn, store)
    run(conn, store, T1)
    last = datetime(2027, 12, 31)
    _, replay = run(conn, store, (last + timedelta(minutes=5), MARCH))
    everything = fetched(replay)
    assert "H0500" in everything
    result, read = corrected(conn, store, last + timedelta(hours=9))
    assert read == everything
    assert {bill for bill, _ in run_events(conn, result.run_id)} == {"H 500"}
    run(conn, store, (last + timedelta(days=1), MARCH))
    assert cursor(conn)["fetched"] == {}  # 2028: the year is no longer tracked


def test_a_failed_read_on_a_years_last_day_keeps_its_place(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    last = datetime(2027, 12, 31)
    run(conn, store, (last, MARCH))
    before = cursor(conn)["fetched"]["2026/H0500"]
    broken_start(conn, store, last + timedelta(minutes=5), ["H0500"])
    assert cursor(conn)["fetched"]["2026/H0500"] == before


@pytest.mark.parametrize("last", [datetime(2026, 12, 31), datetime(2027, 12, 30)])
def test_on_other_days_a_year_keeps_the_daily_rule(
    conn: Any, store: LocalRawStore, last: datetime
) -> None:
    """December 31 of the year itself, and the day before its last one."""
    backfill(conn, store)
    run(conn, store, (last, MARCH))
    assert fetched(run(conn, store, (last + timedelta(hours=9), MARCH))[1]) == []


def failed_backfill(conn: Any, store: LocalRawStore, n: int) -> list[str]:
    """A first run in which `n` measures fail, so they wait in the quiet queue."""
    seed(conn)
    replay = http(T0)
    numbers = sorted(u.rsplit("/", 1)[1] for u in _pages(replay))[:n]
    for number in numbers:
        replay.routes[endpoints.bill(YEAR, number)] = BUSY
    run_live(conn, replay, store, now=utc(T0[0]))
    assert sorted(cursor(conn)["quiet"]) == [f"2026/{number}" for number in numbers]
    return numbers


def _pages(replay: Any) -> list[str]:
    """The measure pages of the March 6 list."""
    listed = replay.routes[endpoints.status_list(YEAR)].body
    urls = [u.rstrip("/") for u in replay.routes if u != endpoints.status_list(YEAR)]
    return [u for u in urls if f'id="bill{u.rsplit("/", 1)[1]}"'.encode() in listed]


def test_a_failed_backfill_never_becomes_an_alert(conn: Any, store: LocalRawStore) -> None:
    """More measures wait in the quiet queue than a start retries. The rotation leaves the rest
    alone, so the next start reads them silently: no event for any of their history."""
    waiting = failed_backfill(conn, store, live.RETRY_PER_RUN + 1)
    first, replay = run(conn, store, (NOON, T0[1]))
    assert run_events(conn, first.run_id) == []
    assert waiting[-1] not in fetched(replay)
    assert cursor(conn)["quiet"] == {f"2026/{waiting[-1]}": 1}
    second, replay = run(conn, store, (NOON + timedelta(minutes=5), T0[1]))
    assert fetched(replay) == [waiting[-1]] and cursor(conn)["quiet"] == {}
    assert run_events(conn, second.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == 0
    assert set(cursor(conn)["pages"]) >= {f"2026/{number}" for number in waiting}


def test_a_changed_row_still_settles_a_quiet_measure(conn: Any, store: LocalRawStore) -> None:
    """A list row that really changed is news: its measure is read live at once, as before."""
    failed_backfill(conn, store, 99)
    result, replay = run(conn, store, (NOON, MARCH))
    assert "H0500" in fetched(replay) and "2026/H0500" not in cursor(conn)["quiet"]
    assert "H 500" in {bill for bill, _ in run_events(conn, result.run_id)}
