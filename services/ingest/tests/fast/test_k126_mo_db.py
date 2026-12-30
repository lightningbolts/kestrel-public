"""K-126 Missouri live runner against a scratch database (decision 0149, section 1).

Every payload was recorded once from the real sources (tests/fixtures/mo_legislature). The
Senate and House keep no history of a bill's page, so a bill "as it stood" on a day is the
recorded page with its later actions taken out (`cut`), and the bill lists are the recorded
lists cut to the recorded bills. No test calls a live source (rule 14).

Checked here: a first run is a silent backfill that resumes across starts; a day's Senate list
re-reads exactly the bills it names and writes exactly that day's actions; the same pages twice
write nothing; a calendared House bill is read by the start that reads the calendar; the House
queue carries over between starts; a failed bill is retried, quietly when the backfill failed
it; out of session the runner runs once a day; and a missing session or House list is reported
without writing.
"""

from __future__ import annotations

import gzip
import hashlib
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.mo_legislature import endpoints as ep
from kestrel_ingest.adapters.mo_legislature.live import run_live
from kestrel_ingest.adapters.mo_legislature.parse import (
    BillRef,
    bill_ref,
    parse_daily,
    parse_house_bill,
    parse_senate_bill,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from kestrel_ingest.pipeline.stage import bill_state
from kestrel_ingest.snapshot import BillSnapshot

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "mo_legislature"
MO, SOURCE = ep.MO, ep.SOURCE
MAY13, MAY14 = date(2026, 5, 13), date(2026, 5, 14)
NOON_MAY14 = datetime(2026, 5, 14, 17, 0, tzinfo=UTC)  # noon Central
NOV26 = datetime(2026, 11, 26, 18, 0, tzinfo=UTC)
BIG = 1e9


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def name(ref: BillRef) -> str:
    return f"{ref.bill_type}{ref.number}"


DAY14 = parse_daily(fixture("daily-20260514"))
SENATE = {c.ref: c.senate_id for c in DAY14 if c.ref.senate}  # the 29 Senate bills of May 14
HOUSE = sorted(
    (
        bill_ref(p.name.removeprefix("house-").removesuffix(".gz"))
        for p in FIXTURES.glob("house-HB*.gz")
    ),
    key=lambda r: r.number,
)
CALENDAR = [
    BillRef("HB", n)
    for n in (2002, 2003, 2004, 2005, 2006, 2007, 2008, 2009, 2010, 2011, 2012, 2017)
]


# --- payloads as they stood on a day --------------------------------------------------------------

_ROW = re.compile(
    r"<tr>\s*<td class=\"col--date\"[^>]*>\s*(\d\d)/(\d\d)/(\d{4})\s*</td>.*?</tr>", re.S
)


def cut_senate_actions(body: bytes, until: date) -> bytes:
    def keep(m: re.Match[str]) -> str:
        day = date(int(m[3]), int(m[1]), int(m[2]))
        return m[0] if day <= until else ""

    return _ROW.sub(keep, body.decode()).encode()


def cut_house(body: bytes, until: date) -> bytes:
    root = ET.fromstring(body)
    info = root.find("BillInformation")
    assert info is not None
    for action in info.findall("Action"):
        if date.fromisoformat(action.findtext("PubDate") or "") > until:
            info.remove(action)
    return ET.tostring(root, encoding="utf-8")


_LIST_ITEM = re.compile(
    r'<div class="bill-number">\s*<a href="[^"]*?billid=(\d+)"[^>]*>\s*([A-Z]+ \d+)\s*</a>'
)


def senate_list(wanted: set[BillRef]) -> bytes:
    page = fixture("senate-list").decode()
    keep = [m[0] for m in _LIST_ITEM.finditer(page) if bill_ref(m[2]) in wanted]
    return "\n".join(keep).encode()


def house_list(wanted: set[BillRef]) -> bytes:
    root = ET.fromstring(fixture("house-list"))
    for item in list(root):
        raw = f"{item.findtext('BillType')}{item.findtext('BillNumber')}"
        if raw not in {name(r) for r in wanted}:
            root.remove(item)
    return ET.tostring(root, encoding="utf-8")


def tag(body: bytes) -> str:
    return '"' + hashlib.sha256(body).hexdigest()[:16] + '"'


def routes(until: date, *, house: list[BillRef] = HOUSE) -> dict[str, Recorded]:
    out: dict[str, Recorded] = {}
    for ref, sid in SENATE.items():
        assert sid is not None
        n = name(ref)
        out[ep.senate_bill_url(2026, sid)] = Recorded(fixture(f"senate-{n}-page"), "text/html")
        out[ep.senate_actions_url(2026, sid, ref.bill_type, ref.number)] = Recorded(
            cut_senate_actions(fixture(f"senate-{n}-actions"), until), "text/html"
        )
        out[ep.senate_text_url(2026, sid)] = Recorded(fixture(f"senate-{n}-text"), "text/html")
    for ref in house:
        body = cut_house(fixture(f"house-{name(ref)}"), until)
        out[ep.house_bill_url(2026, ref.bill_type, ref.number)] = Recorded(
            body, "text/xml", tag(body)
        )
    for day in ("20260513", "20260514", "20261125", "20261126"):
        d = date(int(day[:4]), int(day[4:6]), int(day[6:]))
        out[ep.daily_actions_url(d, 2026)] = Recorded(fixture(f"daily-{day}"), "text/html")
    out[ep.senate_list_url(2026)] = Recorded(senate_list(set(SENATE)), "text/html")
    # K-250: next year's lists as they stood on November 29, 2026, before prefiling opened: the
    # Senate's lists no bill and the House's answers its error page.
    out[ep.senate_list_url(2027)] = Recorded(fixture("senate-list-2027"), "text/html")
    out[ep.house_list_url(2027)] = Recorded(fixture("house-error-page"), "text/html")
    for url, body in (
        (ep.house_list_url(2026), house_list(set(house))),
        (ep.house_calendar_url(2026), fixture("house-calendar")),
        (ep.house_hearings_url(2026), fixture("house-hearings")),
    ):
        out[url] = Recorded(body, "text/xml", tag(body))
    return out


# --- database helpers -----------------------------------------------------------------------------


@pytest.fixture
def mo(conn: Any) -> Iterator[Any]:
    ensure_state(conn, "mo")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026', '2026 Regular Session', 'regular', true,"
        " '2026-01-07', '2026-05-15')",
        (MO,),
    )
    conn.commit()
    yield conn


