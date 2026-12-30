"""K-420: between sessions Nebraska checks its 4 day lists at every idle start and sweeps every
known bill once a Central day (decision 0478).

The fixtures and the replay are K-148's (`test_k148_ne_db`, rule 14): a scan day or list day with
no recording answers with the header-only lists of November 27, 2026, a day off. The session
ends April 17, so November 27 and 28 are between sessions. No test calls the live site.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from kestrel_ingest.adapters.ne_legislature.parse import (
    NE,
    SOURCE,
    agenda_url,
    introduced_url,
    summary_url,
)
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from fast.kit import Recorded, assert_changes, count, run_events
from fast.test_k148_ne_db import APR8, APR9, LR508_INTRODUCED, NOV27, at, run, site, trim_list
from fast.test_k148_ne_parse import recorded
from fast.test_k281_ne_legislature_incremental import pages_read, raw_rows

NOV26, NOV28 = date(2026, 11, 26), date(2026, 11, 28)
KNOWN = ["LB737", "LB878", "LB1050", "LB1237A", "LR5CA"]  # by April 8, in document order


def lists(day: date, before: date) -> list[str]:
    return [agenda_url(day), introduced_url(day), summary_url(day), summary_url(before)]


def bills(conn: Any) -> int:
    return count(conn, "select count(*) from core.bills where jurisdiction_id = %s", NE)


def between_sessions(conn: Any, store: LocalRawStore) -> None:
    """The April 8 backfill, then the session ends April 17."""
    run(conn, store, site(APR8), at(APR8, 18))
    cur = conn.cursor()
    cur.execute(
        "update core.sessions set end_date = '2026-04-17' where jurisdiction_id = %s", (NE,)
    )
    conn.commit()


def test_the_idle_pace_is_five_minutes() -> None:
    assert idle_every("ne-legislature") == fast.IDLE


def test_an_idle_start_with_no_change_reads_the_four_lists_only(
    conn: Any, store: LocalRawStore
) -> None:
    between_sessions(conn, store)
    client = site(APR8)
    first = run(conn, store, client, at(NOV27, 9))  # the day's sweep
    assert first.counts["swept"] == 1 and pages_read(client) == KNOWN
    held, known = raw_rows(conn), bills(conn)
    client = site(APR8)
    check = run(conn, store, client, at(NOV27, 9, 5))
    assert check.counts["requests"] == 4
    assert client.urls == lists(NOV27, NOV26)
    assert check.counts["sweep_not_due"] == 1 and check.counts["lists_unchanged"] == 1
    assert check.counts["retried"] == 0 and check.counts["sweep_bills"] == 0
    # Rule 4: nothing stored and nothing written but the run log.
    assert raw_rows(conn) == held and bills(conn) == known
    assert run_events(conn, check.run_id) == []


def test_an_idle_start_whose_lists_changed_reads_those_bills_only(
    conn: Any, store: LocalRawStore
) -> None:
    between_sessions(conn, store)
    run(conn, store, site(APR8), at(NOV27, 9))
    # LR 508 shows on today's introduced list. LB 737's page changed too, but no list names it:
    # it waits for tomorrow's sweep.
    client = site(APR9)
    client.routes[introduced_url(NOV27)] = Recorded(
        trim_list(recorded(introduced_url(APR9))), "text/csv"
    )
    changed = run(conn, store, client, at(NOV27, 9, 5))
    assert changed.counts["requests"] == 4 + 1
    assert client.urls == [*lists(NOV27, NOV26), client.urls[-1]]
    assert pages_read(client) == ["LR508"]
    assert changed.counts["new_bills"] == 1 and changed.counts["sweep_not_due"] == 1
    assert_changes(conn, changed, LR508_INTRODUCED)


def test_the_next_days_first_idle_start_sweeps(conn: Any, store: LocalRawStore) -> None:
    between_sessions(conn, store)
    run(conn, store, site(APR8), at(NOV27, 9))
    run(conn, store, site(APR8), at(NOV27, 9, 5))
    client = site(APR8)
    next_day = run(conn, store, client, at(NOV28, 9))
    # The day's 4 lists (new URLs, so stored once) and every known bill.
    assert next_day.counts["requests"] == 4 + len(KNOWN)
    assert next_day.counts["swept"] == 1 and next_day.counts["sweep_bills"] == len(KNOWN)
    assert pages_read(client) == KNOWN
    assert load_cursor(conn, SOURCE, NE).value["swept_on"] == "2026-11-28"
    assert run_events(conn, next_day.run_id) == []
