"""The fourth batch of state governor executive order adapters (K-571, decision 0609).

Parser tests replay the recorded list and PDF fixtures; no test calls a source (AGENTS.md rule
14). The pipeline tests run as kestrel_normalizer inside one transaction that is rolled back, and
check that each list loads through the normalizer, that a second run with no change writes
nothing (rule 4), and that a changed row moves only that order's changed_at. Each state also has
a before-and-after list pair for change detection. North Dakota is not here: decision 0609 leaves
it out because its list prints no date.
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
from kestrel_ingest.orders import sc, sources, ut, vt, wv
from kestrel_ingest.orders.__main__ import (
    SC,
    UT,
    VT,
    WV,
    load_sc,
    load_ut,
    load_vt,
    load_wv,
)

FIXTURES = Path(__file__).parent / "fixtures" / "orders"
MANIFEST: dict[str, str] = json.loads((FIXTURES / "manifest.json").read_text())


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


STATES: dict[str, tuple[str, str, Any, str]] = {
    "sc": (SC, sources.SC_ADAPTER, load_sc, sources.SC_LIST),
    "ut": (UT, sources.UT_ADAPTER, load_ut, sources.UT_LIST),
    "vt": (VT, sources.VT_ADAPTER, load_vt, sources.VT_LIST),
    "wv": (WV, sources.WV_ADAPTER, load_wv, sources.WV_LIST),
}
CHANGED = {"sc": "2026-30", "ut": "2026-01", "vt": "04-26", "wv": "1-25"}
PAGES = {"sc": 1, "ut": 1, "vt": 2, "wv": 1}
ADDED = {"sc": 393, "ut": 23, "vt": 13, "wv": 10}


# --- parsers ---------------------------------------------------------------------------------


def test_south_carolina_list_parses_rows_and_skips_undated() -> None:
    page = sc.parse_list(fixture("sc/list.html"), sources.SC_LIST)
    assert page.errors == []
    assert len(page.orders) == 393
    assert page.skipped == {"no_date": 60}
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("2026-30", date(2026, 12, 2))
    assert first.title == "Rescinding Executive Orders 2013-04 and 2016-24"
    assert first.source_url == (
        "https://governor.sc.gov/sites/governor/files/Documents/"
        "2026-12-02%20FILED%20Executive%20Order%20No.%202026-30.pdf"
    )
    assert first.text_url == first.source_url
    assert first.status == "in_effect" and first.order_type == "executive_order"
    second = page.orders[1]
    assert (second.number, second.signed_on) == ("2026-29", date(2026, 12, 2))
    assert second.title == "Appointing Marion County Coroner"
    assert page.next_url is None


def test_south_carolina_pdf_is_a_scan() -> None:
    assert sc.parse_pdf(fixture("sc/order-2026-30.pdf")) is None


def test_utah_list_parses_numbered_rows_and_skips_the_rest() -> None:
    page = ut.parse_list(fixture("ut/list.html"), sources.UT_LIST)
    assert page.errors == []
    assert len(page.orders) == 23
    # Five 2026 rows and all fifteen 2021 rows print no number; the 2022 orders are
    # mislabelled 2023 and repeat the 2023 numbers.
    assert page.skipped == {"no_number": 20, "duplicate_number": 7}
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("2026-01", date(2026, 5, 15))
    assert first.title == ("Declaring a State of Emergency in Certain Counties Due to Crop Loss")
    assert first.source_url == (
        "https://governor.utah.gov/wp-content/uploads/EO-2026.05.15-Crop-Emergency-Declaration.pdf"
    )
    assert first.text_url == first.source_url
    assert first.status == "in_effect" and first.order_type == "executive_order"
    second = page.orders[1]
    assert (second.number, second.signed_on) == ("2026-07", date(2026, 9, 21))
    assert second.title == "Establishing the Recovery Utah Initiative"
    # A date with no year takes its section's year; a one-digit sequence is zero-padded.
    older = next(o for o in page.orders if o.number == "2025-06")
    assert older.signed_on == date(2025, 5, 28)
    # A title that ends in ".pdf" on the page loses the suffix.
    pdf_titled = next(o for o in page.orders if o.number == "2024-01")
    assert pdf_titled.title == "Declaring a State of Emergency Due to Flooding"
    assert page.next_url is None


def test_utah_pdf_text() -> None:
    text = ut.parse_pdf(fixture("ut/order-2026-01.pdf"))
    assert text is not None
    assert text.startswith("EXECUTIVE ORDER 2026-01")
    assert "Declaring a State of Emergency" in text


def test_vermont_list_parses_cards_and_titles_from_the_slug() -> None:
    page = vt.parse_list(fixture("vt/list.html"), sources.VT_LIST)
    assert page.errors == []
    assert page.skipped == {}
    assert len(page.orders) == 10
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("06-26", date(2026, 7, 23))
    assert first.title == ("Local media considerations state marketing and advertising purchasing")
    assert first.source_url == (
        "https://governor.vermont.gov/document/"
        "eo-06-26-local-media-considerations-state-marketing-and-advertising-purchasing"
    )
    assert first.text_url is None
    assert first.status == "in_effect" and first.order_type == "executive_order"
    second = page.orders[1]
    assert (second.number, second.signed_on) == ("05-26", date(2026, 7, 8))
    assert second.title == "EXECUTIVE ORDER NO. 05-26"
    with_title = next(o for o in page.orders if o.number == "04-26")
    assert with_title.title == "Establishing the Vermont AI Economic Taskforce"
    assert page.next_url == "https://governor.vermont.gov/document-types/executive-orders?page=1"


def test_vermont_second_page_parses_cards_and_skips_a_news_item() -> None:
    page = vt.parse_list(fixture("vt/list-1.html"), sources.vt_list_url(1))
    assert page.errors == []
    assert len(page.orders) == 3
    # One news item has no number; six more documents repeat the "03-23" order number.
    assert page.skipped == {"no_number": 1, "duplicate_number": 6}
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("02-25", date(2025, 1, 24))
    assert first.title.startswith("Transfer of Property in Waterbury")
    assert page.next_url == "https://governor.vermont.gov/document-types/executive-orders?page=2"


def test_west_virginia_list_parses_paragraphs() -> None:
    page = wv.parse_list(fixture("wv/list.html"), sources.WV_LIST)
    assert page.errors == []
    assert page.skipped == {}
    assert len(page.orders) == 10
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("1-25", date(2025, 1, 14))
    assert first.title == "Establishing an economic Backyard Brawl"
    assert first.source_url == (
        "https://apps.sos.wv.gov/adlaw/executivejournal/readpdf.aspx?DocID=97519"
    )
    assert first.text_url == first.source_url
    assert first.status == "in_effect" and first.order_type == "executive_order"
    second = page.orders[1]
    assert (second.number, second.signed_on) == ("2-25", date(2025, 1, 14))
    assert second.title == "Setting School choice as a priority of the administration"
    assert page.next_url is None


def test_west_virginia_pdf_is_a_scan() -> None:
    assert wv.parse_pdf(fixture("wv/order-1-25.pdf")) is None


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
    jurisdiction_id, adapter, load, url = STATES[code]
    get = Replay(conn, tmp, adapter, override)
    run = get.run = Run(conn, adapter, "live", jurisdiction_id, commit_every=None)
    load(conn, run, get, text_limit=0)
    run.finish()
    assert run.errors == []
    return run


def count(conn: Any, sql: str, *args: Any) -> int:
    cur = conn.cursor()
    cur.execute(sql, args)
    return int(cur.fetchone()[0])


def clear(conn: Any) -> None:
    conn.cursor().execute(
        "delete from core.executive_orders where jurisdiction_id in (%s, %s, %s, %s)",
        (SC, UT, VT, WV),
    )


def table(conn: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(
        "select o.* from core.executive_orders o"
        " where o.jurisdiction_id in (%s, %s, %s, %s)"
        " order by o.jurisdiction_id, o.number",
        (SC, UT, VT, WV),
    )
    return [tuple(r) for r in cur.fetchall()]


def test_the_four_state_lists_load_through_the_pipeline(conn: Any, tmp_path: Path) -> None:
    clear(conn)
    events = count(conn, "select count(*) from core.bill_events")
    runs = {code: run_state(conn, tmp_path, code) for code in STATES}
    for code, added in ADDED.items():
        assert runs[code].counts["added"] == added
        assert runs[code].counts["listed"] == added
    assert (
        count(
            conn,
            "select count(*) from core.executive_orders"
            " where order_type = 'executive_order'"
            " and jurisdiction_id in (%s, %s, %s, %s)",
            SC,
            UT,
            VT,
            WV,
        )
        == 439
    )
    for code, run in runs.items():
        # One list payload per page, stored before parsing (rule 3), and no text was read.
        assert (
            count(conn, "select count(*) from ingest.raw_objects where run_id = %s", run.id)
            == PAGES[code]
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
    jurisdiction_id, _adapter, _load, url = STATES[code]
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
    run = run_state(conn, tmp_path, code, override={url: f"{code}/list-after.html"})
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