def run(conn: Any, store: LocalRawStore, client: ReplayHttp, now: datetime, **kw: Any) -> RunResult:
    result = run_live(conn, client, store, now=now, **kw)
    assert result is not None
    return result


def backfill(conn: Any, store: LocalRawStore, until: date, now: datetime = NOON_MAY14) -> RunResult:
    result = run(
        conn, store, ReplayHttp(routes(until)), now - timedelta(days=1), backfill_budget=BIG
    )
    assert load_cursor(conn, SOURCE, MO).value["backfill"] is None
    return result


def edit_cursor(conn: Any, **changes: Any) -> None:
    value = dict(load_cursor(conn, SOURCE, MO).value)
    value.update(changes)
    save_cursor(conn, SOURCE, MO, Cursor(value))


def sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def seen_may13() -> dict[str, dict[str, str]]:
    """The cursor's record of May 13's Senate list as read before (its bills were not recorded)."""
    return {"2026-05-13": {"_page": sha(fixture("daily-20260513"))}}


def stored_bills(conn: Any) -> int:
    return count(conn, "select count(*) from core.bills where jurisdiction_id = %s", MO)


def snapshot(ref: BillRef, until: date) -> BillSnapshot:
    """The bill as it stood at the end of `until`, parsed from the cut payloads."""
    if ref.senate:
        n = name(ref)
        return parse_senate_bill(
            2026,
            ref,
            fixture(f"senate-{n}-page"),
            cut_senate_actions(fixture(f"senate-{n}-actions"), until),
            fixture(f"senate-{n}-text"),
        )
    return parse_house_bill(2026, ref, cut_house(fixture(f"house-{name(ref)}"), until))


