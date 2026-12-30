"""K-140 Arkansas bill actions against a scratch database (decision 0258).

Fixtures were recorded once (tests/fixtures/ar_arkleg_bills, rule 14): the Recent Activities
list for 2025-02-12 and for 2026-11-25 (a day with none), and the bill pages of HB 1220, SB 16,
HB 1464, HR 1041 and SJR 24. A page "as of" a day is the recorded page with its later history
lines, amendments and act taken out, so a before-and-after pair comes from one recording. No
test calls the site.

Checked here: a first run is a silent backfill that takes over the Open States copies (same
action rows, same version rows, no events); a live run over the 2025-02-12 list writes exactly
that day's events; the same list or the same pages again write nothing; a bill page that lags
its list line is read again until it shows it.
"""

from __future__ import annotations

import gzip
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.ar_arkleg.bills import (
    AR,
    SOURCE,
    detail_url,
    parse_detail,
    recent_url,
    snapshot,
)
from kestrel_ingest.adapters.ar_arkleg.bills_live import State, run_bills
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import (
    finish_run,
    load_cursor,
    save_cursor,
    start_run,
    store_raw,
)

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ar_arkleg_bills"
CODE = "2025/2025R"
DAY = date(2025, 2, 12)
IN_CORE = ("HB1220", "SB16")  # Open States wrote these before the day
NEW = ("HB1464", "HR1041", "SJR24")  # filed on the day
BILLS = IN_CORE + NEW
MORNING = datetime(2025, 2, 12, 12, 0, tzinfo=UTC)  # 6 AM Central
EVENING = datetime(2025, 2, 13, 3, 0, tzinfo=UTC)  # 9 PM Central, the same day


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


def _rows(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """(start, end) of each table row between two offsets."""
    marks = [m.start() for m in re.finditer(r'<div class="row tableRow', text[start:end])]
    edges = [start + m for m in marks] + [end]
    return list(zip(edges, edges[1:], strict=False))


def _stamp(chunk: str) -> date | None:
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})(?:&nbsp;|\s)+\d{1,2}:\d\d:\d\d [AP]M", chunk)
    return None if m is None else date(int(m[3]), int(m[1]), int(m[2]))


def as_of(name: str, day: date) -> bytes:
    """The recorded bill page as it stood at the end of `day`."""
    text = fixture(f"2025_2025R/{name}.html.gz").decode()
    cut: list[tuple[int, int]] = []
    for heading in ("Bill Status History", "Amendments"):
        start = text.find(f"<h3>{heading}</h3>")
        if start < 0:
            continue
        end = text.find("<h3>", start + 4)
        end = len(text) if end < 0 else end
        for a, b in _rows(text, start, end):
            when = _stamp(text[a:b])
            if when is not None and when > day:
                cut.append((a, b))
    act = re.search(r"Act Date:</div>\s*<div[^>]*>\s*(\d+)/(\d+)/(\d{4})", text)
    if act and date(int(act[3]), int(act[1]), int(act[2])) > day:
        a = text.rfind('<div class="row tableRow', 0, text.find("Act Number:"))
        b = text.find('<div class="row tableRow', text.find("Act Number:"))
        cut.append((a, b))
    for a, b in sorted(cut, reverse=True):
        text = text[:a] + text[b:]
    return text.encode()


def _row_end(text: str, start: int) -> int:
    """The end of the div that opens at `start`, by balancing its div tags."""
    depth = 0
    for m in re.finditer(r"<div\b|</div>", text[start:]):
        depth += 1 if m[0] == "<div" else -1
        if depth == 0:
            return start + m.end()
    raise ValueError("unbalanced row")


def recent(day: date, bills: tuple[str, ...] = BILLS) -> bytes:
    """The recorded list for the day, cut to the fixture bills (the row count follows)."""
    text = fixture(f"recent-{day.isoformat()}.html.gz").decode()
    starts = [m.start() for m in re.finditer(r'<div class="row tableRow', text)]
    rows = [(a, _row_end(text, a)) for a in starts]
    keep = 0
    for a, b in reversed(rows):
        m = re.search(r"Bills/Detail\?id=(\w+)&", text[a:b])
        if m is None:
            continue
        if m[1] in bills:
            keep += 1
        else:
            text = text[:a] + text[b:]
    text = re.sub(
        r'(id="tableDataWrapper" aria-colcount="4" aria-rowcount=")\d+',
        lambda m: f"{m[1]}{keep + 1}",
        text,
    )
    return text.encode()


