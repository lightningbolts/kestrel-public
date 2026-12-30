"""K-419: between sessions Ohio checks its lists at every idle start and sweeps once an Eastern
day (decision 0477).

The payloads are the K-114 recordings, served as in K-283 (`test_k283_oh_solar_incremental`) on
Friday, November 20, 2026, a day with no calendar and no meeting. Here the general assembly's
session row ends on November 19, so Friday is between sessions. No test calls the API (rule 14).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.oh_solar.parse import OH
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.registry import idle_every

from fast.kit import count
from fast.oh_solar_kit import SolarReplay, listing, rows
from fast.test_k283_oh_solar_incremental import (
    FRIDAY,
    bill_urls,
    cursor,
    friday,
    raw_rows,
    run,
)


def out_of_session(conn: Any) -> None:
    conn.cursor().execute(
        "update core.sessions set end_date = '2026-11-19'"
        " where jurisdiction_id = %s and identifier = '136'",
        (OH,),
    )
    conn.commit()


def swept(conn: Any, store: Any) -> datetime:
    """The backfill (in session), then the first idle start of Friday: it sweeps every bill.
    Returns its time."""
    run(conn, SolarReplay(friday()), store, FRIDAY - timedelta(hours=1))
    out_of_session(conn)
    first = FRIDAY - timedelta(minutes=50)
    result = run(conn, SolarReplay(friday()), store, first)
    assert result is not None and result.counts["rotated"] == 9  # every bill but H.R. 1
    assert cursor(conn)["swept_on"] == "2026-11-20"
    return first


def events_of(conn: Any) -> int:
    return count(
        conn,
        "select count(*) from core.bill_events e join core.bills b on b.id = e.bill_id"
        " where b.jurisdiction_id = %s",
        OH,
    )


def test_the_idle_pace_is_five_minutes() -> None:
    assert idle_every("oh-solar") == fast.IDLE


def test_an_idle_start_with_no_change_reads_the_five_lists_only(conn: Any, store: Any) -> None:
    first = swept(conn, store)
    events = events_of(conn)
    # 50 minutes on, the active bills would be due in session (40 minutes); between sessions
    # the start is the cheap check alone.
    http = SolarReplay(friday())
    check = run(conn, http, store, first + timedelta(minutes=50))
    assert check is not None and check.status == "succeeded", check.errors
    assert check.counts["requests"] == 5  # the list, and both chambers' calendars and meetings
    assert bill_urls(http) == []
    assert check.counts["sweep_not_due"] == 1 and "rotated" not in check.counts
    assert raw_rows(conn, check.run_id) == 0  # every list is the one last stored (rule 4)
    assert check.counts["lists_unchanged"] == 5
    assert events_of(conn) == events


def test_an_idle_start_whose_list_moved_fetches_that_bill_only(conn: Any, store: Any) -> None:
    first = swept(conn, store)
    revno = next(r["revno"] for r in rows("legislation.json") if r["number"] == "sb120")
    http = SolarReplay(friday(list_body=listing(revnos={"sb120": revno + 1})))
    moved = run(conn, http, store, first + timedelta(minutes=5))
    assert moved is not None and moved.status == "succeeded", moved.errors
    # The five lists, then S.B. 120 in full (versions, actions, meetings, and its documents page,
    # K-478); no sweep.
    assert moved.counts["requests"] == 9
    # The API's '/legislation/sb120/...' and the site's '/legislation/136/sb120/documents'.
    named = {re.search(r"/legislation/(?:\d+/)?([a-z]+\d+)", u)[1] for u in bill_urls(http)}
    assert named == {"sb120"}
    assert moved.counts["list_changed"] == 1 and "rotated" not in moved.counts
    assert cursor(conn)["revnos"]["sb120"] == revno + 1
    assert raw_rows(conn, moved.run_id) == 1 + 4  # the changed list and the bill's parts


def test_the_next_days_first_idle_start_sweeps(conn: Any, store: Any) -> None:
    first = swept(conn, store)
    run(conn, SolarReplay(friday()), store, first + timedelta(minutes=5))
    http = SolarReplay(friday())
    saturday = run(conn, http, store, first + timedelta(days=1))
    assert saturday is not None and saturday.status == "succeeded", saturday.errors
    # The daily reads (assemblies, legislators), the five lists, and the sweep: every bill but
    # H.R. 1 is due again after a day.
    assert saturday.counts["rotated"] == 9
    assert saturday.counts["requests"] == 2 + 5 + 9
    assert cursor(conn)["swept_on"] == "2026-11-21"
