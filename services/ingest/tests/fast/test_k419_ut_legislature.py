"""K-419: Utah between sessions makes a cheap check at every idle start and sweeps once a day
(decision 0477).

le.utah.gov asks for a 10-second Crawl-delay, so the check is at most `IDLE_REQUESTS` (3): the
hourly listing when it is due and the due bills (here one bill customers watch), each a
conditional GET. The day's first run is the sweep of `SWEEP_OUT_OF_SESSION` bills. A bill the
listing newly names is read in the same start. The payloads are the K-132 recordings, replayed
by `ReplayHttp`, which lists every request (rule 14).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.ut_legislature import live
from kestrel_ingest.adapters.ut_legislature.parse import bill_url, listing_url
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.registry import idle_every

from fast.kit import ReplayHttp, assert_idempotent, assert_silent_backfill, count
from fast.test_k132_ut_legislature_db import BILLS, SESSION, routes, run

AUTUMN = datetime(2026, 11, 20, 9, 0)  # Mountain: the 2026 General Session is over
NEW = ["HB0003", "HCR001"]  # bills the listing names only on the change below
EARLY = [n for n in BILLS if n not in NEW]
WRITES = (
    "select (select count(*) from ingest.raw_objects) + (select count(*) from core.bills)"
    " + (select count(*) from core.bill_actions) + (select count(*) from core.bill_events)"
)


def watched(identifier: str) -> list[str]:
    return ["HB0001"]


def bills_read(http: ReplayHttp) -> list[str]:
    return [u.rsplit("/", 1)[1].removesuffix(".json") for u in http.urls if u.endswith(".json")]


def test_between_sessions_a_cheap_check_every_idle_start_and_a_daily_sweep(
    conn: Any, store: Any
) -> None:
    assert idle_every("ut-legislature") == fast.IDLE
    assert_silent_backfill(conn, run(conn, store, AUTUMN, ReplayHttp(routes(AUTUMN, EARLY))))

    # The day's first live run is the daily sweep. The fixture bills are filed but H.B. 1, and a
    # filed bill is swept at most every FINAL_RECHECK, so it reads H.B. 1 alone, a 304.
    http = ReplayHttp(routes(AUTUMN, EARLY))
    result = run(conn, store, AUTUMN + timedelta(minutes=5), http)
    assert_idempotent(conn, result)
    assert result.counts["rotation"] == 1 and bills_read(http) == ["HB0001"]

    # Within the idle pace, nothing is asked.
    http = ReplayHttp(routes(AUTUMN, EARLY))
    assert run(conn, store, AUTUMN + timedelta(minutes=7), http) is None
    assert http.urls == []

    # Ten minutes on: the cheap check. No listing is due and no bill is due, and the sweep
    # (which would read H.B. 1 again) waits for the next day: no request, nothing written but
    # the run log.
    writes = count(conn, WRITES)
    http = ReplayHttp(routes(AUTUMN, EARLY))
    result = run(conn, store, AUTUMN + timedelta(minutes=15), http)
    assert result is not None and result.status == "succeeded", result.errors
    assert http.urls == [] and result.counts["requests"] == 0
    assert result.counts["rotation"] == 0
    assert count(conn, WRITES) == writes

    # An hour after the last listing, with H.B. 1 watched (due every 10 minutes): the listing,
    # unchanged and so not stored again, and H.B. 1's conditional GET, a 304.
    http = ReplayHttp(routes(AUTUMN, EARLY))
    result = run(conn, store, AUTUMN + timedelta(minutes=65), http, watched=watched)
    assert result is not None and result.status == "succeeded", result.errors
    assert http.urls == [listing_url(SESSION), bill_url(SESSION, "HB0001")]
    assert result.counts["requests"] == 2 <= live.IDLE_REQUESTS
    assert result.counts["listing_unchanged"] == 1 and result.counts["rotation"] == 0
    assert count(conn, WRITES) == writes

    # The listing names two new bills: the same start reads them, past the check's budget.
    http = ReplayHttp(routes(AUTUMN))
    result = run(conn, store, AUTUMN + timedelta(minutes=130), http)
    assert result is not None and result.status == "succeeded", result.errors
    assert result.counts["changed"] >= len(NEW) and result.counts["queued"] == 0
    assert result.counts["requests"] > live.IDLE_REQUESTS
    assert set(NEW) <= set(bills_read(http)) and result.counts["rotation"] == 0
    assert count(conn, "select count(*) from core.bills") == len(BILLS)

    # The next Mountain day's first run sweeps again.
    http = ReplayHttp(routes(AUTUMN))
    result = run(conn, store, AUTUMN + timedelta(days=1), http)
    assert_idempotent(conn, result)
    assert result.counts["rotation"] == 1 and bills_read(http) == ["HB0001"]
