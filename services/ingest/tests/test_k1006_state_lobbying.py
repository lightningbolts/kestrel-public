"""State lobbying for Iowa and North Carolina (K-1006, decision 0903), from recorded fixtures only
(AGENTS.md rule 14). Iowa's are the declarations page cut to its General Assemblies and headings,
the newest page of GA 91 as sent, a short page of real rows of ten bills, and the empty answer.
North Carolina's are the compilation page's links, the 2025 workbook cut to a few principals with
its totals row added again, and three pages of the 2023 PDF."""

from __future__ import annotations

import ctypes
import gzip
import io
import json
import re
import uuid
import zipfile
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.lobbying import rollups
from kestrel_ingest.lobbying.states import base, iowa, live, north_carolina
from test_k07_live_db import DB, HOST, admin_sql
from test_k959_state_lobbying import add_bill, add_session, one, query

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures" / "states"
TODAY = date(2026, 12, 23)
IA, NC = iowa.Iowa(), north_carolina.NorthCarolina()
STATES: dict[str, type[base.State]] = {"ia": iowa.Iowa, "nc": north_carolina.NorthCarolina}


class Site:
    """The recorded answers by URL. Iowa's list is asked as of now, which is not part of the key."""

    def __init__(self, state: str) -> None:
        manifest = json.loads((FIXTURES / state / "manifest.json").read_text())
        self.pages = {
            url: gzip.decompress((FIXTURES / state / name).read_bytes())
            for name, url in manifest.items()
        }
        self.asked: list[str] = []
        self.status: dict[str, int] = {}  # an answer other than 200, by URL

    def get(
        self, url: str, *, etag: str | None = None, last_modified: str | None = None,
        accept_gzip: bool = False,
    ) -> Response:  # fmt: skip
        url = re.sub(r"&date=[^&]*", "", url)
        self.asked.append(url)
        if url in self.status:
            return Response(url, self.status[url], "text/html", b"<html>No</html>")
        if "&ba=" in url:
            return Response(url, 200, "text/html", self.by_bill(url.split("&ba=")[1]))
        assert url in self.pages, f"an unrecorded request: {url}"
        return Response(url, 200, "text/plain", self.pages[url])

    listed: tuple[bytes, ...] = ()  # what Iowa's search by bill looks in, when not the list

    def by_bill(self, bills: str) -> bytes:
        """Iowa's search by bill: the rows of these bills, as the list has them."""
        pages = self.listed or tuple(b for u, b in self.pages.items() if "index=" in u)
        rows = [r for body in pages for r in ROW.findall(body)]
        named = [re.sub(rb"<[^>]+>|\s", b"", r.split(b"</td>")[0]).decode() for r in rows]
        return b"".join(r for r, n in zip(rows, named, strict=True) if n in bills.split(","))

    def url(self, part: str) -> str:
        found = [u for u in self.pages if u.endswith(part)]
        assert len(found) == 1, found
        return found[0]

    def edit(self, part: str, change: Callable[[bytes], bytes]) -> None:
        url = self.url(part)
        self.pages[url] = change(self.pages[url])


ROW = re.compile(rb'<tr class="decRow">.*?</tr>\s*', re.S)
PAGE1, PAGE2 = "index=1&loadAll=false", "index=2&loadAll=false"
SHEET = "2026_compilation_report.xlsx"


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
        ensure_state(c, "ia")
        ensure_state(c, "nc")
        add_session(c, IA.jurisdiction, "2025-2026", "biennium", date(2025, 1, 13))
        add_session(c, NC.jurisdiction, "2025", "regular", date(2025, 1, 8))
        add_bill(c, IA.jurisdiction, "2025-2026", "HF", 2801)
        add_bill(c, IA.jurisdiction, "2025-2026", "SF", 2)
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture
def store(tmp_path: Path) -> DirStore:
    return DirStore(tmp_path / "raw")


def run(conn: Any, store: DirStore, abbr: str, site: Site, today: date = TODAY) -> Any:
    return base.run_state(conn, site, store, STATES[abbr](), today)


def load(conn: Any, store: DirStore, abbr: str, site: Site | None = None) -> Any:
    got = run(conn, store, abbr, site or Site(abbr))
    assert not got.errors, got.errors
    return got


def stored(conn: Any, abbr: str) -> list[list[Any]]:
    return query(
        conn,
        "select source_key, content_hash, changed_at, removed_at from core.lobby_reports"
        " where jurisdiction_id = %s order by source_key",
        STATES[abbr]().jurisdiction,
    )


def refused(conn: Any, store: DirStore, abbr: str, site: Site, words: str) -> None:
    before = stored(conn, abbr)
    got = run(conn, store, abbr, site)
    assert got.errors and all(words in e["message"] for e in got.errors), got.errors
    assert stored(conn, abbr) == before


def test_registry() -> None:
    assert live.STATES["ia"] is iowa.Iowa and live.STATES["nc"] is north_carolina.NorthCarolina


# --- Iowa ------------------------------------------------------------------------------------