def new_actions(ref: BillRef, before: date, after: date) -> int:
    return len(snapshot(ref, after).actions) - len(snapshot(ref, before).actions)


def stage_moved(ref: BillRef, before: date, after: date) -> bool:
    return bill_state(snapshot(ref, after)).stage != bill_state(snapshot(ref, before)).stage


# --- the four required checks ---------------------------------------------------------------------


def test_first_run_is_a_silent_backfill(mo: Any, store: LocalRawStore) -> None:
    result = backfill(mo, store, MAY13)
    assert_silent_backfill(mo, result)
    assert stored_bills(mo) == len(SENATE) + len(HOUSE) == 51
    assert result.counts["senate_bills"] == 29 and result.counts["house_bills"] == 22
    assert count(mo, "select count(*) from core.bill_events") == 0
    assert (
        count(
            mo,
            "select count(*) from core.bill_versions v join core.bills b on b.id = v.bill_id"
            " where b.jurisdiction_id = %s",
            MO,
        )
        > 100
    )


def test_a_backfill_resumes_across_starts(mo: Any, store: LocalRawStore) -> None:
    ticks = iter(range(10_000))
    starts = 0
    while True:
        result = run(
            mo,
            store,
            ReplayHttp(routes(MAY13)),
            NOON_MAY14,
            backfill_budget=8,
            clock=lambda: float(next(ticks)),
        )
        starts += 1
        assert result.status == "succeeded" and run_events(mo, result.run_id) == []
        if load_cursor(mo, SOURCE, MO).value["backfill"] is None:
            break
        assert starts < 20
    assert starts > 3  # about 8 bills a start
    assert stored_bills(mo) == 51
    assert count(mo, "select count(*) from core.bill_events") == 0


def test_the_days_list_writes_exactly_that_days_actions(mo: Any, store: LocalRawStore) -> None:
    """Before: every bill as it stood on May 13. After: the May 14 Senate list, read at noon.
    The start re-reads the 39 bills it names (May 13's list was seen before) and records one
    action.added per action of May 14, plus the stage changes those actions caused."""
    backfill(mo, store, MAY13)
    edit_cursor(
        mo,
        days=seen_may13(),
        house_at=NOON_MAY14.isoformat(),  # the House lists are not due
    )
    client = ReplayHttp(routes(MAY14))
    result = run(mo, store, client, NOON_MAY14)
    assert result.status == "succeeded", result.errors
    assert result.counts["senate_bills"] == 29 and result.counts["house_bills"] == 10
    events = run_events(mo, result.run_id)
    added = [b for b, kind in events if kind == "action.added"]
    expected = {c.ref.identifier: new_actions(c.ref, MAY13, MAY14) for c in DAY14}
    assert {b: added.count(b) for b in set(added)} == {b: n for b, n in expected.items() if n}
    assert {kind for _, kind in events} == {"action.added", "stage.changed"}
    moved = {c.ref.identifier for c in DAY14 if stage_moved(c.ref, MAY13, MAY14)}
    assert {b for b, kind in events if kind == "stage.changed"} == moved and moved
    assert expected["HB 1740"] == 13 and expected["SB 835"] == 3
    # The Senate bills came from their own pages in this start: well inside 5 minutes.
    assert sum(u.startswith(ep.SENATE) for u in client.urls) == 2 + 3 * 29
    assert not any("//house.mo.gov" in u for u in client.urls)


