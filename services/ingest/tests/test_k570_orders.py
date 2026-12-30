"""The five state governor executive order adapters of K-570 (decision 0608).

Parser tests replay the recorded lists, detail page, DOCX, and PDFs; no test calls a source
(AGENTS.md rule 14). The pipeline tests run as kestrel_normalizer inside one transaction that is
rolled back, and check that each list loads through the normalizer, that a second run with no
change writes nothing (rule 4), and that a changed row moves only that order's changed_at.

Iowa and Maryland print the signed date on the list. Louisiana, Nevada, and New Mexico do not, so
their loader reads the order's own document once for the date and its text; a stored order reuses
its date, and a document that is a scan with no date is skipped as `no_date`.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from datetime import date
from functools import partial
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore, RawObject, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.orders import ia, la, md, nm, nv, sources
from kestrel_ingest.orders.__main__ import (
    IA,
    LA,
    MD,
    NM,
    NV,
    load_ia,
    load_la,
    load_md,
    load_nm,
    load_nv,
)

FIXTURES = Path(__file__).parent / "fixtures" / "orders"
MANIFEST: dict[str, str] = json.loads((FIXTURES / "manifest.json").read_text())


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


# --- parsers ---------------------------------------------------------------------------------


def test_iowa_list_parses_rows_and_skips_undated() -> None:
    page = ia.parse_list(fixture("ia/list.html"), sources.IA_LIST)
    assert page.errors == []
    assert len(page.orders) == 17
    assert page.skipped == {"no_date": 3}
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("1", date(2018, 1, 29))
    assert first.title == (
        "Governor Reynolds established the Iowa Clearinghouse for Work-based Learning"
    )
    assert first.status == "in_effect" and first.order_type == "executive_order"
    assert first.text_url == "https://www.legis.iowa.gov/docs/publications/EO/966163.pdf"
    second = page.orders[1]
    assert (second.number, second.signed_on) == ("2", date(2018, 4, 23))
    assert second.title == "Governor Reynolds created the Children’s Mental Health Board"
    assert page.orders[-1].number == "17"
    # The three newest entries print no date; they are skipped, not failed.
    assert {o.number for o in page.orders}.isdisjoint({"18", "19", "20"})


def test_iowa_pdf_text() -> None:
    text = ia.parse_text(fixture("ia/order-05.pdf"))
    assert text is not None
    assert text.startswith("EXECUTIVE ORDER NUMBER FIVE")
    assert "biodicsel production" in text


def test_louisiana_list_parses_rows_and_the_docx_gives_the_date() -> None:
    page = la.parse_list(fixture("la/list.html"), sources.LA_LIST)
    assert page.errors == [] and page.skipped == {}
    assert len(page.rows) == 116
    first = page.rows[0]
    assert first.number == "26-001"
    assert first.title == "Amendment to Fiscal Responsibility Program"
    assert first.text_url == (
        "https://doa.la.gov/media/doyifef2/jml-26-001-fiscal-responsibility-copy-amendment.docx"
    )
    second = page.rows[1]
    assert second.number == "26-002"
    assert second.title.startswith("Flags at Half-Staff")
    text = la.parse_text(fixture("la/order-26-001.docx"))
    assert text is not None and text.startswith("EXECUTIVE DEPARTMENT")
    assert la.parse_date(text) == date(2026, 1, 7)


def test_maryland_list_parses_rows_and_pages() -> None:
    page = md.parse_list(fixture("md/list.html"), sources.MD_LIST)
    assert page.errors == [] and page.skipped == {}
    assert len(page.orders) == 50
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("01.01.2026.22", date(2026, 11, 12))
    assert first.title == (
        "Renewal of Executive Order 01.01.2026.19 - Declaration of a State of Emergency"
    )
    assert first.text_url == "https://governor.maryland.gov/media/1148"
    second = page.orders[1]
    assert (second.number, second.signed_on) == ("01.01.2026.21", date(2026, 10, 21))
    assert second.title == "Maryland Maritime Task Force Accessible"
    assert page.next_url == (
        "https://governor.maryland.gov/official-actions/executive-orders?"
        "instance_overrides_key=ubJ-KhkMCekJ52idoWFmkiABF9LKdNUoyIZLxaFrlw8&page=1"
    )
    second_page = md.parse_list(fixture("md/list-1.html"), MANIFEST["md/list-1.html"])
    assert len(second_page.orders) == 47
    assert second_page.skipped == {"no_number": 3}
    last_page = md.parse_list(fixture("md/list-2.html"), MANIFEST["md/list-2.html"])
    assert len(last_page.orders) == 18
    assert last_page.next_url is None


def test_maryland_pdf_text() -> None:
    from kestrel_ingest.orders.pdf import parse_pdf

    text = parse_pdf(fixture("md/order-1148.pdf"))
    assert text is not None
    assert text.startswith("EXECUTIVE ORDER")
    assert "01.01.2026.22" in text


def test_nevada_list_parses_rows_and_years() -> None:
    page = nv.parse_list(fixture("nv/list-2026.html"), sources.nv_list(2026))
    assert page.errors == [] and page.skipped == {}
    assert len(page.rows) == 5
    first = page.rows[0]
    assert first.number == "2026-005"
    assert first.title == (
        "Order Establishing the Nevada Standard for Responsible Data Center Development"
    )
    assert first.text_url == (
        "https://www.gov.nv.gov/executive-actions/executive-orders/2026-executive-orders/"
        "eo-2026-005/"
    )
    second = page.rows[1]
    assert second.number == "2026-004"
    assert second.title.startswith("Order Directing the Nevada Housing Division")
    assert page.next_url == (
        "https://www.gov.nv.gov/executive-actions/executive-orders/2025-executive-orders/"
    )
    older = nv.parse_list(fixture("nv/list-2025.html"), MANIFEST["nv/list-2025.html"])
    assert len(older.rows) == 3
    assert older.next_url == (
        "https://www.gov.nv.gov/executive-actions/executive-orders/2024-executive-orders/"
    )


def test_nevada_detail_page_gives_the_date_and_text() -> None:
    text = nv.parse_text(fixture("nv/detail-2026-005.html"))
    assert text is not None
    assert text.startswith("EXECUTIVE ORDER 2026-005")
    assert nv.parse_date(text) == date(2026, 9, 17)


def test_new_mexico_list_parses_rows_and_the_archive() -> None:
    page = nm.parse_list(fixture("nm/list.html"), sources.NM_LIST)
    assert page.errors == [] and page.skipped == {}
    assert len(page.rows) == 577
    first = page.rows[0]
    assert first.number == "2026-160"
    assert first.title.startswith("DECLARING AN EMERGENCY DUE TO THE NEW WORLD SCREWWORM")
    assert first.text_url == (
        "https://www.governor.state.nm.us/assets/executive-orders/2026/executive-order-2026-160.pdf"
    )
    assert page.next_url == (
        "https://www.governor.state.nm.us/about-the-governor/executive-orders/"
        "executive-orders-archive/"
    )
    archive_url = MANIFEST["nm/archive.html"]
    archive = nm.parse_list(fixture("nm/archive.html"), archive_url)
    assert len(archive.rows) == 720
    assert archive.rows[0].number == "2024-221"
    assert archive.next_url is None


def test_new_mexico_pdf_gives_the_date_and_a_scan_does_not() -> None:
    text = nm.parse_pdf(fixture("nm/order-2026-050.pdf"))
    assert text is not None
    assert nm.parse_date(text) == date(2026, 6, 29)
    scan = nm.parse_pdf(fixture("nm/order-2025-001.pdf"))
    assert scan is None
    assert nm.parse_date(scan) is None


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


def run_detail(
    conn: Any,
    tmp: Path,
    code: str,
    override: dict[str, str] | None = None,
    **kwargs: Any,
) -> Run:
    jurisdiction_id, adapter, load, _url = DETAIL_STATES[code]
    get = Replay(conn, tmp, adapter, override)
    run = get.run = Run(conn, adapter, "live", jurisdiction_id, commit_every=None)
    load(conn, run, get, text_limit=0, **kwargs)
    run.finish()
    assert run.errors == []
    return run


STATES: dict[str, tuple[str, str, Any, str]] = {
    "ia": (IA, sources.IA_ADAPTER, load_ia, sources.IA_LIST),
    "md": (MD, sources.MD_ADAPTER, load_md, sources.MD_LIST),
}
DETAIL_STATES: dict[str, tuple[str, str, Any, str]] = {
    "la": (LA, sources.LA_ADAPTER, load_la, sources.LA_LIST),
    "nv": (NV, sources.NV_ADAPTER, partial(load_nv, today=date(2026, 6, 1)), sources.nv_list(2026)),
    "nm": (NM, sources.NM_ADAPTER, load_nm, sources.NM_LIST),
}
CHANGED = {"ia": "12", "md": "01.01.2026.22"}
DETAIL_CHANGED = {"la": "26-001", "nv": "2026-005", "nm": "2026-050"}
DETAIL_KWARGS: dict[str, dict[str, Any]] = {
    "la": {"limit": 1},
    "nv": {"limit": 1},
    "nm": {"first_number": "2026-050", "limit": 1},
}


def count(conn: Any, sql: str, *args: Any) -> int:
    cur = conn.cursor()
    cur.execute(sql, args)
    return int(cur.fetchone()[0])


def clear(conn: Any) -> None:
    conn.cursor().execute(
        "delete from core.executive_orders where jurisdiction_id in (%s, %s, %s, %s, %s)",
        (IA, LA, MD, NV, NM),
    )


def table(conn: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(
        "select o.* from core.executive_orders o"
        " where o.jurisdiction_id in (%s, %s, %s, %s, %s)"
        " order by o.jurisdiction_id, o.number",
        (IA, LA, MD, NV, NM),
    )
    return [tuple(r) for r in cur.fetchall()]


def test_the_five_state_lists_load_through_the_pipeline(conn: Any, tmp_path: Path) -> None:
    clear(conn)
    events = count(conn, "select count(*) from core.bill_events")
    ia_run = run_state(conn, tmp_path, "ia")
    md_run = run_state(conn, tmp_path, "md")
    assert ia_run.counts["added"] == 17 and ia_run.counts["listed"] == 17
    assert ia_run.counts["skipped_no_date"] == 3
    assert md_run.counts["added"] == 110 and md_run.counts["listed"] == 110
    assert md_run.counts["skipped_duplicate"] == 5
    assert md_run.counts["skipped_no_number"] == 3
    for code in DETAIL_STATES:
        run = run_detail(conn, tmp_path, code, **DETAIL_KWARGS[code])
        assert run.counts["added"] == 1 and run.counts["listed"] == 1
        assert run.counts["text_changed"] == 1
        # The list payload and the order's document, stored before parsing (rule 3).
        assert count(conn, "select count(*) from ingest.raw_objects where run_id = %s", run.id) == 2
    # Iowa and Maryland each stored only their list payloads, with no text read.
    assert count(conn, "select count(*) from ingest.raw_objects where run_id = %s", ia_run.id) == 1
    assert count(conn, "select count(*) from ingest.raw_objects where run_id = %s", md_run.id) == 3
    # Orders are not bill events (decision 0071).
    assert count(conn, "select count(*) from core.bill_events") == events


def test_a_second_run_with_no_change_writes_nothing(conn: Any, tmp_path: Path) -> None:
    clear(conn)
    for code in STATES:
        run_state(conn, tmp_path, code)
    for code in DETAIL_STATES:
        run_detail(conn, tmp_path, code, **DETAIL_KWARGS[code])
    before = table(conn)
    for code in STATES:
        run = run_state(conn, tmp_path, code)
        assert run.counts["added"] == 0 and run.counts["changed"] == 0
        assert run.counts["unchanged"] == run.counts["listed"]
    for code in DETAIL_STATES:
        run = run_detail(conn, tmp_path, code, **DETAIL_KWARGS[code])
        assert run.counts["added"] == 0 and run.counts["changed"] == 0
        assert run.counts["unchanged"] == 1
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


@pytest.mark.parametrize("code", list(DETAIL_STATES))
def test_a_changed_detail_row_moves_only_that_order(conn: Any, tmp_path: Path, code: str) -> None:
    clear(conn)
    run_detail(conn, tmp_path, code, **DETAIL_KWARGS[code])
    jurisdiction_id, _adapter, _load, url = DETAIL_STATES[code]
    cur = conn.cursor()
    cur.execute(
        "select number, changed_at, content_hash, title from core.executive_orders"
        " where jurisdiction_id = %s",
        (jurisdiction_id,),
    )
    before = {r[0]: r for r in cur.fetchall()}
    cur.execute(
        "update core.executive_orders set changed_at = changed_at - interval '1 day'"
        " where jurisdiction_id = %s",
        (jurisdiction_id,),
    )
    run = run_detail(
        conn,
        tmp_path,
        code,
        override={url: f"{code}/list-after.html"},
        **DETAIL_KWARGS[code],
    )
    assert run.counts["changed"] == 1 and run.counts["added"] == 0
    cur.execute(
        "select number, changed_at, content_hash, title,"
        " changed_at > now() - interval '1 hour' from core.executive_orders"
        " where jurisdiction_id = %s",
        (jurisdiction_id,),
    )
    after = {r[0]: r for r in cur.fetchall()}
    moved = {n for n, r in after.items() if r[4]}
    assert moved == {DETAIL_CHANGED[code]}
    assert after[DETAIL_CHANGED[code]][3] != before[DETAIL_CHANGED[code]][3]
    assert bytes(after[DETAIL_CHANGED[code]][2]) != bytes(before[DETAIL_CHANGED[code]][2])


def test_a_new_mexico_scan_with_no_date_is_skipped(conn: Any, tmp_path: Path) -> None:
    clear(conn)
    run = run_detail(conn, tmp_path, "nm", first_number="2025-001", limit=1)
    assert run.counts["added"] == 0 and run.counts["listed"] == 1
    assert run.counts["skipped_no_date"] == 1
    assert (
        count(
            conn,
            "select count(*) from core.executive_orders where jurisdiction_id = %s",
            NM,
        )
        == 0
    )


def test_year_pages_follow_the_calendar() -> None:
    """K-685: Nevada and Georgia list orders by year; the year is never fixed."""
    assert sources.list_years(date(2027, 6, 1)) == [2027]
    assert sources.list_years(date(2027, 1, 5)) == [2026, 2027]
    assert sources.nv_list(2027).endswith("/2027-executive-orders/")
    assert sources.ga_list(2027).endswith("/executive-orders/2027")
