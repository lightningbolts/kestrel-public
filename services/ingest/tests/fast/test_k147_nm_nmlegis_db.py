"""K-147 New Mexico fast adapter against a scratch database (decision 0382, section 1).

Every payload was recorded once from the real site after the 2026 session
(tests/fixtures/nm_nmlegis/README.md). The tests replay the session's last days at the runner's
own URLs, each served as it stood at the end of a day:

* February 10: the first run, a silent backfill of the twelve fixture measures.
* February 11: a live run. HB 103 passed the House; SB 18 failed in the Senate; SB 96 was amended
  and passed the Senate, its roll call filed by number (010.084.PDF); HB 96 and HM 1 cleared
  committee, and HM 1 was postponed.

A measure page as it stood on a day is the recorded page with every action, text and message
dated later taken out; a folder listing keeps the files modified by then; the listing keeps the
fixture measures, each row's action string marked with how many actions its page shows. A fetch
of any other URL is unrecorded and fails the test. No test calls the site (rule 14).
"""

from __future__ import annotations

import gzip
import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo

import pytest
from kestrel_ingest.adapters.nm_nmlegis import endpoints
from kestrel_ingest.adapters.nm_nmlegis.listing import NM, SOURCE, TZ, ShapeChanged, parse_folder
from kestrel_ingest.adapters.nm_nmlegis.live import State, run_live
from kestrel_ingest.adapters.nm_nmlegis.parse import action_days, us_date
from kestrel_ingest.adapters.nm_nmlegis.record import BILLS
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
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

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "nm_nmlegis"
MOUNTAIN = ZoneInfo(TZ)
YEAR = 2026
D0 = date(2026, 2, 10)
D1 = date(2026, 2, 11)
HTML = "text/html; charset=utf-8"