def positions_of(conn: Any, client: str) -> set[tuple[str, int, str, str, str]]:
    found = set()
    for stored_positions, start in query(
        conn,
        "select positions, period_start::text from core.lobby_reports"
        " where jurisdiction_id = %s and client_name_raw = %s",
        IA.jurisdiction,
        client,
    ):
        for p in stored_positions:
            found.add((p["type"], p["number"], p["position"], p["as_written"], start[:7]))
    return found


def test_iowa_loads_positions_as_stated(conn: Any, store: DirStore) -> None:
    site = Site("ia")
    got = load(conn, store, "ia", site)
    assert got.counts["reports_added"] > 30
    copic = positions_of(conn, "COPIC")
    # A change of position is a later declaration: each month keeps its own.
    assert ("SF", 2, "undecided", "Undecided", "2025-01") in copic
    assert ("SF", 2, "oppose", "Against", "2025-02") in copic
    words = {r[0] for r in query(
        conn,
        "select distinct p->>'as_written' from core.lobby_reports r,"
        " jsonb_array_elements(r.positions) p where r.jurisdiction_id = %s",
        IA.jurisdiction,
    )}  # fmt: skip
    assert words == {"For", "Against", "Undecided"}
    # No row states an amount, and study bills stay as written without a number to link.
    assert (
        one(
            conn,
            "select count(*) from core.lobby_reports where jurisdiction_id = %s and"
            " (compensation is not null or expenses is not null)",
            IA.jurisdiction,
        )
        == 0
    )
    assert (
        one(
            conn,
            "select count(*) from core.lobby_reports r, unnest(r.bills_as_written) w"
            " where r.jurisdiction_id = %s and w like 'HSB %%'",
            IA.jurisdiction,
        )
        > 0
    )
    assert (
        one(
            conn,
            "select count(*) from core.lobby_reports r, jsonb_array_elements(r.positions) p"
            " where r.jurisdiction_id = %s and p->>'type' in ('HSB', 'SSB')",
            IA.jurisdiction,
        )
        == 0
    )
    assert one(conn, "select count(*) from core.lobby_bill_links") > 0


def test_iowa_unchanged_run_reads_two_pages_and_writes_nothing(conn: Any, store: DirStore) -> None:
    load(conn, store, "ia")
    before = stored(conn, "ia")
    site = Site("ia")
    got = load(conn, store, "ia", site)
    assert len(site.asked) == 2  # the list of General Assemblies and the newest page
    assert got.counts["reports_added"] + got.counts["reports_changed"] == 0
    assert stored(conn, "ia") == before


def test_iowa_new_declaration_changes_only_its_row(conn: Any, store: DirStore) -> None:
    load(conn, store, "ia")
    before = {r[0]: r for r in stored(conn, "ia")}
    site = Site("ia")

    def newer(body: bytes) -> bytes:
        first = re.search(rb'<tr class="decRow">.*?</tr>\s*', body, re.S)[0]  # type: ignore[index]
        later = first.replace(b"10/05/2026 09:44 AM", b"10/06/2026 09:00 AM")
        return later.replace(b"<td>For</td>", b"<td>Against</td>") + body.replace(
            body.split(b"</tr>")[-2] + b"</tr>", b""
        )

    site.edit(PAGE1, newer)
    got = load(conn, store, "ia", site)
    assert got.counts["reports_changed"] == 1 and got.counts["reports_added"] == 0
    assert got.counts["reports_removed"] == 0
    assert len(site.asked) == 2
    after = {r[0]: r for r in stored(conn, "ia")}
    assert set(after) == set(before)
    changed = [k for k in after if after[k][1] != before[k][1]]
    assert len(changed) == 1
    assert (
        one(
            conn,
            "select p->>'position' from core.lobby_reports r, jsonb_array_elements(r.positions) p"
            " where r.source_key = %s and p->>'type' = 'HF' and (p->>'number')::int = 2801",
            changed[0],
        )
        == "oppose"
    )


def test_iowa_a_withdrawn_declaration_shows_as_stated(conn: Any, store: DirStore) -> None:
    load(conn, store, "ia")
    site = Site("ia")

    def withdrawn(body: bytes) -> bytes:
        first = re.search(rb'<tr class="decRow">.*?</tr>\s*', body, re.S)[0]  # type: ignore[index]
        later = first.replace(b"10/05/2026 09:44 AM", b"10/06/2026 09:00 AM")
        return later.replace(b"<td>For</td>", b"<td>Withdrawn</td>") + body.replace(
            body.split(b"</tr>")[-2] + b"</tr>", b""
        )

    site.edit(PAGE1, withdrawn)
    load(conn, store, "ia", site)
    assert query(
        conn,
        "select distinct p->>'position', p->>'as_written' from core.lobby_reports r,"
        " jsonb_array_elements(r.positions) p"
        " where r.jurisdiction_id = %s and p->>'as_written' = 'Withdrawn'",
        IA.jurisdiction,
    ) == [["withdrawn", "Withdrawn"]]


def test_iowa_a_new_quarter_reads_the_whole_list_again(conn: Any, store: DirStore) -> None:
    load(conn, store, "ia")
    before = stored(conn, "ia")
    site = Site("ia")
    got = run(conn, store, "ia", site, date(2027, 1, 2))
    assert not got.errors, got.errors
    assert any(u.endswith(PAGE2) for u in site.asked)
    assert stored(conn, "ia") == before


