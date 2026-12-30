"""K-420: Massachusetts bills between sessions check the calendars and hearings at every idle
start and sweep once an Eastern day (decision 0478).

The cheap check is the two floor calendars and the hearings list: three requests, nothing stored
when their bytes have the SHA-256 kept in the cursor. A hearing first seen reads its agenda and
makes its bills hot. The warm, active and backstop rotations, the retries and the daily
Documents list run on the day's first start only. Recorded fixtures through `ReplayHttp`
(rule 14); no test calls the live source.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.ma_malegislature.bills import (
    CALENDAR_URL,
    HEARINGS_URL,
    MA,
    SOURCE,
    document_url,
    documents_url,
    hearing_url,
    history_url,
)
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from fast import kit
from fast.kit import Recorded, ReplayHttp
from fast.test_k121_ma_bills_db import (
    NOW,
    backfill,
    before,
    fixture,
    put_state,
    routes,
    run,
    seed,
    state,
)

CHECK = [*CALENDAR_URL.values(), HEARINGS_URL]
LATER = NOW + timedelta(minutes=6)  # the next idle start on a 2-minute cron


@pytest.fixture
def idle(conn: Any) -> Any:
    """The seed's 194th General Court, ended on July 31, 2026: December 7 is out of session."""
    seed(conn)
    conn.cursor().execute(
        "update core.sessions set end_date = '2026-07-31' where jurisdiction_id = %s", (MA,)
    )
    conn.commit()
    return conn


def written(conn: Any) -> tuple[int, ...]:
    """What a start could write besides its run log: raw objects, events, actions, bills."""
    return (
        kit.count(conn, "select count(*) from ingest.raw_objects"),
        kit.count(conn, "select count(*) from core.bill_events"),
        kit.count(conn, "select count(*) from core.bill_actions"),
        kit.count(conn, "select count(*) from core.bills where changed_at > %s", NOW),
    )


def raw_urls(conn: Any, run_id: int) -> list[str]:
    cur = conn.cursor()
    cur.execute("select url from ingest.raw_objects where run_id = %s order by url", (run_id,))
    urls = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return urls


def with_hearings(ids: list[int], histories: dict[str, bytes] | None = None) -> dict[str, Recorded]:
    """The recorded routes, with the hearings list cut to `ids`."""
    out = routes(histories)
    listed = [h for h in json.loads(fixture("hearings.json.gz")) if h["EventId"] in ids]
    out[HEARINGS_URL] = Recorded(json.dumps(listed).encode())
    return out


def test_the_idle_pace_is_five_minutes() -> None:
    assert idle_every("ma-malegislature-bills") == fast.IDLE


def test_an_unchanged_idle_start_is_three_requests_and_writes_nothing(
    idle: Any, store: LocalRawStore
) -> None:
    backfill(idle, store)
    swept = run(idle, store, ReplayHttp(routes()))  # the day's first start sweeps
    assert swept.counts["swept"] == 1 and swept.counts["read_backstop"] > 0
    assert state(idle).swept_on == "2026-12-07"
    before_ = written(idle)
    http = ReplayHttp(routes())
    check = run(idle, store, http, LATER)
    kit.assert_idempotent(idle, check)
    assert http.urls == CHECK and check.counts["requests"] == 3
    assert check.counts["lists_unchanged"] == 3
    assert "swept" not in check.counts and "read_backstop" not in check.counts
    assert raw_urls(idle, check.run_id) == []
    assert written(idle) == before_
    # Six minutes on, the same three requests: no second sweep that day.
    again = ReplayHttp(routes())
    run(idle, store, again, LATER + timedelta(minutes=6))
    assert again.urls == CHECK
    assert written(idle) == before_


def test_a_new_hearing_reads_its_agenda_and_its_bills(idle: Any, store: LocalRawStore) -> None:
    old = {"H5296": before("H5296", 1)}
    backfill(idle, store, old)
    s = state(idle)
    s.hearing_max = 5818  # as if 5820 and 5825 were not posted yet
    put_state(idle, s)
    run(idle, store, ReplayHttp(with_hearings([5793, 5818], old)))  # the day's sweep
    assert state(idle).hearing_max == 5818
    # Hearings 5820 (H5296 on its agenda) and 5825 are posted, and H5296 gained a line.
    http = ReplayHttp(routes())
    check = run(idle, store, http, LATER)
    assert http.urls == [
        *CALENDAR_URL.values(),
        HEARINGS_URL,
        hearing_url(5820),
        hearing_url(5825),
        history_url(194, "H5296"),
        document_url(194, "H5296"),
    ]
    assert check.counts["hot_agenda"] == 1 and "swept" not in check.counts
    assert check.counts["lists_unchanged"] == 2  # the calendars
    # Since K-545 the hearing itself is stored, so H5296 is also told of it once (decision 0595).
    kit.assert_changes(idle, check, [("H 5296", "action.added"), ("H 5296", "hearing.scheduled")])
    assert HEARINGS_URL in raw_urls(idle, check.run_id)  # a changed list is stored (rule 3)
    assert state(idle).hearing_max == 5825


def test_retries_wait_for_the_days_sweep(idle: Any, store: LocalRawStore) -> None:
    backfill(idle, store)
    run(idle, store, ReplayHttp(routes()))
    s = state(idle)
    s.queue, s.retry = ["H2465"], {"H2465": 1}
    put_state(idle, s)
    http = ReplayHttp(routes())
    check = run(idle, store, http, LATER)
    assert http.urls == CHECK and check.counts["retries_waiting"] == 1
    assert state(idle).retry == {"H2465": 1}
    http = ReplayHttp(routes())
    run(idle, store, http, NOW + timedelta(days=1))
    assert history_url(194, "H2465") in http.urls
    assert state(idle).queue == [] and state(idle).retry == {}


def test_the_next_days_first_start_sweeps_again(idle: Any, store: LocalRawStore) -> None:
    backfill(idle, store)
    run(idle, store, ReplayHttp(routes()))
    run(idle, store, ReplayHttp(routes()), LATER)
    http = ReplayHttp(routes())
    nxt = run(idle, store, http, NOW + timedelta(days=1))
    kit.assert_idempotent(idle, nxt)
    assert nxt.counts["swept"] == 1 and nxt.counts["read_backstop"] > 0
    assert documents_url(194) in http.urls  # the daily list, with the sweep
    assert load_cursor(idle, SOURCE, MA).value["swept_on"] == "2026-12-08"