def raw(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def late_on(day: date) -> datetime:
    """A run late on `day` (23:30 Mountain), when the day's pages are as `*_on(day)` serves them."""
    return datetime(day.year, day.month, day.day, 23, 30, tzinfo=MOUNTAIN).astimezone(UTC)


# --- the site as it stood at the end of a day ---------------------------------------------------


def page_on(bill_type: str, number: int, day: date) -> bytes:
    """The measure page with every action, text, and message dated after `day` taken out."""
    body = raw(f"bill-{bill_type}{number}.html").decode()
    actions, days = action_days(body, YEAR)
    spans = list(re.finditer(r'<span id="[^"]*_lblAction_\d+"[^>]*>.*?</span>', body, re.S))
    assert len(spans) == len(actions)
    for span, when in reversed(list(zip(spans, days, strict=True))):
        if when is not None and when > day:
            body = body[: span.start()] + body[span.end() :]

    def link(m: re.Match[str]) -> str:
        badge = re.search(r'class="badge"[^>]*>(?:<font[^>]*>)?([\d/]+)', m[0])
        return "" if badge and us_date(badge[1]) > day else m[0]

    body = re.sub(r"<a [^>]*href=\"/Sessions/[^\"]*\"[^>]*>.*?</a>", link, body, flags=re.S)
    return body.encode()


def actions_on(bill_type: str, number: int, day: date) -> int:
    return len(action_days(page_on(bill_type, number, day).decode(), YEAR)[0])


def list_on(day: date) -> bytes:
    """The listing cut to the fixture measures, each action string marked by its page's count."""
    body = raw("list-2026.html").decode()
    start = body.index('id="MainContent_gridViewLegislation"')
    head_end = body.index("</tr>", start) + len("</tr>")
    end = body.index("</table>", start)
    rows = re.split(r"(?=<tr)", body[head_end:end])
    kept = []
    wanted = {f"{t} {n}": (t, n) for t, n in BILLS}
    for row in rows:
        m = re.search(r'linkBillID_\d+"[^>]*>\*?([A-Z]+)\s*(\d+)</a>', row)
        if not m:
            continue
        key = f"{m[1]} {int(m[2])}"
        if key not in wanted:
            continue
        n = actions_on(*wanted[key], day)
        if n == 0:
            continue
        kept.append(re.sub(r'(lblActions_\d+">)', rf"\g<1>[{n} on the page] ", row, count=1))
    return (body[:head_end] + "".join(kept) + body[end:]).encode()


def folder_on(folder: str, day: date) -> bytes:
    """The folder listing with only the files modified by the end of `day`."""
    body = raw(f"folder-{folder.replace('/', '-')}.html").decode()
    late = {e.name for e in parse_folder(body.encode()) if e.modified.date() > day}

    def line(m: re.Match[str]) -> str:
        return "" if m["name"] in late else m[0]

    body = re.sub(
        r"\s*\d{1,2}/\d{1,2}/\d{4}\s+\d{1,2}:\d{2}\s+[AP]M\s+\d+\s+"
        r"<A HREF=\"[^\"]*\">(?P<name>[^<]+)</A><br>",
        line,
        body,
    )
    return body.encode()


class NmHttp(ReplayHttp):
    """ReplayHttp with the listing's postback and the cookie it needs."""

    listing: bytes = b""
    posts: int = 0

    def get(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        if url == endpoints.LIST:
            assert headers and headers["Cookie"].startswith("__AntiXsrfToken=")
        return super().get(url, etag=etag, last_modified=last_modified)

    def post(
        self, url: str, body: bytes, content_type: str, *, headers: dict[str, str] | None = None
    ) -> Response:
        self.urls.append(f"POST {url}")
        assert url == endpoints.LIST and content_type == endpoints.FORM_TYPE
        assert headers and headers["Cookie"].startswith("__AntiXsrfToken=")
        form = parse_qs(body.decode())
        assert form["ctl00$MainContent$ddlSessionStart"] == ["72"]
        assert form["ctl00$MainContent$ddlResultsPerPage"] == ["2000"]
        assert "__VIEWSTATE" in form
        self.posts += 1
        return Response(url, 200, HTML, self.listing, None, None)


def http(day: date) -> NmHttp:
    routes = {endpoints.LIST: Recorded(raw("form.html"), HTML)}
    for folder in endpoints.FOLDERS:
        routes[endpoints.folder(YEAR, folder)] = Recorded(folder_on(folder, day), HTML)
    for t, n in BILLS:
        routes[endpoints.bill(YEAR, t, n)] = Recorded(page_on(t, n, day), HTML)
    for p in FIXTURES.glob("vote-*.gz"):
        name = p.name[5:-3]
        routes[endpoints.vote(YEAR, name)] = Recorded(raw(f"vote-{name}"), "application/pdf")
    replay = NmHttp(routes)
    replay.listing = list_on(day)
    return replay


def fetched(replay: ReplayHttp) -> list[str]:
    """The measures a run read."""
    out = []
    for u in replay.urls:
        m = re.search(r"chamber=(\w)&legType=(\w+)&legNo=(\d+)", u)
        if m:
            out.append(f"{m[1]}{m[2]} {m[3]}")
    return sorted(out)


def seed(conn: Any) -> None:
    """New Mexico and its 2026 session, as the Open States backstop stores them."""
    ensure_state(conn, "nm")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026', '2026 Regular', 'regular', true,"
        " '2026-01-20', '2026-02-19')",
        (NM,),
    )
    conn.commit()


def backfill(conn: Any, store: LocalRawStore) -> Any:
    seed(conn)
    result = run_live(conn, http(D0), store, now=late_on(D0))
    assert_silent_backfill(conn, result)
    return result


def stages(conn: Any) -> dict[str, str]:
    cur = conn.cursor()
    cur.execute("select identifier, stage from core.bills where jurisdiction_id = %s", (NM,))
    out = {str(r[0]): str(r[1]) for r in cur.fetchall()}
    conn.commit()
    return out


def due_again(conn: Any) -> None:
    value = load_cursor(conn, SOURCE, NM).value
    value["checked_at"] = None
    save_cursor(conn, SOURCE, NM, State.load(value).cursor())


# --- the four required tests -------------------------------------------------------------------


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    result = backfill(conn, store)
    assert result.counts["changed"] == len(BILLS)
    # No events, so no deliveries: every delivery comes from one event (rule 5).
    assert count(conn, "select count(*) from core.bill_events") == 0
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", NM) == 12
    # Raw first (rule 3): the listing, the two folders, and each measure with its roll calls.
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) > 3 + 12
    state = State.load(load_cursor(conn, SOURCE, NM).value)
    assert state.backfill is None and len(state.lists["2026"]) == 12
    # Every roll call so far is stored with all its casts, and adds up (section 6, vote sums).
    assert count(conn, "select count(*) from core.votes where counts_match is not true") == 0
    assert count(conn, "select count(*) from core.votes") == 8  # those posted by February 10


