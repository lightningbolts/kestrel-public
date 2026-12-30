"""K-128 Florida fast adapter against a scratch database (decision 0168).

Fixtures were recorded once from flhouse.gov and Online Sunshine (tests/fixtures/fl_flhouse). The
House pages keep no history, so the earlier states a test needs are made from the recorded pages
inside the test: `as_of` takes out the history rows and floor votes after a time. No test calls
a live source (rule 14).

Checked here: a first run is a silent backfill; the same pages again write nothing; a bill on the
day's calendar is read at every run and its new history alerts; a changed citator block brings
its bill in, and a bill neither cited nor calendared is not read; out of session the adapter
runs once a day.
"""

from __future__ import annotations

import gzip
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.fl_flhouse.live import State, run_live
from kestrel_ingest.adapters.fl_flhouse.parse import (
    FL,
    SOURCE,
    _at,
    _cells,
    _section,
    _text,
    bill_url,
)
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "fl_flhouse"
MANIFEST: dict[str, dict[str, str | None]] = json.loads((FIXTURES / "manifest.json").read_text())
SPECIAL_D = range(84422, 84428)  # 2026D: SB 2D, SB 4D, SB 6D, HJR 23D, SB 8D, HB 1D
SITE_MAP = "bill-84475.html"  # what the site answers for an id that names no bill


