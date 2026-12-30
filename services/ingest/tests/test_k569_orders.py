"""The Connecticut and Hawaii governor executive order adapters (K-569, decision 0607).

Parser tests replay the recorded lists and PDF fixtures; no test calls a source (AGENTS.md rule
14). The pipeline tests run as kestrel_normalizer inside one transaction that is rolled back, and
check that each list loads through the normalizer, that a second run with no change writes
nothing (rule 4), and that a changed row moves only that order's changed_at. Each state also has
a before-and-after list pair for change detection.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore, RawObject, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.orders import ct, hi, sources
from kestrel_ingest.orders.__main__ import CT, HI, load_ct, load_hi

FIXTURES = Path(__file__).parent / "fixtures" / "orders"
MANIFEST: dict[str, str] = json.loads((FIXTURES / "manifest.json").read_text())


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


# (jurisdiction, adapter, loader, the pages after the first that the replay has).
STATES: dict[str, tuple[str, str, Any, list[int]]] = {
    "ct": (CT, sources.CT_ADAPTER, load_ct, list(range(2, 24))),
    "hi": (HI, sources.HI_ADAPTER, load_hi, [2, 3]),
}
CHANGED = {"ct": "26-3", "hi": "26-02"}


# --- parsers ---------------------------------------------------------------------------------


def test_connecticut_list_parses_rows_and_the_pager() -> None:
    page = ct.parse_list(fixture("ct/list-1.html"), sources.ct_list_url(1))
    assert page.errors == []
    assert len(page.orders) == 10
    assert page.last_page == 23
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("26-3", date(2026, 4, 16))
    assert first.title == (
        "Establishes the Governor's Blue-Ribbon Commission on K-12 Education Funding and"
        " Accountability"
    )
    assert first.status == "in_effect" and first.order_type == "executive_order"
    assert first.text_url.startswith(
        "https://portal.ct.gov/governor/-/media/office-of-the-governor/executive-orders/"
        "lamont-executive-orders/executive-order-no-26-3.pdf?rev="
    )
    second = page.orders[1]
    assert (second.number, second.signed_on) == ("26-2", date(2026, 4, 2))


def test_connecticut_prefixes_an_old_governors_restarted_number() -> None:
    # Each administration restarted at 1, so the key needs the surname (decision 0607).
    page = ct.parse_list(fixture("ct/list-22.html"), sources.ct_list_url(22))
    rell = next(o for o in page.orders if o.number == "Rell-14")
    assert rell.signed_on == date(2006, 4, 17)
    assert rell.title == "Governor M. Jodi Rell - Executive Order No. 14"
    lamont = next(
        o
        for o in ct.parse_list(fixture("ct/list-2.html"), sources.ct_list_url(2)).orders
        if o.number == "14"
    )
    assert lamont.signed_on == date(2021, 9, 27)


def test_connecticut_whole_history_has_no_duplicate_numbers() -> None:
    numbers: list[str] = []
    for page in range(1, 24):
        listing = ct.parse_list(fixture(f"ct/list-{page}.html"), sources.ct_list_url(page))
        assert listing.errors == []
        numbers += [o.number for o in listing.orders]
    assert len(numbers) == 230
    assert len(set(numbers)) == 230


def test_connecticut_pdf_text() -> None:
    text = ct.parse_pdf(fixture("ct/order-26-3.pdf"))
    assert text is not None
    assert text.startswith("STATE OF CONNECTICUT")
    assert "ORDER NO. 26-3" in text
    assert "Dated at Hartford" in text


def test_hawaii_list_parses_rows_and_the_pager() -> None:
    page = hi.parse_list(fixture("hi/list-1.html"), sources.hi_list_url(1))
    assert page.errors == []
    assert len(page.orders) == 10
    assert page.last_page == 3
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("26-02", date(2026, 6, 12))
    assert first.title == "Clarifying Renewable Energy Technology System Credits in Tax Year 2026"
    assert first.status == "in_effect" and first.order_type == "executive_order"
    assert first.text_url == (
        "https://governor.hawaii.gov/wp-content/uploads/2026/06/2606058_EXECUTIVE-ORDER-26-02-"
        "Clarifying-Renewable-Energy-Technology-System-Credits-in-Tax-Year-2026-Scanned-Final.pdf"
    )
    second = page.orders[1]
    assert (second.number, second.signed_on) == ("26-01", date(2026, 5, 27))
    # The early order's number is only in its PDF file name.
    early = next(o for o in page.orders if o.number == "25-01")
    assert early.signed_on == date(2025, 1, 28)
    assert early.title.startswith("EXECUTIVE ORDER TO PROMOTE AND EXPEDITE RENEWABLE ENERGY")
    assert all("#" not in (o.text_url or "") for o in page.orders)


def test_hawaii_skips_the_news_release_and_keeps_the_land_orders() -> None:
    page = hi.parse_list(fixture("hi/list-2.html"), sources.hi_list_url(2))
    assert page.errors == []
    assert page.skipped == {"no_number": 1}
    assert len(page.orders) == 9
    land = next(o for o in page.orders if o.number == "4695")
    assert land.title == "Land Executive Order 4695"
    assert land.signed_on == date(2023, 9, 6)
    last = hi.parse_list(fixture("hi/list-3.html"), sources.hi_list_url(3))
    assert sorted(o.number for o in last.orders) == ["4688", "4689", "4690"]


def test_hawaii_pdf_text() -> None:
    text = hi.parse_pdf(fixture("hi/order-24-06.pdf"))
    assert text is not None
    assert text.startswith("EXECUTIVE ORDER NO. 24-06")
    assert "Medical Cannabis Primary Caregivers" in text


# --- the pipeline against the database -------------------------------------------------------


@pytest.fixture
def conn() -> Iterator[Any]:
    c = pg8000.dbapi.connect(
        host=os.environ.get("KESTREL_DB_HOST", "localhost"),
        database=os.environ.get("KESTREL_DB_NAME", "kestrel"),
        user="kestrel_normalizer",
        password="kestrel_normalizer",
    )
    try:
        yield c
    finally:
        c.rollback()
        c.close()


class Replay:
    """A getter that answers from the recorded files, storing each payload first (rule 3).
    `override` swaps a file for a URL (the change-detection "after" page)."""

    def __init__(self, conn: Any, tmp: Path, adapter: str, override: dict[str, str] | None = None):
        self.conn = conn
        self.store = DirStore(tmp)
        self.adapter = adapter
        self.files = {url: name for name, url in MANIFEST.items()}
        for url, name in (override or {}).items():
            self.files[url] = name
        self.run: Run | None = None

    def __call__(self, url: str) -> RawObject | None:
        assert self.run is not None
        name = self.files.get(url)
        if name is None:
            return None
        return record_raw(self.conn, self.store, self.run.id, self.adapter, url, fixture(name))


def run_state(conn: Any, tmp: Path, code: str, override: dict[str, str] | None = None) -> Run:
    jurisdiction_id, adapter, load, pages = STATES[code]
    get = Replay(conn, tmp, adapter, override)
    run = get.run = Run(conn, adapter, "live", jurisdiction_id, commit_every=None)
    load(conn, run, get, text_limit=0, pages=pages)
    run.finish()
    assert run.errors == []
    return run


def count(conn: Any, sql: str, *args: Any) -> int:
    cur = conn.cursor()
    cur.execute(sql, args)
    return int(cur.fetchone()[0])


def clear(conn: Any) -> None:
    conn.cursor().execute(
        "delete from core.executive_orders where jurisdiction_id in (%s, %s)",
        (CT, HI),
    )


def table(conn: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(
        "select o.* from core.executive_orders o"
        " where o.jurisdiction_id in (%s, %s) order by o.jurisdiction_id, o.number",
        (CT, HI),
    )
    return [tuple(r) for r in cur.fetchall()]


def test_the_two_state_lists_load_through_the_pipeline(conn: Any, tmp_path: Path) -> None:
    clear(conn)
    events = count(conn, "select count(*) from core.bill_events")
    runs = {code: run_state(conn, tmp_path, code) for code in STATES}
    assert runs["ct"].counts["added"] == 230 and runs["ct"].counts["listed"] == 230
    assert runs["hi"].counts["added"] == 22 and runs["hi"].counts["listed"] == 22
    assert runs["hi"].counts["skipped_no_number"] == 1
    assert (
        count(
            conn,
            "select count(*) from core.executive_orders"
            " where jurisdiction_id in (%s, %s) and order_type = 'executive_order'",
            CT,
            HI,
        )
        == 252
    )
    for code, run in runs.items():
        # Every list page was stored before parsing, and no text was read.
        pages = 23 if code == "ct" else 3
        assert (
            count(conn, "select count(*) from ingest.raw_objects where run_id = %s", run.id)
            == pages
        )
        assert not any(k.startswith("text_") for k in run.counts)
    assert count(conn, "select count(*) from core.bill_events") == events


def test_a_second_run_with_no_change_writes_nothing(conn: Any, tmp_path: Path) -> None:
    clear(conn)
    for code in STATES:
        run_state(conn, tmp_path, code)
    before = table(conn)
    for code in STATES:
        run = run_state(conn, tmp_path, code)
        assert run.counts["added"] == 0 and run.counts["changed"] == 0
        assert run.counts["unchanged"] == run.counts["listed"]
    assert table(conn) == before


@pytest.mark.parametrize("code", list(STATES))
def test_a_changed_row_moves_only_that_order(conn: Any, tmp_path: Path, code: str) -> None:
    clear(conn)
    run_state(conn, tmp_path, code)
    jurisdiction_id, _adapter, _load, _pages = STATES[code]
    cur = conn.cursor()
    cur.execute(
        "select number, changed_at, content_hash, title from core.executive_orders"
        " where jurisdiction_id = %s",
        (jurisdiction_id,),
    )
    before = {r[0]: r for r in cur.fetchall()}
    # Make the stored rows look older, so a move of changed_at shows inside one transaction.
    cur.execute(
        "update core.executive_orders set changed_at = changed_at - interval '1 day'"
        " where jurisdiction_id = %s",
        (jurisdiction_id,),
    )
    first_url = sources.ct_list_url(1) if code == "ct" else sources.hi_list_url(1)
    run = run_state(conn, tmp_path, code, override={first_url: f"{code}/list-1-after.html"})
    assert run.counts["changed"] == 1 and run.counts["added"] == 0
    cur.execute(
        "select number, changed_at, content_hash, title,"
        " changed_at > now() - interval '1 hour' from core.executive_orders"
        " where jurisdiction_id = %s",
        (jurisdiction_id,),
    )
    after = {r[0]: r for r in cur.fetchall()}
    moved = {n for n, r in after.items() if r[4]}
    assert moved == {CHANGED[code]}
    assert after[CHANGED[code]][3] != before[CHANGED[code]][3]
    assert bytes(after[CHANGED[code]][2]) != bytes(before[CHANGED[code]][2])