def site(day: date, bills: tuple[str, ...] = BILLS, **pages: bytes) -> ReplayHttp:
    routes: dict[str, Recorded] = {}
    if (FIXTURES / f"recent-{day.isoformat()}.html.gz").exists():
        routes[recent_url(day)] = Recorded(recent(day, bills), "text/html")
    for name in BILLS:
        body = pages.get(name, as_of(name, day))
        routes[detail_url(name, CODE)] = Recorded(body, "text/html")
    return ReplayHttp(routes)


def seed(conn: Any, store: LocalRawStore) -> None:
    """Arkansas, its 2025 session (in session on the day), and the Open States copies of the
    two bills core held before the day: the same page text, as the Open States scraper reads it,
    under its own source and keys."""
    ensure_state(conn, "ar")
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2025', '2025 Regular Session', 'regular', true,"
        " '2025-01-13', '2025-05-05')",
        (AR,),
    )
    conn.commit()
    run_id = start_run(conn, "openstates", AR, "backfill")
    for name in IN_CORE:
        page = as_of(name, date(2025, 2, 11))
        snap = snapshot(parse_detail(page), CODE)
        part = RawPart("bill", detail_url(name, CODE), MORNING, 200, "text/html", page)
        ids = store_raw(conn, store, run_id, RawObject(RawRef("openstates", name), (part,)))
        os_copy = snap.model_copy(
            update={"source": "openstates", "source_key": f"ocd-bill/{name.lower()}"}
        )
        commit_snapshot(
            conn,
            os_copy,
            run_id=run_id,
            run_kind="backfill",
            raw_object_id=ids["bill"],
            timezone="America/Chicago",
        )
    finish_run(conn, run_id, "succeeded", {}, [])


def backfill(conn: Any, store: LocalRawStore) -> None:
    seed(conn, store)
    result = run_bills(conn, site(date(2025, 2, 11)), store, now=MORNING)
    assert_silent_backfill(conn, result)


def test_the_first_run_is_a_silent_backfill_that_takes_over(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn, store)
    actions = count(conn, "select count(*) from core.bill_actions")
    versions = count(conn, "select count(*) from core.bill_versions")
    http = site(date(2025, 2, 11))
    result = run_bills(conn, http, store, now=MORNING)
    assert_silent_backfill(conn, result)
    assert result is not None and result.counts["changed"] == 2
    assert count(conn, "select count(*) from core.bill_events") == 0  # rule 5
    # The backfill reads the bills core holds, not the list.
    assert sorted(http.urls) == sorted(detail_url(n, CODE) for n in IN_CORE)
    # Every page is stored raw first (rule 3).
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == 2
    # The Open States rows are taken over, not repeated: same number of rows, now this source's.
    assert count(conn, "select count(*) from core.bill_actions") == actions
    assert count(conn, "select count(*) from core.bill_versions") == versions
    assert (
        count(
            conn,
            "select count(*) from core.bill_actions a join ingest.raw_objects r"
            " on r.id = a.raw_object_id where r.source = %s and a.removed_at is null",
            SOURCE,
        )
        == actions
    )
    assert count(conn, "select count(*) from core.bill_versions where removed_at is not null") == 0
    state = State.load(load_cursor(conn, SOURCE, AR).value)
    assert state.sessions == [CODE] and state.backfill is None
    assert state.polled_on == "2025-02-12"