def test_a_live_run_writes_exactly_the_new_events(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    replay = http(D1)
    result = run_live(conn, replay, store, now=late_on(D1), rotate=0)
    assert fetched(replay) == ["HB 103", "HB 96", "HM 1", "SB 18", "SB 96"]
    assert_changes(
        conn,
        result,
        [
            ("HB 103", "action.added"),  # passed the House
            ("HB 103", "stage.changed"),
            ("HB 103", "vote.recorded"),
            ("HB 96", "action.added"),  # cleared HAFC: still in committee stage
            ("HM 1", "action.added"),  # cleared HHHC
            ("HM 1", "action.added"),  # postponed indefinitely
            ("HM 1", "stage.changed"),
            ("HM 1", "stage.changed"),
            ("SB 18", "action.added"),  # failed in the Senate
            ("SB 18", "stage.changed"),
            ("SB 18", "vote.recorded"),
            ("SB 96", "action.added"),  # a floor amendment, passage, and the House referral
            ("SB 96", "action.added"),
            ("SB 96", "action.added"),
            ("SB 96", "stage.changed"),
            ("SB 96", "stage.changed"),
            ("SB 96", "vote.recorded"),  # filed by number: 010.084.PDF
        ],
    )
    # The roll call filed by number was read once to learn its measure.
    assert State.load(load_cursor(conn, SOURCE, NM).value).numbered["2026/010.084.PDF"] == (
        "2026/SB96"
    )
    final = stages(conn)
    assert final["SB 18"] == "dead" and final["HM 1"] == "dead"
    assert final["HB 103"] == "passed_origin" and final["SB 96"] == "in_second_chamber"


def test_the_same_payloads_twice_write_nothing(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run_live(conn, http(D1), store, now=late_on(D1), rotate=0)

    # The same day again: the listing's table and both folders are unchanged, so nothing is read.
    replay = http(D1)
    again = run_live(conn, replay, store, now=late_on(D1), rotate=0)
    assert_idempotent(conn, again)
    assert fetched(replay) == []
    assert again is not None and again.counts["requests"] == 4  # form, list, two folders
    assert again.counts["list_unchanged"] == 1 and again.counts["folder_unchanged"] == 2

    # Rotated, every page is read again, and an unchanged page goes no further (rule 4).
    replay = http(D1)
    rotated = run_live(conn, replay, store, now=late_on(D1), rotate=12)
    assert_idempotent(conn, rotated)
    assert rotated is not None and rotated.counts["pages_unchanged"] == 12
    assert len(fetched(replay)) == 12

    # Forgotten, the whole year is listed and every measure committed again: no event.
    value = load_cursor(conn, SOURCE, NM).value
    value.update(lists={}, tables={}, pages={})
    save_cursor(conn, SOURCE, NM, State.load(value).cursor())
    replay_run = run_live(conn, http(D1), store, now=late_on(D1), rotate=0)
    assert_idempotent(conn, replay_run)
    assert replay_run is not None and replay_run.counts["unchanged"] == len(BILLS)


def test_out_of_session_it_runs_once_a_day(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    after = date(2026, 3, 12)
    first = run_live(conn, http(after), store, now=late_on(after), rotate=0)
    assert first is not None and first.status == "succeeded"
    events = run_events(conn, first.run_id)
    assert ("HB 2", "stage.changed") in events  # signed March 11
    later = datetime(2026, 3, 12, 23, 32, tzinfo=MOUNTAIN).astimezone(UTC)  # in the idle pace
    assert run_live(conn, http(after), store, now=later) is None
    tomorrow = datetime(2026, 3, 14, 0, 0, tzinfo=MOUNTAIN).astimezone(UTC)
    assert run_live(conn, http(after), store, now=tomorrow, rotate=0) is not None
    assert stages(conn)["HB 153"] == "vetoed" and stages(conn)["HB 9"] == "enacted"


def test_a_changed_shape_stops_the_run(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    before = load_cursor(conn, SOURCE, NM).value
    replay = http(D1)
    url = endpoints.bill(YEAR, "SB", 18)
    replay.routes[url] = Recorded(
        replay.routes[url].body.replace(b"dataListActions", b"dataListSomething"), HTML
    )
    with pytest.raises(ShapeChanged, match="no action list"):
        run_live(conn, replay, store, now=late_on(D1), rotate=0)
    assert load_cursor(conn, SOURCE, NM).value == before  # nothing moved
    cur = conn.cursor()
    cur.execute(
        "select status from ingest.runs where adapter = %s order by id desc limit 1", (SOURCE,)
    )
    assert cur.fetchone()[0] == "failed"
    conn.commit()
    result = run_live(conn, http(D1), store, now=late_on(D1), rotate=0)
    assert result is not None and ("SB 18", "stage.changed") in run_events(conn, result.run_id)


def test_a_missing_vote_pdf_retries_the_measure(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    replay = http(D1)
    del replay.routes[endpoints.vote(YEAR, "SB0018SVOTE.PDF")]
    first = run_live(conn, replay, store, now=late_on(D1), rotate=0)
    assert first is not None and first.status == "partial"
    assert State.load(load_cursor(conn, SOURCE, NM).value).retry == {"2026/SB18": 1}
    assert ("SB 18", "stage.changed") not in run_events(conn, first.run_id)
    second = run_live(conn, http(D1), store, now=late_on(D1), rotate=0)
    assert second is not None and ("SB 18", "vote.recorded") in run_events(conn, second.run_id)
    assert State.load(load_cursor(conn, SOURCE, NM).value).retry == {}