def body(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def recorded(name: str, raw: bytes | None = None) -> Recorded:
    m = MANIFEST[name]
    return Recorded(
        body(name) if raw is None else raw,
        m["media_type"] or "text/html",
        etag=m["etag"],
        last_modified=m["last_modified"],
    )


def as_of(raw: bytes, until: datetime) -> bytes:
    """A recorded bill page as it stood at `until`: its history rows and floor votes after that
    time taken out. Made from the recorded page; the site keeps no history."""
    page = raw.decode("utf-8")
    for table in ('id="dgBillHistory"', 'id="dgHistory"'):
        section = _section(page, table)
        kept = section
        for row in re.finditer(r"<tr[^>]*>(.*?)</tr>", section, re.S):
            cells = _cells(row[1])
            if len(cells) > 1 and _at(_text(cells[1])) > until:
                kept = kept.replace(row[0], "", 1)
        page = page.replace(section, kept, 1)
    return page.encode()


def routes(
    ids: range,
    *,
    until: datetime | None = None,
    later: dict[int, datetime | None] | None = None,
    sessions: tuple[str, ...] = (),
) -> dict[str, Recorded]:
    """Bill pages for `ids` cut at `until` (those in `later` cut at their own time, or whole for
    None), their floor votes, six ids past the last answered as the site map (not yet filed on
    that day), and the sessions' citators. Committee vote pages are served too (K-357)."""
    out: dict[str, Recorded] = {}
    later = later or {}
    for bill_id in ids:
        name = f"bill-{bill_id}.html"
        raw = body(name)
        cut = later[bill_id] if bill_id in later else until
        if cut is not None:
            raw = as_of(raw, cut)
        out[bill_url(bill_id)] = recorded(name, raw)
    for bill_id in range(ids.stop, ids.stop + 6):
        out[bill_url(bill_id)] = recorded(SITE_MAP)
    for name, m in MANIFEST.items():
        if name.startswith(("vote-", "committee-vote-")):  # committee votes: K-357
            out[str(m["url"])] = recorded(name)
        if name.endswith("hist.pdf") and name.split("-")[0] in sessions:
            out[str(m["url"])] = recorded(name)
    return out


def bill_urls(http: ReplayHttp) -> set[str]:
    return {u for u in http.urls if "billsdetail" in u}


# --- the 2027 session: the backfill the first production run makes ------------------------------

NOV27 = datetime(2026, 11, 27, 13, 0, tzinfo=UTC)


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    http = ReplayHttp(routes(range(84455, 84475), sessions=("2027",)))
    result = run_live(conn, http, store, now=NOV27, start_id=84455)
    assert_silent_backfill(conn, result)
    assert result is not None
    assert result.counts["bills_found"] == 17  # SB 12 to SB 44
    assert result.counts["organization_skipped"] == 3
    assert (
        count(
            conn,
            "select count(*) from core.bills b join core.sessions s on s.id = b.session_id"
            " where s.jurisdiction_id = %s and s.identifier = '2027'",
            FL,
        )
        == 17
    )
    # Raw first (rule 3): every page read has its raw object.
    assert count(conn, "select count(*) from ingest.raw_objects") >= len(bill_urls(http))
    state = State.load(load_cursor(conn, SOURCE, FL).value)
    assert state.frontier == 84475 and state.backfill is None
    assert set(state.cited) == set(state.ids) and len(state.ids) == 17  # both citators read
    # No organization session is made.
    assert count(conn, "select count(*) from core.sessions where identifier like '%%O'") == 0

    # Out of session (2027 convenes March 2): no second run within its idle pace.
    assert run_live(conn, http, store, now=NOV27.replace(minute=2), start_id=84455) is None

    # The next day: the same pages and citators write nothing; the citators answer 304 and
    # no known bill is read again.
    http.urls.clear()
    again = run_live(conn, http, store, now=NOV27.replace(day=28), start_id=84455)
    assert_idempotent(conn, again)
    assert again is not None and again.counts["citators_unchanged"] == 2
    assert bill_urls(http) == {bill_url(i) for i in range(84475, 84480)}  # only the walk


# --- the 2026D special session: calendars, citators, and change detection -----------------------

APR28 = datetime(2026, 4, 29, 3, 0, tzinfo=UTC)  # 11 PM Eastern, April 28
APR29 = datetime(2026, 4, 30, 3, 0, tzinfo=UTC)  # 11 PM Eastern, April 29
APR30 = datetime(2026, 5, 1, 3, 0, tzinfo=UTC)

# HB 1D on April 29, 2026 (recorded page): 16 new history lines from 2nd reading in the House
# through 'Ordered enrolled'; passed the House, reached the Senate, passed the Senate; and the
# two floor roll calls, 83-28 and 21-17.
EXPECTED_HB1 = (
    [("HB 1", "action.added")] * 16
    + [("HB 1", "stage.changed")] * 3
    + [("HB 1", "vote.recorded")] * 2
)


def backfill_apr28(conn: Any, store: LocalRawStore) -> None:
    http = ReplayHttp(routes(SPECIAL_D, until=APR28, sessions=("2026D",)))
    assert_silent_backfill(conn, run_live(conn, http, store, now=APR28, start_id=84422))


def test_a_calendared_bill_is_read_and_alerts(conn: Any, store: LocalRawStore) -> None:
    backfill_apr28(conn, store)
    state = State.load(load_cursor(conn, SOURCE, FL).value)
    assert "2026D/HB 1" in state.watch  # 'Bill added to Special Order Calendar (4/29/2026)'

    # April 29: HB 1D passes both chambers. The citators are unchanged (304), so HB 1D is read
    # only because it is on the day's calendar; the other bills' pages are as on April 28.
    http = ReplayHttp(routes(SPECIAL_D, until=APR28, later={84427: APR29}, sessions=("2026D",)))
    result = run_live(conn, http, store, now=APR29, start_id=84422)
    assert result is not None and result.counts["citators_unchanged"] == 2
    assert bill_url(84427) in bill_urls(http)
    events = run_events(conn, result.run_id)
    assert_changes(conn, result, EXPECTED_HB1)
    assert all(bill == "HB 1" for bill, _ in events)

    # The same pages again: nothing new.
    again = run_live(conn, http, store, now=APR30, start_id=84422)
    assert_idempotent(conn, again)


def test_a_changed_citator_block_brings_its_bill_in(conn: Any, store: LocalRawStore) -> None:
    backfill_apr28(conn, store)
    # The citator rebuilt with SB 2D's block changed: as if the last read held another digest
    # and validators.
    state = State.load(load_cursor(conn, SOURCE, FL).value)
    state.cited["2026D/SB 2"] = "stale"
    state.validators.clear()
    save_cursor(conn, SOURCE, FL, state.cursor())

    http = ReplayHttp(routes(SPECIAL_D, until=APR28, later={84422: None}, sessions=("2026D",)))
    result = run_live(conn, http, store, now=APR29, start_id=84422)
    assert result is not None and result.counts["bills_cited"] == 1
    read = bill_urls(http)
    assert bill_url(84422) in read
    assert bill_url(84425) not in read  # HJR 23D: neither cited nor on a calendar
    events = run_events(conn, result.run_id)
    assert events == [("SB 2", "action.added"), ("SB 2", "stage.changed")]


# --- K-290: stored pages are not stored again; floor votes are read back (decision 0368) -------


def stored_objects(conn: Any, run_id: int) -> int:
    return count(conn, "select count(*) from ingest.raw_objects where run_id = %s", run_id)


def test_k290_a_quiet_run_stores_nothing_and_floor_votes_are_read_back(
    conn: Any, store: LocalRawStore
) -> None:
    """April 29 and 30 of the 2026D session. Before K-290 each run stored again every page it
    read: the walk's five misses past the frontier, and HB 1D, on the day's calendar, read every
    run. A changed page also fetched and stored its floor votes again. Now a page whose bytes
    were stored before is not stored again, and a stored floor vote is read back."""
    backfill_apr28(conn, store)
    http = ReplayHttp(routes(SPECIAL_D, until=APR28, later={84427: APR29}, sessions=("2026D",)))
    first = run_live(conn, http, store, now=APR29, start_id=84422)
    assert first is not None
    assert (first.counts["requests"], stored_objects(conn, first.run_id)) == (
        14,
        3,
    )  # (14, 12) before K-290

    # The same pages again: HB 1D is read (calendared) and the walk probes, nothing is stored.
    again = run_live(conn, http, store, now=APR30, start_id=84422)
    assert again is not None
    assert_idempotent(conn, again)
    assert (again.counts["requests"], stored_objects(conn, again.run_id)) == (9, 0)  # (9, 7) before

    # HB 1D is retried (as after a failed commit): it is committed again, and its two floor
    # roll calls come from the raw store.
    state = State.load(load_cursor(conn, SOURCE, FL).value)
    state.retry["2026D/HB 1"] = 1
    save_cursor(conn, SOURCE, FL, state.cursor())
    http.urls.clear()
    third = run_live(conn, http, store, now=APR30 + timedelta(days=1), start_id=84422)
    assert third is not None
    assert_idempotent(conn, third)
    assert (third.counts["requests"], stored_objects(conn, third.run_id)) == (
        9,
        1,
    )  # (11, 9) before: the page, for the commit
    # Its two floor roll calls and its committee vote (K-357) come from the raw store.
    assert third.counts["votes_reused"] == 3
