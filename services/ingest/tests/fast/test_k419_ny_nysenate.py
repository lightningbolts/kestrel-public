"""K-419: New York between sessions checks its update feed at every idle start and sweeps once
a day (decision 0477).

An idle start reads the update feed (one request when nothing changed) and the bills it names.
The 300-bill sweep and the retries run on the first live start of each New York day only
(`swept_on`). On the K-107 fixtures through `ReplayHttp`, which fails on any URL it was not
given (rule 14).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.ny_nysenate import endpoints
from kestrel_ingest.adapters.ny_nysenate.live import ensure_ny, run_live
from kestrel_ingest.adapters.ny_nysenate.parse import NY, SOURCE
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast.kit import ReplayHttp, assert_changes, assert_idempotent, count
from fast.test_k107_ny_db import KEY, T0, feed, routes

T1 = T0 + timedelta(minutes=10)  # the first idle start: the day's sweep
T2 = T1 + timedelta(minutes=5)  # the next idle start: the cheap check
NEXT_DAY = T0 + timedelta(days=1)


def start(conn: Any, store: LocalRawStore, http: ReplayHttp, now: datetime) -> RunResult | None:
    return run_live(conn, http, store, key=KEY, now=now)


def raw_rows(conn: Any) -> int:
    return count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE)


def bills_state(conn: Any) -> str:
    cur = conn.cursor()
    cur.execute(
        "select coalesce(string_agg(b::text, '|' order by b.id), '') from core.bills b"
        " where b.jurisdiction_id = %s",
        (NY,),
    )
    out = str(cur.fetchone()[0])
    conn.commit()
    return out


def bill_fetches(http: ReplayHttp) -> list[str]:
    return [u for u in http.urls if "/bills/2025/" in u and "idsOnly" not in u]


def swept_today(conn: Any, store: LocalRawStore) -> None:
    """The backfill out of session (an undated session), then the day's first idle start,
    which sweeps every committed bill."""
    ensure_ny(conn, 2025)
    first = start(conn, store, routes(), T0)
    assert first is not None and first.status == "succeeded", first and first.errors
    swept = start(conn, store, routes(feed=feed(T0, T1, "updates-quiet.json")), T1)
    assert_idempotent(conn, swept)
    assert swept is not None and swept.counts["bills_swept"] == 3
    assert load_cursor(conn, SOURCE, NY).value["swept_on"] == "2025-03-04"


def test_new_york_runs_at_the_default_idle_pace() -> None:
    assert idle_every("ny-nysenate") == fast.IDLE


def test_an_idle_start_with_no_change_reads_only_the_feed(conn: Any, store: LocalRawStore) -> None:
    swept_today(conn, store)
    raw, bills = raw_rows(conn), bills_state(conn)
    http = routes(feed=feed(T1, T2, "updates-quiet.json"))
    result = start(conn, store, http, T2)
    assert_idempotent(conn, result)
    assert result is not None
    assert result.counts["requests"] == 1 and http.urls == [
        endpoints.keyed(u, KEY) for u in feed(T1, T2, "updates-quiet.json")
    ]
    assert result.counts.get("bills_swept", 0) == 0
    # Rule 4: the quiet page has the bytes already stored, so nothing but the run log.
    assert raw_rows(conn) == raw and bills_state(conn) == bills
    assert result.counts["feed_same"] == 1


def test_an_idle_start_whose_feed_shows_a_change_reads_only_those_bills(
    conn: Any, store: LocalRawStore
) -> None:
    swept_today(conn, store)
    http = routes("after", feed(T1, T2, "updates-s1234.json"))
    result = start(conn, store, http, T2)
    assert_changes(
        conn,
        result,
        [("S 1234", "action.added"), ("S 1234", "stage.changed"), ("S 1234", "vote.recorded")],
    )
    # The feed names S1234 and A3005; A500 is not swept again the same day.
    assert sorted(bill_fetches(http)) == sorted(
        endpoints.keyed(endpoints.bill(2025, p), KEY) for p in ("A3005", "S1234")
    )
    assert result is not None and result.counts.get("bills_swept", 0) == 0


def test_the_first_start_of_the_next_day_sweeps_again(conn: Any, store: LocalRawStore) -> None:
    swept_today(conn, store)
    start(conn, store, routes(feed=feed(T1, T2, "updates-quiet.json")), T2)
    http = routes(feed=feed(T2, NEXT_DAY, "updates-quiet.json"))
    result = start(conn, store, http, NEXT_DAY)
    assert_idempotent(conn, result)
    # The sweep reads every committed bill again (A3005, whose Assembly vote is recent, through
    # the recheck): the same bytes, so nothing is written.
    assert result is not None
    assert result.counts["bills_swept"] + result.counts["bills_rechecked"] == 3
    assert len(bill_fetches(http)) == 3
    assert load_cursor(conn, SOURCE, NY).value["swept_on"] == "2025-03-05"


def test_retries_wait_for_the_day_s_sweep_between_sessions(conn: Any, store: LocalRawStore) -> None:
    swept_today(conn, store)
    value = load_cursor(conn, SOURCE, NY).value
    value["retry"] = {"2025/A500": {"attempts": 1, "backfill": False}}
    save_cursor(conn, SOURCE, NY, Cursor(value))
    http = routes(feed=feed(T1, T2, "updates-quiet.json"))
    result = start(conn, store, http, T2)
    assert result is not None and result.counts["requests"] == 1
    assert result.counts["retries_waiting"] == 1
    nxt = routes(feed=feed(T2, NEXT_DAY, "updates-quiet.json"))
    result = start(conn, store, nxt, NEXT_DAY)
    assert result is not None and endpoints.keyed(endpoints.bill(2025, "A500"), KEY) in nxt.urls
    assert load_cursor(conn, SOURCE, NY).value["retry"] == {}
