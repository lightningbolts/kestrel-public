"""State lobbying for Tennessee (K-1021, decision 0889), from recorded fixtures only (AGENTS.md
rule 14): `python -m kestrel_ingest.lobbying.states.record` with --tn 2025 --tn 2026."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.lobbying.states import base, live, tennessee
from test_k07_live_db import DB, HOST, admin_sql
from test_k959_state_lobbying import add_session, one, query
from test_k1005_state_lobbying import ERROR_PAGE, Site

from scripts.testing import scratch_db as scratch_dbs

TODAY = date(2026, 12, 23)  # week 52: the turn of the ids that are 0 by 13
TN = tennessee.Tennessee().jurisdiction
NEXT_QUARTER = date(2027, 1, 4)
EMPTY = b"<html><title>Search Results - Lobby</title><table><th>Lobbyist</th></table></html>\n"


class Session(Site):
    """The recorded pages: searches are posted, and an archive page needs the session's cookie."""

    def __init__(self) -> None:
        super().__init__("tn")
        for year in (2027, 2028):
            self.pages[tennessee.search_url(year)] = EMPTY

    def post(self, url: str, body: bytes, content_type: str) -> Response:
        key = tennessee.search_url(int(parse_qs(body.decode())["lobbyistYear"][0]))
        self.asked.append(key)
        return Response(url, 200, "text/html", self.pages[key])

    def get(self, url: str, *, headers: dict[str, str] | None = None, **kw: Any) -> Response:
        if url == tennessee.SEARCH:
            self.asked.append(url)
            return Response(url, 200, "text/html", self.pages[url], cookies="JSESSIONID=x")
        if headers != {"Cookie": "JSESSIONID=x"}:
            return Response(url, 400, "text/html", b"no session")
        return super().get(url, **kw)

    def archives(self) -> list[str]:
        return [u.rsplit("=", 1)[1] for u in self.asked if "archive.htm" in u]

    def change(self, lobbyist: str, change: Callable[[str], str]) -> None:
        url = tennessee.archive_url(lobbyist)
        self.pages[url] = change(self.pages[url].decode("iso-8859-1")).encode("iso-8859-1")

    def drop_line(self, year: int, lobbyist: str) -> None:
        """One line less for a lobbyist in a year's search."""
        key = tennessee.search_url(year)
        line = f'<tr><td><a href="viewLobbyistDashboard.htm?lobbyistId={lobbyist}">REDACTED</a>'
        self.pages[key] = self.pages[key].replace(f"{line}</td></tr>".encode(), b"", 1)


@pytest.fixture
def conn() -> Iterator[Any]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    owner = pg8000.dbapi.connect(host=HOST, database=name, user="kestrel", password="kestrel")
    owner.cursor().execute(
        "truncate core.lobby_reports, core.lobby_bill_links, core.lobby_sources,"
        " core.lobby_org_periods, core.lobby_filer_periods, core.lobby_jurisdiction_periods cascade"
    )
    owner.commit()
    owner.close()
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        ensure_state(c, "tn")
        add_session(c, TN, "114", "regular", date(2025, 1, 14))
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture
def store(tmp_path: Path) -> DirStore:
    return DirStore(tmp_path / "raw")


def run(conn: Any, store: DirStore, at: Session, today: date = TODAY) -> Any:
    return base.run_state(conn, at, store, tennessee.Tennessee(), today)


def load(conn: Any, store: DirStore, at: Session | None = None, today: date = TODAY) -> Any:
    got = run(conn, store, at or Session(), today)
    assert not got.errors, got.errors
    return got


def stored(conn: Any) -> list[list[Any]]:
    return query(
        conn,
        "select source_key, content_hash, changed_at, removed_at from core.lobby_reports"
        " where jurisdiction_id = %s order by source_key",
        TN,
    )


def test_tennessee_is_registered() -> None:
    assert live.STATES["tn"] is tennessee.Tennessee


