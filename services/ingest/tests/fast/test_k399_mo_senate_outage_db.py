"""K-399 The Missouri live run while the Senate is down (decision 0458).

From 01:00Z on 2026-12-03 the whole Senate BillTracking site answered 503, and every start
failed on yesterday's DailyActions page before it read the House. Now a Senate day page that
fails is logged, its held state stays, and the start goes on to the House half and ends
`partial`. No Senate bill is read while a day page fails, so an outage uses up no bill's
attempts. A Senate page with a changed shape still fails the start. Every payload is a recorded
fixture (rule 14); the 503 answers are made here.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.mo_legislature import endpoints as ep
from kestrel_ingest.adapters.mo_legislature.live import run_live
from kestrel_ingest.adapters.mo_legislature.parse import ShapeChanged
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from fast.kit import Recorded, ReplayHttp, count, run_events
from fast.test_k126_mo_db import (
    CALENDAR,
    DAY14,
    MAY13,
    MAY14,
    MO,
    NOON_MAY14,
    NOV26,
    SOURCE,
    backfill,
    edit_cursor,
    fixture,
    mo,  # noqa: F401  (the fixture)
    routes,
    run,
    seen_may13,
)

NOV25_DAY, NOV26_DAY = date(2026, 11, 25), date(2026, 11, 26)
DAYS = [ep.daily_actions_url(d, 2026) for d in (NOV25_DAY, NOV26_DAY)]
HELD_DAYS = {"2026-11-25": {"_page": "held-25"}, "2026-11-26": {"_page": "held-26"}}
DOWN = Recorded(b"<h2>Service Unavailable</h2>", "text/html", status=503)


def senate_down(r: dict[str, Recorded]) -> dict[str, Recorded]:
    """Every Senate URL answers 503, as the whole BillTracking site did."""
    return {u: (DOWN if u.startswith(ep.SENATE) else v) for u, v in r.items()}


def in_session(conn: Any) -> None:
    conn.cursor().execute(
        "update core.sessions set end_date = '2026-12-31' where jurisdiction_id = %s", (MO,)
    )
    conn.commit()


def test_a_senate_outage_still_reads_the_house(mo: Any, store: LocalRawStore) -> None:  # noqa: F811
    backfill(mo, store, date(2026, 6, 1), now=NOV26)
    in_session(mo)
    queued = "HB 1740"  # a House bill left in the queue by an earlier start
    edit_cursor(
        mo,
        days=HELD_DAYS,
        retry={"SB 835": {"attempts": 2, "quiet": False}},
        house_queue=[queued],
    )
    client = ReplayHttp(senate_down(routes(NOV26_DAY)))
    result = run(mo, store, client, NOV26)

    assert result.status == "partial"
    assert [e["ref"] for e in result.errors] == DAYS
    assert all("HTTP 503" in e["error"] for e in result.errors)
    # Both day pages were asked for once; no Senate bill page was.
    assert [u for u in client.urls if u.startswith(ep.SENATE)] == DAYS
    # The House half ran: its lists, the queued bill and the calendared bills.
    assert ep.house_list_url(2026) in client.urls
    assert ep.house_bill_url(2026, "HB", 1740) in client.urls
    calendared = [ep.house_bill_url(2026, r.bill_type, r.number) for r in CALENDAR]
    assert all(u in client.urls for u in calendared)
    assert result.counts["days_failed"] == 2
    cursor = load_cursor(mo, SOURCE, MO).value
    assert cursor["days"] == HELD_DAYS  # read again next start
    assert cursor["retry"] == {"SB 835": {"attempts": 2, "quiet": False}}  # no attempt used
    assert cursor["house_queue"] == []
    # The queued bill's later actions (after June 1) and the vetoes were written.
    events = {b for b, _ in run_events(mo, result.run_id)}
    assert events == {queued} | {r.identifier for r in CALENDAR}


def test_with_the_senate_back_the_day_pages_and_held_bills_are_read(
    mo: Any,  # noqa: F811
    store: LocalRawStore,
) -> None:
    backfill(mo, store, date(2026, 6, 1), now=NOV26)
    in_session(mo)
    edit_cursor(mo, days=HELD_DAYS, retry={"SB 835": {"attempts": 2, "quiet": False}})
    client = ReplayHttp(routes(NOV26_DAY))
    result = run(mo, store, client, NOV26)
    assert result.status == "succeeded", result.errors
    assert result.counts["days_changed"] == 2 and "days_failed" not in result.counts
    assert client.urls[:2] == DAYS
    assert ep.senate_bill_url(2026, 417) in client.urls and result.counts["senate_bills"] == 1
    cursor = load_cursor(mo, SOURCE, MO).value
    assert cursor["retry"] == {}
    assert all(cursor["days"][d] != HELD_DAYS[d] for d in HELD_DAYS)


def test_a_changed_senate_bill_waits_while_one_day_page_fails(
    mo: Any,  # noqa: F811
    store: LocalRawStore,
) -> None:
    """May 13's page answers 503; May 14's names 29 changed Senate bills and 10 House bills. The
    House bills are read now; the Senate bills are held, with no attempt used, and the start
    with the Senate back reads them and records their actions."""
    backfill(mo, store, MAY13)
    edit_cursor(mo, days=seen_may13(), house_at=NOON_MAY14.isoformat())
    r = routes(MAY14)
    may13 = ep.daily_actions_url(MAY13, 2026)
    good = r[may13]
    r[may13] = DOWN
    first = run(mo, store, ReplayHttp(r), NOON_MAY14)
    senate = {c.ref.identifier for c in DAY14 if c.ref.senate}
    assert first.status == "partial" and [e["ref"] for e in first.errors] == [may13]
    assert first.counts["senate_deferred"] == 29 and "senate_bills" not in first.counts
    assert first.counts["house_bills"] == 10
    cursor = load_cursor(mo, SOURCE, MO).value
    assert cursor["days"]["2026-05-13"] == seen_may13()["2026-05-13"]
    assert cursor["retry"] == {b: {"attempts": 0, "quiet": False} for b in senate}
    assert not {b for b, _ in run_events(mo, first.run_id)} & senate

    r[may13] = good
    again = run(mo, store, ReplayHttp(r), NOON_MAY14 + timedelta(minutes=2))
    assert again.status == "succeeded", again.errors
    assert again.counts["senate_bills"] == 29
    assert load_cursor(mo, SOURCE, MO).value["retry"] == {}
    assert {b for b, _ in run_events(mo, again.run_id)} >= {"SB 835"}


def test_a_changed_senate_page_still_fails_the_start(mo: Any, store: LocalRawStore) -> None:  # noqa: F811
    backfill(mo, store, date(2026, 6, 1), now=NOV26)
    r = routes(NOV26_DAY)
    r[DAYS[0]] = Recorded(
        fixture("daily-20261125").replace(b"Senate Action - 2026", b"Senate Activity"),
        "text/html",
    )
    with pytest.raises(ShapeChanged, match="heading"):
        run_live(mo, ReplayHttp(r), store, now=NOV26)
    failed = count(
        mo, "select count(*) from ingest.runs where adapter = %s and status = 'failed'", SOURCE
    )
    assert failed == 1
