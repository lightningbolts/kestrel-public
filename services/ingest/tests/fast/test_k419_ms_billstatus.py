"""K-419: Mississippi between sessions checks its change lists at every idle start and sweeps
once a day (decision 0477).

An idle start is the conditional GET of each watched change list (a 304 each when nothing
changed) and the bills a changed list names. The sweep (`SWEEP_OUT_OF_SESSION`) and the retries
run on the first live start of each Central day only (`swept_on`). On the K-124 fixtures
recorded once from billstatus.ls.state.ms.us; ReplayHttp answers only recorded URLs (rule 14).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from kestrel_ingest.adapters.ms_billstatus import live
from kestrel_ingest.adapters.ms_billstatus.parse import SESSIONS_URL, listing_url
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.identity import MS
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast.kit import ReplayHttp, assert_changes, assert_idempotent, count
from fast.test_k124_ms_billstatus_db import HOUSE_VOTE, SB2001, _before, recorded_routes

BACKFILL = "2026-11-27T12:00:00"
SWEEP = "2026-11-27T12:05:00"  # the day's first idle start: the sweep
CHECK = "2026-11-27T12:10:00"  # the next idle start: the cheap check
NEXT_DAY = "2026-11-28T12:00:00"


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


@pytest.fixture
def http() -> ReplayHttp:
    return ReplayHttp(recorded_routes())


def raw_rows(conn: Any) -> int:
    return count(conn, "select count(*) from ingest.raw_objects where source = 'ms-billstatus'")


def bills_state(conn: Any) -> str:
    cur = conn.cursor()
    cur.execute(
        "select coalesce(string_agg(b::text, '|' order by b.id), '') from core.bills b"
        " where b.jurisdiction_id = %s",
        (MS,),
    )
    out = str(cur.fetchone()[0])
    conn.commit()
    return out


def histories(urls: list[str]) -> list[str]:
    return [u for u in urls if "/pdf/history/" in u]


def swept_today(conn: Any, http: ReplayHttp, store: LocalRawStore) -> None:
    """The backfill out of session, then the day's first idle start, which sweeps every bill
    (27, under SWEEP_OUT_OF_SESSION): the same histories, so nothing is written."""
    first = live.run_live(conn, http, store, now=at(BACKFILL))
    assert first is not None and first.status == "succeeded", first and first.errors
    swept = live.run_live(conn, http, store, now=at(SWEEP))
    assert_idempotent(conn, swept)
    assert swept is not None and swept.counts["swept"] == 27
    assert live.State.load(load_cursor(conn, "ms-billstatus", MS).value).swept_on == "2026-11-27"


def test_mississippi_runs_at_the_default_idle_pace() -> None:
    assert idle_every("ms-billstatus") == fast.IDLE


def test_an_idle_start_with_no_change_costs_one_304_per_list(
    conn: Any, http: ReplayHttp, store: LocalRawStore
) -> None:
    swept_today(conn, http, store)
    raw, bills = raw_rows(conn), bills_state(conn)
    http.urls.clear()
    result = live.run_live(conn, http, store, now=at(CHECK))
    assert_idempotent(conn, result)
    assert result is not None and result.counts["requests"] == 2
    assert http.urls == [listing_url("2026"), listing_url("20261E")]
    assert result.counts["lists_unchanged"] == 2 and result.counts["swept"] == 0
    # Rule 4: nothing but the run log.
    assert raw_rows(conn) == raw and bills_state(conn) == bills


def test_an_idle_start_whose_list_changed_reads_only_that_bill(
    conn: Any, http: ReplayHttp, store: LocalRawStore
) -> None:
    after = dict(http.routes)
    _before(http)
    swept_today(conn, http, store)
    http.routes = after
    http.urls.clear()
    result = live.run_live(conn, http, store, now=at(CHECK))
    assert_changes(
        conn,
        result,
        [
            ("SB 2001", "action.added"),
            ("SB 2001", "action.added"),
            ("SB 2001", "action.added"),
            ("SB 2001", "action.added"),
            ("SB 2001", "action.added"),
            ("SB 2001", "bill.enacted"),
            ("SB 2001", "stage.changed"),
            ("SB 2001", "stage.changed"),
            ("SB 2001", "vote.recorded"),
        ],
    )
    # The changed list, then only SB 2001's history and its new roll call: no sweep.
    assert http.urls == [listing_url("2026"), listing_url("20261E"), SB2001, HOUSE_VOTE]


def test_the_first_start_of_the_next_day_sweeps_again(
    conn: Any, http: ReplayHttp, store: LocalRawStore
) -> None:
    swept_today(conn, http, store)
    live.run_live(conn, http, store, now=at(CHECK))
    http.urls.clear()
    result = live.run_live(conn, http, store, now=at(NEXT_DAY))
    assert_idempotent(conn, result)
    assert result is not None and result.counts["swept"] == 27
    assert http.urls[:3] == [SESSIONS_URL, listing_url("2026"), listing_url("20261E")]
    assert len(histories(http.urls)) == 27
    assert live.State.load(load_cursor(conn, "ms-billstatus", MS).value).swept_on == "2026-11-28"


def test_retries_wait_for_the_day_s_sweep_between_sessions(
    conn: Any, http: ReplayHttp, store: LocalRawStore
) -> None:
    swept_today(conn, http, store)
    value = load_cursor(conn, "ms-billstatus", MS).value
    value["retry"] = {"20261E/SB2001": {"attempts": 1}}
    save_cursor(conn, "ms-billstatus", MS, Cursor(value))
    http.urls.clear()
    result = live.run_live(conn, http, store, now=at(CHECK))
    assert result is not None and result.counts["requests"] == 2
    assert result.counts["retries_waiting"] == 1
    http.urls.clear()
    live.run_live(conn, http, store, now=at(NEXT_DAY))
    assert SB2001 in http.urls
    assert load_cursor(conn, "ms-billstatus", MS).value["retry"] == {}