def test_the_same_pages_twice_write_nothing(mo: Any, store: LocalRawStore) -> None:
    backfill(mo, store, MAY14)
    edit_cursor(mo, days=seen_may13(), house_at=NOON_MAY14.isoformat())
    client = ReplayHttp(routes(MAY14))
    first = run(mo, store, client, NOON_MAY14)
    assert_idempotent(mo, first)  # the backfill already held every action of the day
    # The same day pages again: nothing changed, so no bill is read at all.
    client.urls.clear()
    again = run(mo, store, client, NOON_MAY14 + timedelta(minutes=2))
    assert_idempotent(mo, again)
    assert again.counts["days_unchanged"] == 2 and len(client.urls) == 2
    # May 14's 39 bills read again from the same payloads: no events, nothing changed.
    edit_cursor(mo, days=seen_may13())
    third = run(mo, store, client, NOON_MAY14 + timedelta(minutes=4))
    assert_idempotent(mo, third)
    # K-290: the 29 Senate bills are committed unchanged; the 10 House bills answer 304 to the
    # validators of their committed read, so they are neither stored nor committed.
    assert third.counts["changed"] == 0 and third.counts["unchanged"] == 29
    assert third.counts["house_unchanged"] == 10 and "house_bills" not in third.counts


# --- the House --------------------------------------------------------------------------------


def test_a_calendared_house_bill_is_read_by_the_start_that_reads_the_calendar(
    mo: Any, store: LocalRawStore
) -> None:
    """The bills on the House calendar (the September 16 veto session) as they stood on June 1;
    the November 26 start reads the calendar and each bill on it, and records their later
    actions (the Governor's vetoes of June 30) in the same start."""
    backfill(mo, store, date(2026, 6, 1), now=NOV26)
    client = ReplayHttp(routes(date(2026, 11, 26)))
    result = run(mo, store, client, NOV26)
    assert result.status == "succeeded", result.errors
    assert result.counts["house_bills"] == 12 and result.counts["house_queue"] == 0
    read = [u for u in client.urls if u.startswith(ep.HOUSE) and "-HB" in u]
    assert read == [ep.house_bill_url(2026, r.bill_type, r.number) for r in CALENDAR]
    events = run_events(mo, result.run_id)
    assert {b for b, _ in events} == {r.identifier for r in CALENDAR}
    for ref in CALENDAR:
        n = new_actions(ref, date(2026, 6, 1), date(2026, 11, 26))
        assert [k for b, k in events if b == ref.identifier].count("action.added") == n


def test_the_house_lists_follow_the_houses_half_hour_rule(mo: Any, store: LocalRawStore) -> None:
    backfill(mo, store, date(2026, 11, 26), now=NOV26)
    client = ReplayHttp(routes(date(2026, 11, 26)))
    run(mo, store, client, NOV26)
    lists = [ep.house_list_url(2026), ep.house_calendar_url(2026), ep.house_hearings_url(2026)]
    assert [u for u in client.urls if u in lists] == lists
    # In session a start every 2 minutes: the lists wait 30 minutes, then answer 304.
    mo.cursor().execute(
        "update core.sessions set end_date = '2026-12-31' where jurisdiction_id = %s", (MO,)
    )
    mo.commit()
    client.urls.clear()
    run(mo, store, client, NOV26 + timedelta(minutes=2))
    assert not any(u in lists for u in client.urls)
    client.urls.clear()
    later = run(mo, store, client, NOV26 + timedelta(minutes=31))
    assert [u for u in client.urls if u in lists] == lists
    assert later.counts["lists_unchanged"] == 3


