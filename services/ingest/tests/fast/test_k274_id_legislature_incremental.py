"""K-274: Idaho live runs fetch only what changed (decision 0352).

The recorded 2026 pages are replayed as in `test_k155_id_legislature_db` (no test calls the site,
rule 14). A measure page whose parsed part (`parse.page_digest`) is the one last committed is not
stored, parsed or committed, so the rotation costs one request a measure and no database work.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.id_legislature import endpoints
from kestrel_ingest.adapters.id_legislature import live as id_live
from kestrel_ingest.adapters.id_legislature.live import State, run_live
from kestrel_ingest.adapters.id_legislature.parse import ID, SOURCE, page_digest, parse_bill
from kestrel_ingest.adapters.id_legislature.record import BILLS
from kestrel_ingest.pipeline.normalize import content_hash, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from fast.kit import Recorded, ReplayHttp, assert_changes, assert_idempotent, count, run_events
from fast.test_k155_id_legislature_db import (
    T0,
    T1,
    YEAR,
    backfill,
    bill_page,
    fetched,
    http,
    page,
    seed,
    utc,
)

LISTED = sorted(set(BILLS) - {"S1422", "S1441", "H0968"})  # introduced by March 6


def later(at: tuple[datetime, date], minutes: int) -> tuple[datetime, date]:
    return at[0] + timedelta(minutes=minutes), at[1]


def go(
    conn: Any, store: LocalRawStore, at: tuple[datetime, date], replay: ReplayHttp, **kw: Any
) -> Any:
    return run_live(conn, replay, store, now=utc(at[0]), **kw)


def raw_count(conn: Any) -> int:
    return count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE)


def state(conn: Any) -> State:
    return State.load(load_cursor(conn, SOURCE, ID).value)


# --- the digest -----------------------------------------------------------------------------------


@pytest.mark.parametrize("number", BILLS)
def test_the_same_page_parses_to_the_same_hash(number: str) -> None:
    body = page(f"bill-{number}")
    first, second = (normalize(parse_bill(body, YEAR, number)) for _ in range(2))
    assert content_hash(first) == content_hash(second)
    assert page_digest(body) == page_digest(body)


def test_the_digest_ignores_the_frame_and_sees_the_history() -> None:
    body = page("bill-H0500")
    assert b'"nonce":"fa3d23328c"' in body
    assert page_digest(body.replace(b"fa3d23328c", b"0123456789")) == page_digest(body)
    cut, kept, total = bill_page("H0500", T0[1])
    assert kept < total and page_digest(cut) != page_digest(body)


# --- the runs -----------------------------------------------------------------------------------


def test_an_unchanged_list_reads_no_measure_page(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    assert sorted(k.split("/")[1] for k in state(conn).pages) == LISTED
    stored = raw_count(conn)
    replay = http(T0)
    result = go(conn, store, later(T0, 5), replay, rotate=0)
    assert_idempotent(conn, result)
    assert result is not None and result.counts["requests"] == 1
    assert fetched(replay) == [] and result.counts["list_unchanged"] == 1
    assert raw_count(conn) == stored


def test_a_changed_listing_reads_and_writes_only_its_measures(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    replay = http(T1)
    result = go(conn, store, T1, replay, rotate=0)
    assert fetched(replay) == ["H0500", "H0610", "H0674", "SCR114"]
    assert result is not None and result.counts["changed"] == 4
    assert len(run_events(conn, result.run_id)) == 14  # as in test_k155 (the exact list there)


def test_a_changed_page_the_list_missed_writes_exactly_its_events(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    stored = raw_count(conn)
    # The list still reads as on March 6, but SCR 114's page has its March 10 report.
    replay = http(T0)
    replay.routes[endpoints.bill(YEAR, "SCR114")] = Recorded(bill_page("SCR114", T1[1])[0])
    result = go(conn, store, later(T0, 5), replay, rotate=len(LISTED))
    assert sorted(fetched(replay)) == LISTED  # the rotation read every measure
    assert result is not None
    assert result.counts["pages_unchanged"] == len(LISTED) - 1
    assert result.counts["parsed"] == 1 and result.counts["changed"] == 1
    assert_changes(
        conn,
        result,
        [("SCR 114", "action.added"), ("SCR 114", "stage.changed")],
    )
    assert raw_count(conn) == stored + 1  # only SCR 114's new page is stored


def test_the_same_payloads_twice_write_nothing(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    go(conn, store, T1, http(T1), rotate=0)
    stored = raw_count(conn)
    # Every measure read again: the list is unchanged and every page is the one committed.
    replay = http(T1)
    again = go(conn, store, later(T1, 5), replay, rotate=len(BILLS))  # all 12 listed
    assert_idempotent(conn, again)
    assert again is not None and sorted(fetched(replay)) == LISTED
    assert again.counts["pages_unchanged"] == len(LISTED)
    assert again.counts["parsed"] == 0 and again.counts["changed"] == 0
    assert raw_count(conn) == stored


def test_the_rotation_moves_on_each_run(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    stored = raw_count(conn)
    seen: list[str] = []
    for i in range(3):
        replay = http(T0)
        result = go(conn, store, later(T0, 5 * (i + 1)), replay, rotate=4)
        assert_idempotent(conn, result)
        assert result is not None and result.counts["rotated"] == 4
        assert result.counts["parsed"] == 0  # no page reached the committer
        seen += fetched(replay)
    assert sorted(seen) == LISTED  # 12 measures in three runs of 4, none twice
    assert raw_count(conn) == stored


def test_in_session_the_rotation_defaults_to_ten(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    replay = http(T0)
    result = go(conn, store, later(T0, 5), replay)
    assert result is not None and result.counts["rotated"] == id_live.ROTATE_IN_SESSION == 10
    assert result.counts["requests"] == 11


def test_a_failed_measure_is_retried_under_its_cap(
    conn: Any, store: LocalRawStore, monkeypatch: Any
) -> None:
    monkeypatch.setattr(id_live, "RETRY_PER_RUN", 2)
    backfill(conn, store)
    failing = ["H0500", "H0610", "H0674", "SCR114"]
    replay = http(T1)
    for number in failing:
        replay.routes[endpoints.bill(YEAR, number)] = Recorded(b"busy", "text/html", status=503)
    first = go(conn, store, T1, replay, rotate=0)
    assert first is not None and first.status == "partial"
    assert sorted(state(conn).retry) == [f"{YEAR}/{n}" for n in sorted(failing)]
    assert run_events(conn, first.run_id) == []

    # Still failing: only two are retried, fewest attempts first, then by key.
    replay = http(T1)
    for number in failing:
        replay.routes[endpoints.bill(YEAR, number)] = Recorded(b"busy", "text/html", status=503)
    second = go(conn, store, later(T1, 5), replay, rotate=0)
    assert second is not None and fetched(replay) == ["H0500", "H0610"]
    assert second.counts["retries_waiting"] == 2
    assert state(conn).retry == {
        f"{YEAR}/H0500": 2,
        f"{YEAR}/H0610": 2,
        f"{YEAR}/H0674": 1,
        f"{YEAR}/SCR114": 1,
    }

    # The site answers again: the two with fewer attempts go first and write their events.
    third_replay = http(T1)
    third = go(conn, store, later(T1, 10), third_replay, rotate=0)
    assert fetched(third_replay) == ["H0674", "SCR114"]
    assert_changes(
        conn,
        third,
        [
            ("H 674", "action.added"),
            ("H 674", "action.added"),
            ("H 674", "stage.changed"),
            ("SCR 114", "action.added"),
            ("SCR 114", "stage.changed"),
        ],
    )
    fourth_replay = http(T1)
    fourth = go(conn, store, later(T1, 15), fourth_replay, rotate=0)
    assert fetched(fourth_replay) == ["H0500", "H0610"]
    assert fourth is not None and fourth.status == "succeeded"
    assert len(run_events(conn, fourth.run_id)) == 9  # with two Senate floor sponsors (K-364)
    assert state(conn).retry == {}


def test_last_years_list_is_read_once_a_day_in_session(conn: Any, store: LocalRawStore) -> None:
    """The 2025 session is tracked (the year before), but closed: during the 2026 session its
    list page (3.5 MB) is read on the first run of each day only."""
    seed(conn)
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2025', '2025 Regular Session', 'regular', true,"
        " '2025-01-06', '2025-04-04')",
        (ID,),
    )
    conn.commit()

    def replay_of(at: tuple[datetime, date]) -> ReplayHttp:
        replay = http(at)
        for url, rec in list(replay.routes.items()):
            replay.routes[url.replace(f"/{YEAR}/", "/2025/")] = rec
        return replay

    backfill_replay = replay_of(T0)
    first = run_live(conn, backfill_replay, store, now=utc(T0[0]))
    assert first is not None and first.counts["changed"] == 2 * len(LISTED)

    morning = go(conn, store, later(T0, 5), replay_of(T0), rotate=0)
    assert morning is not None and morning.counts["requests"] == 2  # both lists, unchanged
    noon = go(conn, store, later(T0, 10), replay_of(T0), rotate=0)
    assert noon is not None and noon.counts["requests"] == 1
    assert noon.counts["list_not_due"] == 1
    tomorrow = go(conn, store, (T0[0] + timedelta(days=1), T0[1]), replay_of(T0), rotate=0)
    assert tomorrow is not None and tomorrow.counts["requests"] == 2