def test_a_live_run_writes_the_days_events(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    http = site(DAY)
    result = run_bills(conn, http, store, now=EVENING)
    assert_changes(
        conn,
        result,
        [
            ("HB 1220", "action.added"),  # concurred in Senate amendment 1
            ("HB 1220", "action.added"),  # to be enrolled
            ("SB 16", "action.added"),  # now Act 27
            ("SB 16", "bill.enacted"),
            ("SB 16", "stage.changed"),
            *[
                (f"{t} {n}", e)
                for t, n in (("HB", 1464), ("HR", 1041), ("SJR", 24))
                for e in (
                    "action.added",
                    "action.added",
                    "bill.introduced",
                    "stage.changed",
                    "version.added",
                )
            ],
            # A new bill's sponsors: the committer's own events (lead and cosponsor).
            ("HB 1464", "sponsor.changed"),
            ("HB 1464", "sponsor.changed"),
            ("HR 1041", "sponsor.changed"),
            ("SJR 24", "sponsor.changed"),
        ],
    )
    assert result is not None
    assert result.counts["lists_read"] == 1 and result.counts["list_changed"] == 5
    assert http.urls[0] == recent_url(DAY)
    assert count(conn, "select count(*) from core.bills where stage = 'enacted'") == 1
    state = State.load(load_cursor(conn, SOURCE, AR).value)
    assert state.queue == [] and state.expect == {}


def test_the_same_list_and_pages_again_write_nothing(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run_bills(conn, site(DAY), store, now=EVENING)
    http = site(DAY)
    again = run_bills(conn, http, store, now=EVENING)
    assert_idempotent(conn, again)
    assert http.urls == [recent_url(DAY)]  # an unchanged list reads no bill page
    # Forgetting the list's digests reads every page again: the same payloads write nothing.
    state = State.load(load_cursor(conn, SOURCE, AR).value)
    state.seen = {}
    save_cursor(conn, SOURCE, AR, Cursor(state.value()))
    reread = run_bills(conn, site(DAY), store, now=EVENING)
    assert_idempotent(conn, reread)
    assert reread is not None and reread.counts["unchanged"] == 5


def test_a_page_behind_its_list_is_read_again(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    stale = as_of("SB16", date(2025, 2, 11))  # the page has not caught up with the list
    first = run_bills(conn, site(DAY, ("SB16",), SB16=stale), store, now=EVENING)
    assert first is not None and first.counts["page_behind"] == 1
    assert run_events(conn, first.run_id) == []
    assert State.load(load_cursor(conn, SOURCE, AR).value).queue == [f"{CODE}/SB16"]
    caught_up = run_bills(conn, site(DAY, ("SB16",)), store, now=EVENING)
    assert_changes(
        conn,
        caught_up,
        [
            ("SB 16", "action.added"),
            ("SB 16", "bill.enacted"),
            ("SB 16", "stage.changed"),
        ],
    )
    assert State.load(load_cursor(conn, SOURCE, AR).value).queue == []


def test_out_of_session_a_quiet_day_reads_only_the_list(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    quiet = date(2026, 11, 25)
    noon = datetime(2026, 11, 25, 18, 0, tzinfo=UTC)
    state = State.load(load_cursor(conn, SOURCE, AR).value)
    state.polled_on = quiet.isoformat()
    save_cursor(conn, SOURCE, AR, Cursor(state.value()))
    http = ReplayHttp({recent_url(quiet): Recorded(fixture("recent-2026-11-25.html.gz"))})
    result = run_bills(conn, http, store, now=noon)
    assert_idempotent(conn, result)
    assert http.urls == [recent_url(quiet)]
    # Out of session it runs once a day.
    assert run_bills(conn, http, store, now=noon) is None


def test_k290_an_unchanged_list_is_not_stored_again(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run_bills(conn, site(DAY), store, now=EVENING)
    stored = f"select count(*) from ingest.raw_objects where source = '{SOURCE}'"

    def measure(http: ReplayHttp, now: datetime) -> tuple[int, int]:
        before = count(conn, stored)
        assert_idempotent(conn, run_bills(conn, http, store, now=now))
        return len(http.urls), count(conn, stored) - before

    # Five minutes later, in session: the day's list again, with a new form token.
    http = site(DAY)
    url = recent_url(DAY)
    token = b'name="__RequestVerificationToken" type="hidden" value="'
    assert token in http.routes[url].body
    http.routes[url] = Recorded(http.routes[url].body.replace(token, token + b"new"), "text/html")
    assert measure(http, EVENING + timedelta(minutes=5)) == (1, 0)
    # A list that changed is stored before it is parsed (rule 3).
    http = site(DAY)
    http.routes[url] = Recorded(http.routes[url].body + b"\n<!-- x -->", "text/html")
    assert measure(http, EVENING + timedelta(minutes=10)) == (1, 1)
