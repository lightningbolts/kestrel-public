"""K-419: New Mexico between sessions checks its listing and folders at every idle start and
re-reads measure pages once a Mountain day (decision 0477).

The cheap check is the search form, one postback a tracked year and its two folder listings. An
unchanged result table and unchanged listings store nothing. A changed row or file wakes its
measure at once. The 50-page rotation, once sized for one run a day, runs on the day's first
start only. Cron starts the runner every 15 minutes, so that is its idle pace. Recorded pages
(rule 14), served as they stood at the end of a day (`test_k147_nm_nmlegis_db`).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from kestrel_ingest.adapters.nm_nmlegis.listing import NM, SOURCE
from kestrel_ingest.adapters.nm_nmlegis.live import run_live
from kestrel_ingest.adapters.nm_nmlegis.record import BILLS
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from fast.kit import assert_idempotent, count, run_events
from fast.test_k147_nm_nmlegis_db import D1, backfill, fetched, http, late_on

AFTER = date(2026, 3, 12)  # the session ended February 19: out of session
PACE = timedelta(minutes=15)  # the cron's pace (infra/cron/crontab)


def written(conn: Any) -> tuple[int, ...]:
    return (
        count(conn, "select count(*) from ingest.raw_objects"),
        count(conn, "select count(*) from core.bill_events"),
        count(conn, "select count(*) from core.bill_actions"),
        count(conn, "select count(*) from core.bills where changed_at > %s", late_on(AFTER)),
    )


def test_the_idle_pace_is_the_crons() -> None:
    assert idle_every("nm-nmlegis") == PACE


def test_an_unchanged_idle_start_is_the_check_alone(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    first = run_live(conn, http(AFTER), store, now=late_on(AFTER))  # the day's first start
    assert first is not None and first.counts["rotated"] > 0  # the daily rotation
    before = written(conn)
    replay = http(AFTER)
    check = run_live(conn, replay, store, now=late_on(AFTER) + PACE)
    assert_idempotent(conn, check)
    assert check is not None and check.counts["requests"] == 4  # form, list, two folders
    assert check.counts["rotated"] == 0 and fetched(replay) == []
    assert check.counts["list_unchanged"] == 1 and check.counts["folder_unchanged"] == 2
    assert written(conn) == before


def test_an_idle_start_whose_check_changed_reads_only_those(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    # The day's first start out of session still sees the site as of February 11.
    run_live(conn, http(D1), store, now=late_on(AFTER))
    replay = http(AFTER)
    later = run_live(conn, replay, store, now=late_on(AFTER) + PACE)
    assert later is not None and later.status == "succeeded", later and later.errors
    assert later.counts["rotated"] == 0
    assert later.counts["list_changed"] > 0
    assert len(fetched(replay)) < len(BILLS)
    assert ("HB 2", "stage.changed") in run_events(conn, later.run_id)  # signed March 11


def test_the_next_days_first_start_rotates_again(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run_live(conn, http(AFTER), store, now=late_on(AFTER))
    assert load_cursor(conn, SOURCE, NM).value["rotated_on"] == AFTER.isoformat()
    nxt_day = AFTER + timedelta(days=1)
    replay = http(AFTER)
    nxt = run_live(conn, replay, store, now=late_on(nxt_day))
    assert_idempotent(conn, nxt)
    assert nxt is not None and nxt.counts["rotated"] == len(BILLS)
    assert nxt.counts["pages_unchanged"] == len(BILLS)
    assert load_cursor(conn, SOURCE, NM).value["rotated_on"] == nxt_day.isoformat()


def test_in_session_every_start_still_rotates(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    for minutes in (0, 15):
        out = run_live(conn, http(D1), store, now=late_on(D1) + timedelta(minutes=minutes))
        assert out is not None and out.counts["rotated"] > 0  # every start, as before