def test_the_house_queue_carries_over_between_starts(mo: Any, store: LocalRawStore) -> None:
    backfill(mo, store, date(2026, 6, 1), now=NOV26)
    mo.cursor().execute(
        "update core.sessions set end_date = '2026-12-31' where jurisdiction_id = %s", (MO,)
    )
    mo.commit()
    client = ReplayHttp(routes(date(2026, 11, 26)))
    ticks = iter(range(10_000))

    def clock() -> float:
        return 20.0 * next(ticks)  # each look at the clock is one 20 second House read later

    first = run(mo, store, client, NOV26, house_budget=110, clock=clock)
    assert first.counts["house_bills"] == 5 and first.counts["house_queue"] == 7
    second = run(mo, store, client, NOV26 + timedelta(minutes=2), house_budget=110, clock=clock)
    assert second.counts["house_bills"] == 5 and second.counts["house_queue"] == 2
    third = run(mo, store, client, NOV26 + timedelta(minutes=4), house_budget=110, clock=clock)
    assert third.counts["house_bills"] == 2 and third.counts["house_queue"] == 0
    added = {b for r in (first, second, third) for b, _ in run_events(mo, r.run_id)}
    assert added == {r.identifier for r in CALENDAR}


def test_a_new_sessions_missing_house_list_is_not_an_error(mo: Any, store: LocalRawStore) -> None:
    """The House answers a file it has not published with its error page and a 200."""
    backfill(mo, store, date(2026, 11, 26), now=NOV26)
    r = routes(date(2026, 11, 26))
    r[ep.house_list_url(2026)] = Recorded(fixture("house-error-page"), "text/html")
    result = run(mo, store, ReplayHttp(r), NOV26)
    assert result.status == "succeeded" and result.counts["lists_missing"] == 1


# --- failures, retries and scheduling -------------------------------------------------------------


def test_a_failed_bill_is_retried_and_a_backfill_failure_is_written_quietly(
    mo: Any, store: LocalRawStore
) -> None:
    sb835 = BillRef("SB", 835)
    url = ep.senate_actions_url(2026, 417, "SB", 835)
    r = routes(MAY14)
    good = r[url]
    r[url] = Recorded(b"", "text/html", status=500)
    first = run(mo, store, ReplayHttp(r), NOON_MAY14 - timedelta(days=1), backfill_budget=BIG)
    assert first.status == "partial" and first.errors[0]["ref"] == "SB 835"
    assert load_cursor(mo, SOURCE, MO).value["retry"] == {"SB 835": {"attempts": 1, "quiet": True}}
    # The next (live) start reads it again and writes it as the backfill would: no events.
    r[url] = good
    edit_cursor(mo, days=seen_may13(), house_at=NOON_MAY14.isoformat())
    again = run(mo, store, ReplayHttp(r), NOON_MAY14)
    assert again.status == "succeeded", again.errors
    assert load_cursor(mo, SOURCE, MO).value["retry"] == {}
    assert count(mo, "select count(*) from core.bills where identifier = %s", sb835.identifier) == 1
    assert run_events(mo, again.run_id) == []


def test_out_of_session_it_runs_at_its_idle_pace(mo: Any, store: LocalRawStore) -> None:
    backfill(mo, store, date(2026, 11, 26), now=NOV26)
    r = routes(date(2026, 11, 26))
    r[ep.daily_actions_url(date(2026, 11, 27), 2026)] = r[
        ep.daily_actions_url(date(2026, 11, 26), 2026)
    ]
    client = ReplayHttp(r)  # November 27 is another day with no actions
    assert run_live(mo, client, store, now=NOV26) is not None
    assert run_live(mo, client, store, now=NOV26 + timedelta(minutes=2)) is None
    assert run_live(mo, client, store, now=NOV26 + timedelta(hours=24)) is not None


def test_a_missing_session_is_reported_and_nothing_is_written(
    conn: Any, store: LocalRawStore
) -> None:
    ensure_state(conn, "mo")
    conn.commit()
    result = run(conn, store, ReplayHttp(routes(MAY14)), NOON_MAY14)
    assert (
        result.status == "partial"
        and "no core.sessions row for MO 2026" in result.errors[0]["error"]
    )
    assert stored_bills(conn) == 0


# --- K-290: a quiet House costs only conditional GETs (decision 0368) -----------------------------