def test_a_row_per_registration_of_every_year(conn: Any, store: DirStore) -> None:
    load(conn, store)
    assert query(
        conn,
        "select extract(year from period_start)::int, count(*), count(compensation),"
        " count(expenses) from core.lobby_reports group by 1 order by 1",
    ) == [[2025, 7, 0, 0], [2026, 9, 0, 0]]
    # A withdrawn registration ends the day it was withdrawn.
    assert query(
        conn,
        "select lobbyist_name, filer_state_id, period_start, period_end, client_state_id is null"
        " from core.lobby_reports where source_key like 'tn:2026:3022:%%'",
    ) == [["Richard Colbert. EXTRA", "l-3022", date(2026, 1, 1), date(2026, 2, 5), False]]


def test_a_second_run_reads_only_the_turn_and_writes_nothing(conn: Any, store: DirStore) -> None:
    load(conn, store)
    before, cursor = stored(conn), query(conn, "select cursor from ingest.cursors")
    again = Session()
    got = load(conn, store, again)
    # Week 52 is turn 0: only the ids that are 0 by 13 are read again.
    assert again.archives() == [w for w in ("4", "679", "1523", "2212", "2682", "3022")
                                if int(w) % 13 == 0]  # fmt: skip
    assert not [u for u in again.asked if "lobbyistYear=2025" in u]  # past years: once a quarter
    assert stored(conn) == before and query(conn, "select cursor from ingest.cursors") == cursor
    assert not got.counts["reports_added"] and not got.counts["reports_changed"]


def test_a_changed_count_reads_that_lobbyist_and_notes_what_is_gone(
    conn: Any, store: DirStore
) -> None:
    load(conn, store)
    at = Session()
    at.drop_line(2026, "2682")
    at.change("2682", lambda page: _without_one(page, "2026"))
    got = load(conn, store, at)
    assert "2682" in at.archives()
    assert got.counts["reports_missed"] == 1 and not got.counts["reports_added"]
    assert not got.counts["reports_removed"]  # not before a second read (decision 0908)


# --- a registration that is gone (decision 0908) --------------------------------------------------

T0 = datetime(2026, 12, 23, 19, tzinfo=UTC)  # TODAY's turn is of no recorded lobbyist


def later(conn: Any, store: DirStore, at: Session, hours: float) -> Any:
    at.asked.clear()
    now = T0 + timedelta(hours=hours)
    got = base.run_state(conn, at, store, tennessee.Tennessee(), TODAY, now=now)
    assert not got.errors, got.errors
    return got


def lacking(*lobbyists: str) -> Session:
    """The site with one registration of 2026 gone for each of these, from search and page."""
    at = Session()
    for who in lobbyists:
        at.drop_line(2026, who)
        at.change(who, lambda page: _without_one(page, "2026"))
    return at


def entry(conn: Any) -> Any:
    return query(conn, "select cursor, xmin::text from ingest.cursors")


def gone(conn: Any) -> list[str]:
    return [str(r[0]).split(":")[2] for r in stored(conn) if r[3] is not None]


def test_a_registration_goes_when_its_page_is_read_again(conn: Any, store: DirStore) -> None:
    load(conn, store)
    before, at = stored(conn), lacking("2682")
    assert later(conn, store, at, 0).counts["reports_missed"] == 1
    kept = entry(conn)
    got = later(conn, store, at, 19)  # it is read again, and too soon
    assert at.archives() == ["2682"] and (stored(conn), entry(conn)) == (before, kept)
    assert (got.counts["pages_read"], got.counts["pages_skipped"]) == (1, 5)
    got = later(conn, store, at, 20)
    assert at.archives() == ["2682"] and got.counts["reports_removed"] == 1
    assert gone(conn) == ["2682"]
    after = stored(conn), entry(conn)
    later(conn, store, at, 60)
    assert at.archives() == [] and (stored(conn), entry(conn)) == after


def test_a_registration_that_is_back_stays(conn: Any, store: DirStore) -> None:
    load(conn, store)
    before = stored(conn)
    later(conn, store, lacking("2682"), 0)
    assert later(conn, store, Session(), 20).counts["reports_back"] == 1
    assert later(conn, store, lacking("2682"), 40).counts["reports_missed"] == 1
    assert stored(conn) == before