@pytest.mark.parametrize(
    ("part", "change", "words"),
    [
        (PAGE1, lambda b: b[: len(b) // 2], "cut or of another shape"),
        (PAGE1, lambda b: b"<html><body>Sorry, an error occurred</body></html>", "neither"),
        (PAGE1, lambda b: b.replace(b"ga=91", b"ga=90"), "another General Assembly"),
        (PAGE1, lambda b: b.replace(b'class="effDate"', b'class="moved"'), "date column"),
        ("declarations", lambda b: b.replace(b"LSB Number", b"Status"), "columns"),
        ("declarations", lambda b: b.replace(b"General Assembly:", b"Session:"), "no General"),
    ],
)
def test_iowa_refuses_a_page_it_cannot_trust(
    conn: Any, store: DirStore, part: str, change: Callable[[bytes], bytes], words: str
) -> None:
    load(conn, store, "ia")
    site = Site("ia")
    site.edit(part, change)
    # A whole read, as a new quarter's: the changed page is certain to be read.
    before = stored(conn, "ia")
    got = run(conn, store, "ia", site, date(2027, 1, 2))
    assert got.errors and all(words in e["message"] for e in got.errors), got.errors
    assert stored(conn, "ia") == before


def test_iowa_rows_that_cannot_be_read_replace_nothing(conn: Any, store: DirStore) -> None:
    load(conn, store, "ia")
    before = stored(conn, "ia")
    site = Site("ia")
    site.edit(PAGE1, lambda b: b.replace(b"personID=28792", b"person=28792", 1))
    got = run(conn, store, "ia", site, date(2027, 1, 2))
    assert not got.errors, got.errors
    assert got.counts["lines_unread"] == 1 and got.counts["reports_removed"] == 0
    assert stored(conn, "ia") == before


def cut(rows: int) -> Callable[[bytes], bytes]:
    """A page without its last rows."""

    def change(body: bytes) -> bytes:
        for row in ROW.findall(body)[-rows:]:
            body = body.replace(row, b"", 1)
        return body

    return change


def test_iowa_a_list_that_ended_early_removes_nothing(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    load(conn, store, "ia")
    before = stored(conn, "ia")
    whole = Site("ia")
    site = Site("ia")
    site.edit(PAGE2, cut(4))  # few enough for the count of rows to pass
    site.listed = tuple(b for u, b in whole.pages.items() if "index=" in u)
    got = run(conn, store, "ia", site, date(2027, 1, 2))
    assert got.errors and "the search by bill disagree" in got.errors[0]["message"], got.errors
    assert stored(conn, "ia") == before
    assert sum("&ba=" in u for u in site.asked) == 1
    # Too many bills to ask about: nothing is asked, and nothing removed.
    monkeypatch.setattr(iowa, "SEARCHES", 0)
    site.asked.clear()
    got = run(conn, store, "ia", site, date(2027, 1, 2))
    assert got.errors and "too many to check" in got.errors[0]["message"], got.errors
    assert stored(conn, "ia") == before and not any("&ba=" in u for u in site.asked)


def test_iowa_notes_what_both_lists_have_lost(conn: Any, store: DirStore) -> None:
    load(conn, store, "ia")
    site = Site("ia")
    site.edit(PAGE2, cut(4))
    got = run(conn, store, "ia", site, date(2027, 1, 2))
    assert not got.errors, got.errors
    # Decision 0908: the search agrees, and the rows still wait for a second read of the list.
    assert got.counts["reports_missed"] > 0 and got.counts["removals_checked"] > 0
    assert got.counts["reports_removed"] == 0


def withdrawn_unreadable(readable: bool) -> Callable[[bytes], bytes]:
    """Page 1 with its first declaration withdrawn a day later."""

    def change(body: bytes) -> bytes:
        first = ROW.findall(body)[0]
        later = first.replace(b"10/05/2026 09:44 AM", b"10/06/2026 09:00 AM")
        later = later.replace(b"<td>For</td>", b"<td>Withdrawn</td>")
        if not readable:
            later = later.replace(b"personID=", b"person=")
        return cut(1)(body).replace(first, later + first, 1)

    return change


CARPENTERS = "Mid-American Carpenters Regional Council"


def test_iowa_an_unreadable_withdrawal_brings_no_support_back(conn: Any, store: DirStore) -> None:
    site = Site("ia")
    site.edit(PAGE1, withdrawn_unreadable(True))
    load(conn, store, "ia", site)
    withdrawn = {("HF", 2801, "withdrawn", "Withdrawn", "2026-10")}
    assert positions_of(conn, CARPENTERS) == withdrawn
    site = Site("ia")
    site.edit(PAGE1, withdrawn_unreadable(False))
    got = run(conn, store, "ia", site, date(2027, 1, 2))
    assert not got.errors and got.counts["positions_unsure"] == 1, (got.errors, got.counts)
    assert positions_of(conn, CARPENTERS) == withdrawn


def test_iowa_an_uncertain_position_is_not_stated(conn: Any, store: DirStore) -> None:
    site = Site("ia")
    site.edit(PAGE1, withdrawn_unreadable(False))
    load(conn, store, "ia", site)
    assert positions_of(conn, CARPENTERS) == set()
    assert query(
        conn,
        "select bills_as_written from core.lobby_reports where client_name_raw = %s",
        CARPENTERS,
    ) == [[["HF 2801"]]]


def test_iowa_a_removed_row_gives_no_bill_back(conn: Any, store: DirStore) -> None:
    load(conn, store, "ia")
    cur = conn.cursor()
    cur.execute(
        "update core.lobby_reports set removed_at = now() where client_name_raw = %s"
        " returning source_key, filer_key, lobbyist_name",
        (CARPENTERS,),
    )
    key, filer, name = cur.fetchone()
    first, day = date(2026, 10, 1), date(2026, 10, 7)
    again = base.Report(key, filer, name, CARPENTERS, first, day, "u", raw_id=1)
    again.bills = {"HF 3"}
    again.positions = [
        {"session": "2025-2026", "type": "HF", "number": 3, "position": "support",
         "as_written": "For"}
    ]  # fmt: skip
    (rep,) = iowa.merged(cur, [again])
    assert rep.bills == {"HF 3"} and [p["number"] for p in rep.positions] == [3]


def test_iowa_a_part_of_the_list_never_stands_for_the_whole(conn: Any, store: DirStore) -> None:
    site = Site("ia")
    site.edit(PAGE2, cut(18))
    load(conn, store, "ia", site)  # 52 declarations
    # The next day's read takes the first 50, and a quarter's whole list is then the same 50.
    site.edit(PAGE1, lambda b: b.replace(b"<td>For</td>", b"<td>Undecided</td>", 1))
    site.asked.clear()
    load(conn, store, "ia", site)
    assert not any(u.endswith(PAGE2) for u in site.asked)
    site.pages[site.url(PAGE2)] = site.pages[site.url("index=3&loadAll=false")]
    got = run(conn, store, "ia", site, date(2027, 1, 2))
    assert not got.errors, got.errors
    # One of the two is a second declaration of a bill already on the first page.
    assert got.counts["reports_missed"] == 1 and got.counts["reports_removed"] == 0


# A new quarter's first run, 2 January 2027, and the hours after it (decision 0908).
QUARTER = datetime(2027, 1, 2, 23, tzinfo=UTC)
CLOSED = datetime(2027, 1, 11, 23, tzinfo=UTC)  # General Assembly 91 ended the day before


def at(
    conn: Any, store: DirStore, site: Site, hours: float, start: datetime = QUARTER,
    allow_loss: bool = False,
) -> Any:  # fmt: skip
    """A run some hours after `start`, with nothing asked before it."""
    now = start + timedelta(hours=hours)
    site.asked.clear()
    state = iowa.Iowa(allow_loss=allow_loss, _clock=lambda: now)
    got = base.run_state(conn, site, store, state, now.date(), now=now, allow_loss=allow_loss)
    assert not got.errors, got.errors
    return got


def read_whole(site: Site) -> bool:
    return any(u.endswith(PAGE2) for u in site.asked)


def gone(conn: Any) -> int:
    return sum(r[3] is not None for r in stored(conn, "ia"))


def cursor(conn: Any, abbr: str) -> Any:
    source = STATES[abbr]().source
    return query(conn, "select cursor, xmin::text from ingest.cursors where adapter = %s", source)


def later_first(day: bytes) -> Callable[[bytes], bytes]:
    """Page 1 with its first declaration changed to Against on another day: a new declaration."""

    def change(body: bytes) -> bytes:
        first = ROW.findall(body)[0]
        new = first.replace(b"10/05/2026 09:44 AM", day + b" 09:00 AM")
        new = new.replace(b"<td>For</td>", b"<td>Against</td>")
        return cut(1)(body).replace(first, new + first)

    return change


def test_iowa_a_loss_is_read_whole_again_the_next_day(conn: Any, store: DirStore) -> None:
    load(conn, store, "ia")
    before = stored(conn, "ia")
    site = Site("ia")
    site.edit(PAGE2, cut(4))
    missed = at(conn, store, site, 0).counts["reports_missed"]
    assert missed and read_whole(site) and stored(conn, "ia") == before
    kept = cursor(conn, "ia")
    at(conn, store, site, 19)  # too soon for a second read: two pages, which say nothing of it
    assert len(site.asked) == 2 and stored(conn, "ia") == before and cursor(conn, "ia") == kept
    got = at(conn, store, site, 24)  # the same whole list
    assert read_whole(site) and got.counts["reports_removed"] == missed == gone(conn)
    kept = stored(conn, "ia"), cursor(conn, "ia")
    at(conn, store, site, 48)
    assert len(site.asked) == 2 and (stored(conn, "ia"), cursor(conn, "ia")) == kept


def test_iowa_a_part_of_the_list_confirms_no_loss(conn: Any, store: DirStore) -> None:
    load(conn, store, "ia")
    site = Site("ia")
    site.edit(PAGE2, cut(4))
    missed = at(conn, store, site, 0).counts["reports_missed"]
    site.edit(PAGE1, later_first(b"10/06/2026"))
    got = at(conn, store, site, 19)
    assert not read_whole(site) and got.counts["reports_changed"] == 1 and not gone(conn)
    # The part it read did not hold the rows. The note keeps its time through it.
    got = at(conn, store, site, 21)
    assert read_whole(site) and got.counts["reports_removed"] == missed == gone(conn)


def test_iowa_a_row_that_is_back_stays(conn: Any, store: DirStore) -> None:
    load(conn, store, "ia")
    before = stored(conn, "ia")
    site = Site("ia")
    site.edit(PAGE2, cut(4))
    missed = at(conn, store, site, 0).counts["reports_missed"]
    whole = Site("ia")
    got = at(conn, store, whole, 24)
    assert read_whole(whole) and got.counts["reports_back"] == missed
    assert stored(conn, "ia") == before
    at(conn, store, whole, 48)  # nothing waits, so nothing more is read whole
    assert len(whole.asked) == 2


def test_iowa_a_closed_assembly_is_read_until_nothing_waits(conn: Any, store: DirStore) -> None:
    load(conn, store, "ia")
    site = Site("ia")
    at(conn, store, site, 0)
    site.edit(PAGE2, cut(4))
    missed = at(conn, store, site, 0, CLOSED).counts["reports_missed"]
    assert missed and read_whole(site)
    at(conn, store, site, 19, CLOSED)
    assert not any("index=" in u for u in site.asked) and not gone(conn)
    got = at(conn, store, site, 24, CLOSED)
    assert read_whole(site) and got.counts["reports_removed"] == missed == gone(conn)
    at(conn, store, site, 48, CLOSED)
    assert not any("index=" in u for u in site.asked)


def test_iowa_a_row_held_back_is_not_asked_about_every_day(conn: Any, store: DirStore) -> None:
    load(conn, store, "ia")
    site = Site("ia")
    site.edit(PAGE2, cut(4))
    missed = at(conn, store, site, 0).counts["reports_missed"]
    site.edit(PAGE1, lambda b: b.replace(b"personID=28792", b"person=28792", 1))
    got = at(conn, store, site, 24)
    assert read_whole(site) and got.counts["reports_kept"] >= missed and not gone(conn)
    at(conn, store, site, 48)
    assert len(site.asked) == 2  # it had its second read, which could not tell
    site = Site("ia")
    site.edit(PAGE2, cut(4))
    got = at(conn, store, site, 0, datetime(2027, 4, 1, 23, tzinfo=UTC))
    assert read_whole(site) and got.counts["reports_removed"] == missed


def test_iowa_a_loss_a_person_accepts_goes_at_once(conn: Any, store: DirStore) -> None:
    load(conn, store, "ia")
    site = Site("ia")
    site.edit(PAGE2, cut(4))
    missed = at(conn, store, site, 0).counts["reports_missed"]
    got = at(conn, store, site, 1, allow_loss=True)
    assert read_whole(site) and got.counts["reports_removed"] == missed


def test_iowa_a_month_is_a_filing_of_its_own() -> None:
    assert not hasattr(IA, "filing")


@pytest.mark.parametrize("abbr", ["ia", "nc"])
@pytest.mark.parametrize("status", [401, 403, 429, 500])
def test_a_first_page_that_fails_is_asked_for_once(
    conn: Any, store: DirStore, abbr: str, status: int
) -> None:
    add_session(conn, STATES[abbr]().jurisdiction, "2019", "regular", date(2019, 1, 8))
    conn.commit()
    site = Site(abbr)
    site.status = {(iowa if abbr == "ia" else north_carolina).PAGE: status}
    got = run(conn, store, abbr, site)
    assert len(got.errors) > 2 and len(site.asked) == 1


@pytest.mark.parametrize("status", [401, 403, 429])
def test_a_refusal_ends_the_run(conn: Any, store: DirStore, status: int) -> None:
    add_session(conn, NC.jurisdiction, "2020", "regular", date(2020, 1, 8))
    conn.commit()
    site = Site("nc")
    offered = north_carolina.offered(site.pages[north_carolina.PAGE].decode())
    site.status = {offered[2020].url: status}
    got = run(conn, store, "nc", site)
    assert site.asked == [north_carolina.PAGE, offered[2020].url]
    assert len(got.errors) > 2 and stored(conn, "nc") == []


def test_a_scheduled_run_waits_as_long_for_its_turn_as_for_the_file_lock() -> None:
    assert live.patience({}) == live.WAIT
    assert live.patience({"KC_WAIT": "82800"}) == 82800


# --- North Carolina ---------------------------------------------------------------------------


def amounts(conn: Any) -> dict[tuple[str, str], tuple[Any, Any]]:
    return {
        (client, filer): (pay, spent)
        for client, filer, pay, spent in query(
            conn,
            "select client_name_raw, lobbyist_name, compensation, expenses"
            " from core.lobby_reports where jurisdiction_id = %s",
            NC.jurisdiction,
        )
    }


def test_north_carolina_amounts(conn: Any, store: DirStore) -> None:
    got = load(conn, store, "nc")
    found = amounts(conn)
    podiatric = next(k for k in found if "Podiatric" in k[0] and k[0] == k[1])[0]
    assert found[(podiatric, podiatric)] == (Decimal("33000.00"), Decimal("0.00"))
    # What a lobbyist's row states beside the principal's own is loaded under that principal.
    # Its expenses print as 0, which is a figure.
    assert found[(podiatric, "Clary, Debbie Ann")] == (Decimal("69608.00"), Decimal("0.00"))
    zero = [
        v for (client, filer), v in found.items() if client.startswith("#1") and client != filer
    ]
    assert zero and all(v == (None, None) for v in zero)
    # The state's figure is the file's Total, which here has no contracts to leave out.
    table = north_carolina.workbook(Site("nc").pages[Site("nc").url(SHEET)])
    total = one(
        conn,
        "select sum(coalesce(compensation, 0) + coalesce(expenses, 0)) from core.lobby_reports"
        " where jurisdiction_id = %s",
        NC.jurisdiction,
    )
    assert total == table.footer["Total"] - table.footer["Contracts"]
    assert got.counts["lobbyist_rows_with_amounts"] >= 2


def test_north_carolina_unchanged_and_changed(conn: Any, store: DirStore) -> None:
    load(conn, store, "nc")
    before = stored(conn, "nc")
    got = load(conn, store, "nc")
    assert got.counts["slices_unchanged"] >= 1
    assert got.counts["reports_added"] + got.counts["reports_changed"] == 0
    assert stored(conn, "nc") == before


def resheet(body: bytes, change: Callable[[bytes], bytes]) -> bytes:
    """The workbook with its shared strings changed."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(body)) as src, zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            dst.writestr(name, change(data) if name == "xl/sharedStrings.xml" else data)
    return out.getvalue()


@pytest.mark.parametrize(
    ("part", "change", "words"),
    [
        (SHEET, lambda b: b[: len(b) // 2], "workbook"),
        (SHEET, lambda b: b"<html><body>Page not found</body></html>", "workbook"),
        (SHEET, lambda b: resheet(b, lambda s: s.replace(b">EN<", b">Moved<")), "unknown columns"),
        (SHEET, lambda b: resheet(b, lambda s: s.replace(b">Total<", b"><")), "unknown columns"),
        (SHEET, lambda b: resheet(b, lambda s: s.replace(b">FB<", b"><")), "unknown columns"),
        (SHEET, lambda b: resheet(b, lambda s: s.replace(b">EN<", b">FB<")), "unknown columns"),
        (SHEET, lambda b: resheet(b, lambda s: s.replace(b"Term: 2025", b"Term: 2024")), "of 2024"),
        ("compilation_reports", lambda b: b"<html>Sorry</html>", "no principal compilation"),
    ],
)
def test_north_carolina_refuses(
    conn: Any, store: DirStore, part: str, change: Callable[[bytes], bytes], words: str
) -> None:
    load(conn, store, "nc")
    site = Site("nc")
    site.edit(part, change)
    refused(conn, store, "nc", site, words)


def without_row(row: int) -> Callable[[bytes], bytes]:
    """The workbook without one row, which states only zeros, so its totals still hold."""

    def change(body: bytes) -> bytes:
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(body)) as src, zipfile.ZipFile(out, "w") as dst:
            for name in src.namelist():
                data = src.read(name)
                if name == "xl/worksheets/sheet1.xml":
                    data, cut_out = re.subn(rb'<row r="%d".*?</row>' % row, b"", data, flags=re.S)
                    assert cut_out == 1
                dst.writestr(name, data)
        return out.getvalue()

    return change


def renamed(old: bytes, new: bytes) -> Callable[[bytes], bytes]:
    return lambda b: resheet(b, lambda s: s.replace(old, new))


def nc_at(conn: Any, store: DirStore, site: Site, hours: float) -> Any:
    now = QUARTER + timedelta(hours=hours)
    got = base.run_state(conn, site, store, NC, TODAY, now=now)
    assert not got.errors, got.errors
    return got


def live_names(conn: Any, principal: str) -> set[str]:
    return {r[0] for r in query(
        conn,
        "select lobbyist_name from core.lobby_reports where client_name_raw = %s"
        " and removed_at is null",
        principal,
    )}  # fmt: skip


def test_north_carolina_filing_is_a_principals_year(conn: Any, store: DirStore) -> None:
    assert NC.filing("nc:2025:p:0a1b-2") == NC.filing("nc:2025:l:0a1b-2:2c3d") == "nc:2025:0a1b-2"
    load(conn, store, "nc")
    names: dict[str, set[str]] = {}
    for key, client in query(conn, "select source_key, client_name_raw from core.lobby_reports"):
        names.setdefault(NC.filing(key), set()).add(client)
    # Each principal's rows together, its own and its lobbyists', and never another's.
    assert len(names) == 5 and all(len(n) == 1 for n in names.values())


AMUSEMENTS = "#1 Amusements, Inc."


def test_north_carolina_a_lobbyist_goes_after_the_second_read(conn: Any, store: DirStore) -> None:
    load(conn, store, "nc")
    before = stored(conn, "nc")
    site = Site("nc")
    site.edit(SHEET, without_row(10))
    got = nc_at(conn, store, site, 0)
    assert got.counts["reports_missed"] == 1 and stored(conn, "nc") == before
    kept = cursor(conn, "nc")
    nc_at(conn, store, site, 19)
    assert stored(conn, "nc") == before and cursor(conn, "nc") == kept
    got = nc_at(conn, store, site, 20)  # the same file is a second read
    assert got.counts["reports_removed"] == 1
    assert live_names(conn, AMUSEMENTS) == {AMUSEMENTS, "Hardister, Jonathan"}
    kept = stored(conn, "nc"), cursor(conn, "nc")
    nc_at(conn, store, site, 60)
    assert (stored(conn, "nc"), cursor(conn, "nc")) == kept


def test_north_carolina_a_lobbyist_that_is_back_stays(conn: Any, store: DirStore) -> None:
    load(conn, store, "nc")
    before = stored(conn, "nc")
    site = Site("nc")
    site.edit(SHEET, without_row(10))
    nc_at(conn, store, site, 0)
    assert nc_at(conn, store, Site("nc"), 24).counts["reports_back"] == 1
    assert nc_at(conn, store, site, 48).counts["reports_missed"] == 1
    assert stored(conn, "nc") == before


def test_north_carolina_an_amended_report_replaces_its_rows(conn: Any, store: DirStore) -> None:
    load(conn, store, "nc")
    site = Site("nc")
    # One principal's lobbyist is retyped, and another's is gone from the same file.
    site.edit(SHEET, renamed(b"Clary, Debbie Ann", b"Clary, Deborah Ann"))
    site.edit(SHEET, without_row(10))
    got = nc_at(conn, store, site, 0)
    assert got.counts["reports_added"] == got.counts["reports_removed"] == 1
    assert got.counts["reports_missed"] == 1  # the other principal's report was not amended
    podiatric = "North Carolina Podiatric Med Soc. d/b/a NC Foot and Ankle Soc., Inc."
    assert live_names(conn, podiatric) == {podiatric, "Clary, Deborah Ann"}
    assert "King, Sebastian" in live_names(conn, AMUSEMENTS)


def raise_footer(body: bytes) -> bytes:
    """The workbook with a principal's row raised and its totals row left as it was."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(body)) as src, zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            if name == "xl/worksheets/sheet1.xml":
                assert b"<v>33000</v>" in data
                data = data.replace(b"<v>33000</v>", b"<v>34000</v>", 2)  # its pay and its total
            dst.writestr(name, data)
    return out.getvalue()


def test_north_carolina_totals_that_do_not_add_up(conn: Any, store: DirStore) -> None:
    site = Site("nc")
    site.edit(SHEET, raise_footer)
    got = load(conn, store, "nc", site)  # never loaded: left unloaded, without failing
    assert got.counts["years_totals_wrong"] == 1 and stored(conn, "nc") == []
    again = load(conn, store, "nc", site)
    assert again.counts["slices_unchanged"] >= 1 and again.counts["years_totals_wrong"] == 0
    load(conn, store, "nc")
    refused(conn, store, "nc", site, "adds to")


def test_north_carolina_a_blank_amount_is_not_a_zero(conn: Any, store: DirStore) -> None:
    site = Site("nc")

    def blank(body: bytes) -> bytes:
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(body)) as src, zipfile.ZipFile(out, "w") as dst:
            for name in src.namelist():
                data = src.read(name)
                if name == "xl/worksheets/sheet1.xml":
                    # The principal's pay is left empty; $33,000 of expenses take its place.
                    data = re.sub(rb'(<c r="C13"[^>]*>)<v>0</v>', rb"\1<v>33000</v>", data)
                    data = re.sub(rb'(<c r="L13"[^>]*>)<v>33000</v>', rb"\1", data)
                dst.writestr(name, data)
        return out.getvalue()

    site.edit(SHEET, blank)
    load(conn, store, "nc", site)
    own = {k[0]: v for k, v in amounts(conn).items() if k[0] == k[1]}
    podiatric = next(k for k in own if "Podiatric" in k)
    assert own[podiatric] == (None, Decimal("33000.00"))
    # A 0 the file prints stays one.
    assert own["#1 Amusements, Inc."][1] == Decimal("0.00")


def test_north_carolina_one_file_is_one_year(conn: Any, store: DirStore) -> None:
    add_session(conn, NC.jurisdiction, "2017", "regular", date(2017, 1, 8))
    conn.commit()

    def links(*years: int) -> Callable[[bytes], bytes]:
        return lambda _: b"".join(
            f'<a href="/webfiles/documents/forms/lobbying/compilation_reports/{SHEET}">'
            f"{y} Principal Compilation Report (Excel)</a>".encode()
            for y in years
        )

    def years() -> list[Any]:
        return [r[0] for r in query(
            conn,
            "select distinct extract(year from period_start)::int from core.lobby_reports"
            " where jurisdiction_id = %s",
            NC.jurisdiction,
        )]  # fmt: skip

    site = Site("nc")
    site.edit("compilation_reports", links(2017, 2018))
    site.edit(SHEET, lambda b: resheet(b, lambda s: s.replace(b"Term: 2025", b"")))
    got = run(conn, store, "nc", site)
    assert [e["message"] for e in got.errors] and years() == [2017]
    assert "the one loaded for 2017" in got.errors[0]["message"]
    # In a later run too, when the first year's file is unchanged or no longer linked.
    for linked in ((2017, 2018), (2018,)):
        site.edit("compilation_reports", links(*linked))
        got = run(conn, store, "nc", site)
        assert "the one loaded for 2017" in got.errors[0]["message"] and years() == [2017]


def pdf_2023() -> bytes:
    return gzip.decompress((FIXTURES / "nc" / "pages_2023.pdf.gz").read_bytes())


def remade(change: Callable[[Any], None]) -> bytes:
    """The recorded pages with something drawn on them."""
    document = pdfium.PdfDocument(pdf_2023())
    change(document)
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def test_north_carolina_every_pdf_page_must_hold_the_table() -> None:
    pages = north_carolina._pages(pdf_2023())
    assert len(pages) == 3
    with pytest.raises(base.SourceError, match="page 2 holds no table"):
        north_carolina.printed([pages[0], [], pages[2]])
    with pytest.raises(base.SourceError, match="unknown columns"):
        north_carolina.printed([[p for p in page if p[2] != "FB"] for page in pages])
    with pytest.raises(base.SourceError, match="after the totals"):
        north_carolina.printed([*pages, [(50.0, 50.0, "Illustration")]])
    # One year's file ends in blank pages, which hold nothing that could be lost.
    assert north_carolina.printed([*pages, []]) == north_carolina.printed(pages)


def test_north_carolina_a_pdf_page_that_is_a_picture() -> None:
    def picture(document: Any) -> None:
        image = pdfium.PdfImage.new(document)
        image.set_bitmap(pdfium.PdfBitmap.new_native(8, 8, pdfium_c.FPDFBitmap_BGR))
        page = document[1]
        page.insert_obj(image)
        page.gen_content()

    with pytest.raises(base.SourceError, match="page 2 holds a picture"):
        north_carolina._pages(remade(picture))


@pytest.mark.parametrize(
    ("numbers", "whole"),
    [
        (["Page 1 of 3", "Page 2 of 3", "Page 3 of 3"], True),
        (["Page 1 of 4", "Page 2 of 4", "Page 4 of 4"], False),
        (["Page 1 of 3", "", "Page 3 of 3"], False),
    ],
)
def test_north_carolina_pdf_page_numbers(numbers: list[str], whole: bool) -> None:
    def number(document: Any) -> None:
        for page, words in zip(list(document), numbers, strict=True):
            if not words:
                continue
            obj = pdfium_c.FPDFPageObj_NewTextObj(document.raw, b"Helvetica", 8.0)
            text = (ctypes.c_ushort * (len(words) + 1))(*words.encode())
            assert pdfium_c.FPDFText_SetText(obj, text)
            page.insert_obj(pdfium.PdfObject(obj, pdf=document))
            page.gen_content()

    body = remade(number)
    if whole:
        assert north_carolina._pages(body) == north_carolina._pages(pdf_2023())
    else:
        with pytest.raises(base.SourceError, match="pages are missing"):
            north_carolina._pages(body)


def test_north_carolina_pdf(conn: Any) -> None:
    body = pdf_2023()
    table = north_carolina.printed(north_carolina._pages(body))
    assert table.year == 2023
    assert table.columns[-2:] == ["Compensation", "Total"]
    own = {x.principal: x.cells for x in table.lines if not x.lobbyist}
    at = table.columns.index("Compensation")
    assert own["1st Atlantic Surety Company"][at] == Decimal("35194.50")
    # A row whose figures print above its name is its principal's, not the totals.
    assert own["Aurora Technology, Inc. (ATi)"][at] == Decimal("60000.00")
    assert all(x.principal and "$" not in x.principal for x in table.lines)
    # Three pages of the whole report do not add up to its totals.
    with pytest.raises(north_carolina.TotalsError):
        north_carolina.checked(table, True)


# --- the rollup --------------------------------------------------------------------------------


def test_rollup_totals_each_state_alone(conn: Any, store: DirStore) -> None:
    load(conn, store, "ia")
    rollups.register(conn, IA.jurisdiction, IA.source)
    conn.commit()
    rollups.refresh(conn, place=IA.jurisdiction)

    def places(jurisdiction: str) -> list[list[Any]]:
        return query(
            conn,
            "select period_start::text, reports, spend, reports_no_amount"
            " from core.lobby_jurisdiction_periods where jurisdiction_id = %s order by 1",
            jurisdiction,
        )

    iowa_before = places(IA.jurisdiction)
    assert iowa_before and all(r[2] is None for r in iowa_before)  # no amounts
    load(conn, store, "nc")
    rollups.register(conn, NC.jurisdiction, NC.source)
    conn.commit()
    rollups.refresh(conn, place=NC.jurisdiction)
    assert places(IA.jurisdiction) == iowa_before
    spent = one(
        conn,
        "select sum(spend) from core.lobby_jurisdiction_periods where jurisdiction_id = %s",
        NC.jurisdiction,
    )
    assert spent == one(
        conn,
        "select sum(coalesce(compensation, 0) + coalesce(expenses, 0)) from core.lobby_reports"
        " where jurisdiction_id = %s",
        NC.jurisdiction,
    )