def stored_objects(conn: Any, run_id: int) -> int:
    return count(conn, "select count(*) from ingest.raw_objects where run_id = %s", run_id)


def test_k290_a_quiet_house_stores_nothing_and_an_old_calendar_is_not_reread(
    mo: Any, store: LocalRawStore
) -> None:
    """In session, the House unchanged since the backfill. Before K-290, every start that read
    the House lists fetched, stored and committed each of the 12 calendared bills again, for as
    long as the calendar stood (the September veto session's, still read in November): 17
    requests and 17 stored objects a half hour. Now an unchanged bill is a 304, and a calendar
    unchanged for a day is an old one whose bills are not read."""
    backfill(mo, store, date(2026, 11, 26), now=NOV26)
    mo.cursor().execute(
        "update core.sessions set end_date = '2026-12-31' where jurisdiction_id = %s", (MO,)
    )
    mo.commit()
    r = routes(date(2026, 11, 26))
    for d in (27, 28):
        r[ep.daily_actions_url(date(2026, 11, d), 2026)] = r[
            ep.daily_actions_url(date(2026, 11, 26), 2026)
        ]
    client = ReplayHttp(r)
    bills = [ep.house_bill_url(2026, c.bill_type, c.number) for c in CALENDAR]

    # The first read of the calendar: its 12 bills are read, each a 304.
    first = run(mo, store, client, NOV26)
    assert first.counts["requests"] == 2 + 3 + 12
    assert [u for u in client.urls if u in bills] == bills
    assert first.counts["house_unchanged"] == 12 and "house_bills" not in first.counts
    assert stored_objects(mo, first.run_id) == 2 + 3  # the two day pages and the three lists
    assert run_events(mo, first.run_id) == []

    # Half an hour on, the calendar is current: its bills again, all 304, nothing stored.
    client.urls.clear()
    later = run(mo, store, client, NOV26 + timedelta(minutes=31))
    assert later.counts["requests"] == 2 + 3 + 12 and later.counts["house_unchanged"] == 12
    assert later.counts["lists_unchanged"] == 3 and stored_objects(mo, later.run_id) == 0

    # Two days on, the calendar has not changed for a day: it is an old one. Only the hearing
    # list is read whole (a new day), and no bill is read.
    client.urls.clear()
    old = run(mo, store, client, NOV26 + timedelta(days=2))
    assert not any(u in bills for u in client.urls)
    assert old.counts["requests"] == 2 + 3 and old.counts["calendar_stale"] == 1
    assert stored_objects(mo, old.run_id) == 2 + 1  # the new day pages and the hearing list


def test_k290_a_changed_house_bill_is_read_whole_and_a_failed_one_again(
    mo: Any, store: LocalRawStore
) -> None:
    """A bill whose file changed answers 200 and is committed. When its commit fails, its old
    validators stay, so the next start reads it whole again instead of taking a 304."""
    backfill(mo, store, date(2026, 6, 1), now=NOV26)
    mo.cursor().execute(
        "update core.sessions set end_date = '2026-12-31' where jurisdiction_id = %s", (MO,)
    )
    mo.commit()
    r = routes(date(2026, 11, 26))
    hb = CALENDAR[0]
    url = ep.house_bill_url(2026, hb.bill_type, hb.number)
    good = r[url]
    r[url] = Recorded(b"<not xml", "text/xml", good.etag)
    first = run(mo, store, ReplayHttp(r), NOV26)
    assert [e["ref"] for e in first.errors] == [hb.identifier]
    r[url] = good
    edit_cursor(mo, house_at=None)
    client = ReplayHttp(r)
    again = run(mo, store, client, NOV26 + timedelta(hours=1))
    assert again.status == "succeeded", again.errors
    assert again.counts["house_bills"] == 1 and again.counts["house_unchanged"] == 11
    assert {b for b, _ in run_events(mo, again.run_id)} == {hb.identifier}