@pytest.mark.parametrize("another_changed", [False, True])
def test_a_page_that_failed_confirms_nothing(
    conn: Any, store: DirStore, another_changed: bool
) -> None:
    """The digest of all pages is the same, or another lobbyist's page moved it."""
    load(conn, store)
    later(conn, store, lacking("2212", "2682"), 0)
    at = lacking("2212", "2682", *(["3022"] if another_changed else []))
    whole = dict(at.pages)
    at.change("2682", lambda page: page[: len(page) // 2])
    got = later(conn, store, at, 20)
    assert got.counts["pages_unread"] == 1 and got.counts["reports_removed"] == 1
    assert gone(conn) == ["2212"]  # its page was read, and the other's was not
    at.pages = whole
    got = later(conn, store, at, 39)  # the first note still counts, not the failed read
    assert "2682" in at.archives() and got.counts["reports_removed"] == 1
    assert gone(conn) == ["2212", "2682"]


def test_a_noted_lobbyist_is_never_read_from_a_stored_page(conn: Any, store: DirStore) -> None:
    load(conn, store)
    at = lacking("2682")
    later(conn, store, at, 0)
    # A run stopped while it was writing: the pages' signs are gone, the notes are not.
    cur = conn.cursor()
    cur.execute(
        "update ingest.cursors set cursor = cursor #- '{slices,all,modified}'"
        " #- '{slices,all,digest}'"
    )
    conn.commit()
    got = later(conn, store, at, 20)
    assert at.archives() == ["2682"] and got.counts["pages_resumed"] == 5
    assert got.counts["reports_removed"] == 1


def test_a_new_lobbyist_with_nothing_to_store_is_no_empty_source(
    conn: Any, store: DirStore
) -> None:
    load(conn, store)
    before, at = stored(conn), Session()
    at.pages[tennessee.search_url(2027)] = _one_more(EMPTY, "9")
    at.pages[tennessee.archive_url("9")] = _none_found(_archive_text(at, "4")).encode("iso-8859-1")
    later(conn, store, at, 0)
    assert at.archives() == ["9"] and stored(conn) == before


def _without_one(page: str, year: str) -> str:
    row = next(
        m[0]
        for m in re.finditer(r"<tr[^>]*>.*?</tr>", page, re.S)
        if re.search(rf"<td>\s*{year}\s*</td>", m[0])
    )
    return page.replace(row, "", 1)


@pytest.mark.parametrize(
    ("change", "words"),
    [
        (lambda page: ERROR_PAGE.decode(), "not a whole"),
        (lambda page: page[: len(page) // 2], "not a whole"),
        (lambda page: page.replace("Registration Year", "Year"), "no column Registration Year"),
        (lambda page: _without_one(page, "2026"), "fewer registrations"),
    ],
)
def test_a_page_that_cannot_be_used_keeps_that_lobbyists_rows(
    conn: Any, store: DirStore, change: Callable[[str], str], words: str
) -> None:
    load(conn, store)
    before = stored(conn)
    at = Session()
    at.change("2212", change)
    at.pages[tennessee.search_url(2026)] += b"\n"
    key = tennessee.search_url(2026)
    line = b'<tr><td><a href="viewLobbyistDashboard.htm?lobbyistId=2212">REDACTED</a></td></tr>'
    if words != "fewer registrations":  # one more line, so that the page is read again
        at.pages[key] = at.pages[key].replace(b"</table>", line + b"</table>")
    else:
        at.drop_line(2025, "2212")
        at.drop_line(2026, "2212")
        at.pages[key] = at.pages[key].replace(b"</table>", line + line + line + b"</table>")
    got = run(conn, store, at)
    assert got.counts["pages_unread"] == 1 and stored(conn) == before
    cursor = query(conn, "select cursor from ingest.cursors")[0][0]
    cursor = json.loads(cursor) if isinstance(cursor, str) else cursor
    assert cursor["slices"]["all"]["modified"]["2212"][0].startswith("?")  # read again


def _drop_all(page: str, year: str) -> str:
    while re.search(rf"<td>\s*{year}\s*</td>", page):
        page = _without_one(page, year)
    return page


def test_a_page_short_of_a_past_year_removes_nothing(conn: Any, store: DirStore) -> None:
    load(conn, store)
    before = stored(conn)
    at = Session()
    at.pages[tennessee.search_url(2026)] = _one_more(at.pages[tennessee.search_url(2026)], "2212")
    row = next(
        m[0]
        for m in re.finditer(r"<tr[^>]*>.*?</tr>", _archive_text(at, "2212"), re.S)
        if re.search(r"<td>\s*2026\s*</td>", m[0])
    )
    new = re.sub(r"lobbyistRegistrationId=\d+", "lobbyistRegistrationId=99999999", row)
    at.change("2212", lambda page: _drop_all(page.replace(row, row + new, 1), "2025"))
    got = run(conn, store, at)
    assert "2212" in at.archives() and got.counts["pages_unread"] == 1
    assert stored(conn) == before
    # The next quarter's search says the same as the page: now they are noted, to go after a second
    # read (decision 0908), and the new one is added.
    later = Session()
    later.pages = dict(at.pages)
    later.drop_line(2025, "2212")
    later.drop_line(2025, "2212")
    got = load(conn, store, later, NEXT_QUARTER)
    assert got.counts["reports_missed"] == 2 and got.counts["reports_added"] == 1
    assert not got.counts["reports_removed"]


def test_a_past_years_changed_count_is_read_in_the_quarter(conn: Any, store: DirStore) -> None:
    # A lobbyist with no current registration gains one in 2025.
    at = Session()
    at.pages[tennessee.search_url(2026)] = at.pages[tennessee.search_url(2026)].replace(
        b'<tr><td><a href="viewLobbyistDashboard.htm?lobbyistId=679">REDACTED</a></td></tr>', b""
    )
    at.change("679", lambda page: _drop_all(page, "2026"))
    load(conn, store, at)
    row = next(
        m[0]
        for m in re.finditer(r"<tr[^>]*>.*?</tr>", _archive_text(at, "679"), re.S)
        if re.search(r"<td>\s*2025\s*</td>", m[0])
    )
    new = re.sub(r"lobbyistRegistrationId=\d+", "lobbyistRegistrationId=99999999", row)
    at.change("679", lambda page: page.replace(row, row + new, 1))
    key = tennessee.search_url(2025)
    at.pages[key] = _one_more(at.pages[key], "679")
    at.asked.clear()
    got = load(conn, store, at, NEXT_QUARTER)
    assert "679" in at.archives() and got.counts["reports_added"] == 1


def _archive_text(at: Session, lobbyist: str) -> str:
    return at.pages[tennessee.archive_url(lobbyist)].decode("iso-8859-1")


def _one_more(search: bytes, lobbyist: str) -> bytes:
    line = (
        f'<tr><td><a href="viewLobbyistDashboard.htm?lobbyistId={lobbyist}">REDACTED</a></td></tr>'
    )
    return search.replace(b"</table>", line.encode() + b"</table>")


class Stops(Session):
    """Answers this many archive pages, then `status`, or a connection that times out."""

    def __init__(self, pages: int, status: int = 0) -> None:
        super().__init__()
        self.left, self.status = pages, status

    def get(self, url: str, *, headers: dict[str, str] | None = None, **kw: Any) -> Response:
        if "archive.htm" in url:
            if not self.left:
                self.asked.append(url)
                if not self.status:
                    raise TimeoutError("timed out")
                return Response(url, self.status, "text/html", b"no")
            self.left -= 1
        return super().get(url, headers=headers, **kw)


def test_a_first_load_that_stopped_goes_on_from_its_stored_pages(
    conn: Any, store: DirStore
) -> None:
    stopped = run(conn, store, Stops(4))
    assert stopped.errors and not stored(conn)
    at = Session()
    got = load(conn, store, at)
    assert at.archives() == ["2682", "3022"] and got.counts["pages_resumed"] == 4
    assert len(stored(conn)) == 16
    # A row names the stored page it was read from.
    assert one(conn, "select count(*) from core.lobby_reports where raw_object_id is null") == 0


def test_a_stored_page_that_the_searches_no_longer_match_is_asked_again(
    conn: Any, store: DirStore
) -> None:
    run(conn, store, Stops(4))
    at = Session()
    at.drop_line(2026, "2212")
    at.change("2212", lambda page: _without_one(page, "2026"))
    load(conn, store, at)
    assert at.archives() == ["2212", "2682", "3022"] and len(stored(conn)) == 15


def test_stored_pages_are_for_a_first_load_only(conn: Any, store: DirStore) -> None:
    day = date(2026, 10, 20)  # week 43: the turn of the ids that are 4 by 13
    load(conn, store, None, day)
    at = Session()
    got = load(conn, store, at, day)
    assert at.archives() == ["4", "2682"] and not got.counts["pages_resumed"]


@pytest.mark.parametrize("status", [401, 403, 429])
def test_a_refusal_ends_the_run_at_once(conn: Any, store: DirStore, status: int) -> None:
    at = Stops(2, status)
    got = run(conn, store, at)
    assert got.errors and f"HTTP {status}" in got.errors[0]["message"]
    assert len(at.archives()) == 3 and at.asked[-1].endswith(at.archives()[-1])
    assert not stored(conn)


def _none_found(page: str) -> str:
    return re.sub(r"<table[^>]*>.*?</table>", tennessee.NONE_FOUND, page, count=1, flags=re.S)


def test_next_years_search_may_list_more_than_the_archive(conn: Any, store: DirStore) -> None:
    at = Session()
    line = b'<tr><td><a href="viewLobbyistDashboard.htm?lobbyistId=2212">REDACTED</a></td></tr>'
    at.pages[tennessee.search_url(2027)] = EMPTY.replace(b"</table>", line + b"</table>")
    got = load(conn, store, at)
    assert not got.counts["pages_unread"]
    assert stored(conn)


def test_no_registrations_found_never_removes_stored_rows(conn: Any, store: DirStore) -> None:
    load(conn, store)
    before = stored(conn)
    at = Session()
    at.change("2212", _none_found)
    at.drop_line(2026, "2212")
    at.drop_line(2026, "2212")
    got = run(conn, store, at)
    assert got.counts["pages_unread"] == 1 and stored(conn) == before


def test_a_lobbyist_with_no_registration_is_not_a_fault(conn: Any, store: DirStore) -> None:
    at = Session()
    at.change("4", _none_found)
    at.drop_line(2025, "4")
    at.drop_line(2026, "4")
    got = load(conn, store, at)
    assert not got.counts["pages_unread"]
    assert not query(conn, "select 1 from core.lobby_reports where filer_state_id = 'l-4'")


def test_an_error_page_for_the_search_or_the_session_is_refused(conn: Any, store: DirStore) -> None:
    load(conn, store)
    before = stored(conn)
    at = Session()
    at.pages[tennessee.search_url(2026)] = ERROR_PAGE
    got = run(conn, store, at)
    assert got.errors and "not a whole Search Results page" in got.errors[0]["message"]
    at = Session()
    at.pages[tennessee.search_url(2026)] = EMPTY
    got = run(conn, store, at)
    assert got.errors and "no lobbyist" in got.errors[0]["message"]
    assert stored(conn) == before


def test_nothing_stored_holds_a_contact_and_no_event_is_written(conn: Any, store: DirStore) -> None:
    load(conn, store)
    text = json.dumps(query(conn, "select to_jsonb(r) from core.lobby_reports r"), default=str)
    assert "REDACTED" not in text and "@" not in text
    assert not re.search(r"\b\d{3}-\d{3}-\d{4}\b", text)
    assert one(conn, "select count(*) from core.bill_events") == 0
