"""The five paged state governor executive order adapters (K-566, decision 0604).

Parser tests replay the recorded lists, detail page, and PDFs; no test calls a source (AGENTS.md
rule 14). The pipeline tests run as kestrel_normalizer inside one transaction that is rolled back,
and check that each list loads through the normalizer, that a second run with no change writes
nothing (rule 4), and that a changed row moves only that order's changed_at. Each state also has a
before-and-after list pair for change detection. Michigan's list has no date column, so its date
comes from the order's own PDF; a PDF with no date is skipped as `no_date`.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from dataclasses import asdict
from datetime import date
from functools import partial
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore, RawObject, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.orders import az, de, fl, ga, mi, sources, store
from kestrel_ingest.orders.__main__ import (
    AZ,
    DE,
    FL,
    GA,
    MI,
    load_az,
    load_de,
    load_fl,
    load_ga,
    load_mi,
)

FIXTURES = Path(__file__).parent / "fixtures" / "orders"
MANIFEST: dict[str, str] = json.loads((FIXTURES / "manifest.json").read_text())


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


STATES: dict[str, tuple[str, str, Any, str]] = {
    "az": (AZ, sources.AZ_ADAPTER, load_az, sources.AZ_LIST),
    "de": (DE, sources.DE_ADAPTER, load_de, sources.DE_LIST),
    "fl": (FL, sources.FL_ADAPTER, load_fl, sources.FL_LIST),
    "ga": (GA, sources.GA_ADAPTER, partial(load_ga, today=date(2026, 6, 1)), sources.ga_list(2026)),
}
CHANGED = {"az": "2026-03", "de": "29", "fl": "2026-258", "ga": "12.04.26.01", "mi": "2026-1"}
LISTED = {"az": 22, "de": 29, "fl": 46, "ga": 904}


# --- parsers ---------------------------------------------------------------------------------


def test_arizona_list_parses_nodes_and_pages() -> None:
    page = az.parse_list(fixture("az/list-1.html"), sources.AZ_LIST)
    assert page.errors == [] and page.skipped == {}
    assert len(page.orders) == 11
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("2026-03", date(2026, 10, 13))
    assert first.title.startswith("Taking Extraordinary Measures to Reduce Food Costs")
    assert first.status == "in_effect" and first.order_type == "executive_order"
    assert first.text_url == (
        "https://azgovernor.gov/office-arizona-governor/executive-order/2026-03"
    )
    second_row = page.orders[1]
    assert (second_row.number, second_row.signed_on) == ("2026-02", date(2026, 7, 8))
    assert second_row.title.startswith("Protecting the Public Trust")
    assert second_row.text_url == (
        "https://azgovernor.gov/office-arizona-governor/executive-order/2026-02"
    )
    assert page.next_url == "https://azgovernor.gov/executive-orders?page=1"
    second = az.parse_list(fixture("az/list-2.html"), MANIFEST["az/list-2.html"])
    assert len(second.orders) == 11
    assert second.orders[0].number == "2025-07"
    assert second.next_url == "https://azgovernor.gov/executive-orders?page=2"


def test_arizona_detail_page_text() -> None:
    text = az.parse_text(fixture("az/detail-2026-03.html"))
    assert text is not None
    assert text.startswith("WHEREAS, the ongoing conflict involving the Iranian regime")
    assert "shall remain in effect until it is rescinded" in text


def test_delaware_list_parses_rows_and_pages() -> None:
    page = de.parse_list(fixture("de/list-1.html"), sources.DE_LIST)
    assert page.errors == [] and page.skipped == {}
    assert len(page.orders) == 15
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("29", date(2026, 11, 10))
    assert first.title == "Amending Executive Order Number Fourteen Regarding Task Force Membership"
    assert first.order_type == "executive_order"
    assert first.text_url == (
        "https://governor.delaware.gov/wp-content/uploads/sites/219/2026/12/"
        "EO29_Transportation-Funding-Task-Force.pdf"
    )
    second_row = page.orders[1]
    assert (second_row.number, second_row.signed_on) == ("28", date(2026, 9, 30))
    assert second_row.title.startswith("Directing The Evidence-based")
    assert second_row.text_url.endswith("/2026/10/EO28_Signed_Attested.pdf")
    assert page.next_url == "https://governor.delaware.gov/executive-orders/page/2/"
    second = de.parse_list(fixture("de/list-2.html"), MANIFEST["de/list-2.html"])
    assert len(second.orders) == 14
    assert second.orders[-1].number == "1"
    assert second.next_url is None


def test_delaware_pdf_text() -> None:
    text = de.parse_pdf(fixture("de/order-29.pdf"))
    assert text is not None
    assert "EXECUTIVE ORDER NUMBER TWENTY-NINE" in text
    assert "AMENDING EXECUTIVE ORDER NUMBER FOURTEEN" in text


def test_florida_list_parses_rows_and_pages() -> None:
    page = fl.parse_list(fixture("fl/list-1.html"), sources.FL_LIST)
    assert page.errors == [] and page.skipped == {}
    assert len(page.orders) == 22
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("2026-258", date(2026, 11, 23))
    assert first.title == "calls for Special Election in House District 112 to fill vacancy"
    assert first.text_url == (
        "https://www.flgov.com/eog/sites/default/files/executive-orders/2026/EO%2026-258.pdf"
    )
    second_row = page.orders[1]
    assert (second_row.number, second_row.signed_on) == ("2026-257", date(2026, 11, 23))
    assert second_row.title == ("calls for Special Election in House District 111 to fill vacancy")
    assert second_row.text_url.endswith("/2026/EO%2026-257.pdf")
    assert page.next_url == (
        "https://www.flgov.com/eog/news/executive-orders?field_date_value=All&page=1"
    )
    second = fl.parse_list(fixture("fl/list-2.html"), MANIFEST["fl/list-2.html"])
    assert len(second.orders) == 24
    assert second.next_url == (
        "https://www.flgov.com/eog/news/executive-orders?field_date_value=All&page=2"
    )


def test_florida_older_two_digit_numbers_parse() -> None:
    # The last page of the All list is 2019, when Florida numbered orders 2019-16, not 2019-016.
    page = fl.parse_list(fixture("fl/list-last.html"), MANIFEST["fl/list-last.html"])
    assert page.errors == [] and page.skipped == {}
    assert page.orders[0].number == "2019-16"
    assert page.orders[0].signed_on == date(2019, 1, 17)
    assert page.next_url is None


def test_florida_pdf_text() -> None:
    text = fl.parse_pdf(fixture("fl/order-2026-258.pdf"))
    assert text is not None
    assert text.startswith("STATE OF FLORIDA OFFICE OF THE GOVERNOR EXECUTIVE ORDER NUMBER 26-258")


def test_georgia_list_parses_rows_and_years() -> None:
    page = ga.parse_list(fixture("ga/list-2026.html"), sources.ga_list(2026))
    assert page.errors == [] and page.skipped == {}
    assert len(page.orders) == 466
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("12.04.26.01", date(2026, 12, 4))
    assert first.title.startswith("Lowering flags to half-staff on Monday, December 7")
    assert first.text_url == (
        "https://gov.georgia.gov/document/2026-executive-order/12042601/download"
    )
    second_row = page.orders[1]
    assert (second_row.number, second_row.signed_on) == ("12.04.26.02", date(2026, 12, 4))
    assert second_row.title.startswith("Appointing the Honorable Bonnie Chessher Oliver")
    assert second_row.text_url == (
        "https://gov.georgia.gov/document/2026-executive-order/12042602/download"
    )
    assert page.next_url == "https://gov.georgia.gov/executive-action/executive-orders/2025"
    second = ga.parse_list(fixture("ga/list-2025.html"), MANIFEST["ga/list-2025.html"])
    assert len(second.orders) == 438
    assert second.orders[0].number == "12.31.25.01"
    assert second.next_url == "https://gov.georgia.gov/executive-action/executive-orders/2024"


def test_georgia_pdf_is_a_scan() -> None:
    assert ga.parse_pdf(fixture("ga/order-12042601.pdf")) is None


def test_michigan_list_parses_rows_and_years() -> None:
    page = mi.parse_list(fixture("mi/list-2026.html"), sources.MI_LIST)
    assert page.errors == [] and page.skipped == {}
    assert len(page.rows) == 15
    first = page.rows[0]
    assert first.number == "2026-1"
    assert first.title == "Declaration of State of Emergency"
    assert first.text_url == "https://legislature.mi.gov/Home/GetObject?objectName=2026-EO-01"
    second_row = page.rows[1]
    assert second_row.number == "2026-2"
    assert second_row.title == "Declaration of State of Emergency and Energy Emergency"
    assert second_row.text_url == (
        "https://legislature.mi.gov/Home/GetObject?objectName=2026-EO-02"
    )
    assert page.next_url == "https://legislature.mi.gov/Laws/ExecutiveOrders?year=2025"
    second = mi.parse_list(fixture("mi/list-2025.html"), MANIFEST["mi/list-2025.html"])
    assert len(second.rows) == 9
    assert second.rows[0].number == "2025-1"
    assert second.next_url == "https://legislature.mi.gov/Laws/ExecutiveOrders?year=2024"


def test_michigan_dates_come_from_the_pdf() -> None:
    assert mi.parse_date(mi.parse_pdf(fixture("mi/order-2026-1.pdf"))) == date(2026, 3, 8)
    assert mi.parse_date(mi.parse_pdf(fixture("mi/order-2025-1.pdf"))) == date(2025, 1, 22)
    assert mi.parse_date(mi.parse_pdf(fixture("mi/order-2025-3.pdf"))) == date(2025, 4, 1)


def test_michigan_a_pdf_without_a_date_is_skipped() -> None:
    assert mi.parse_date(mi.parse_pdf(fixture("mi/order-2025-2.pdf"))) is None


def test_order_type_is_a_content_field() -> None:
    snap = az.parse_list(fixture("az/list-1.html"), sources.AZ_LIST).orders[0]
    fields = asdict(snap)
    assert fields["order_type"] == "executive_order"
    assert store.content_hash(fields) != store.content_hash(
        {**fields, "order_type": "proclamation"}
    )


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


def run_state(
    conn: Any,
    tmp: Path,
    code: str,
    override: dict[str, str] | None = None,
) -> Run:
    jurisdiction_id, adapter, load, url = STATES[code]
    get = Replay(conn, tmp, adapter, override)
    run = get.run = Run(conn, adapter, "live", jurisdiction_id, commit_every=None)
    load(conn, run, get, text_limit=0, max_pages=2)
    run.finish()
    assert run.errors == []
    return run


def run_mi(
    conn: Any,
    tmp: Path,
    override: dict[str, str] | None = None,
    **kwargs: Any,
) -> Run:
    get = Replay(conn, tmp, sources.MI_ADAPTER, override)
    run = get.run = Run(conn, sources.MI_ADAPTER, "live", MI, commit_every=None)
    load_mi(conn, run, get, text_limit=0, max_pages=1, **kwargs)
    run.finish()
    assert run.errors == []
    return run


def count(conn: Any, sql: str, *args: Any) -> int:
    cur = conn.cursor()
    cur.execute(sql, args)
    return int(cur.fetchone()[0])


def clear(conn: Any) -> None:
    conn.cursor().execute(
        "delete from core.executive_orders where jurisdiction_id in (%s, %s, %s, %s, %s)",
        (AZ, DE, FL, GA, MI),
    )


def table(conn: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(
        "select o.* from core.executive_orders o"
        " where o.jurisdiction_id in (%s, %s, %s, %s, %s)"
        " order by o.jurisdiction_id, o.number",
        (AZ, DE, FL, GA, MI),
    )
    return [tuple(r) for r in cur.fetchall()]


def test_the_five_state_lists_load_through_the_pipeline(conn: Any, tmp_path: Path) -> None:
    clear(conn)
    events = count(conn, "select count(*) from core.bill_events")
    runs = {code: run_state(conn, tmp_path, code) for code in STATES}
    for code, run in runs.items():
        assert run.counts["added"] == LISTED[code] and run.counts["listed"] == LISTED[code]
        # One list payload per page, stored before parsing (rule 3), and no text was read.
        assert count(conn, "select count(*) from ingest.raw_objects where run_id = %s", run.id) == 2
        assert not any(k.startswith("text_") for k in run.counts)
    mi_run = run_mi(conn, tmp_path, limit=1)
    assert mi_run.counts["added"] == 1 and mi_run.counts["listed"] == 1
    assert mi_run.counts["text_changed"] == 1
    assert count(conn, "select count(*) from ingest.raw_objects where run_id = %s", mi_run.id) == 2
    cur = conn.cursor()
    cur.execute(
        "select signed_on, left(full_text, 19), order_type from core.executive_orders"
        " where jurisdiction_id = %s and number = '2026-1'",
        (MI,),
    )
    assert cur.fetchone() == [date(2026, 3, 8), "STATE OF MJCI-ilGA:", "executive_order"]
    # Orders are not bill events (decision 0071).
    assert count(conn, "select count(*) from core.bill_events") == events


def test_michigan_skips_a_pdf_with_no_date_through_the_pipeline(conn: Any, tmp_path: Path) -> None:
    clear(conn)
    run = run_mi(conn, tmp_path, first_url=MANIFEST["mi/list-2025.html"], limit=3)
    assert run.counts["added"] == 2 and run.counts["listed"] == 3
    assert run.counts["skipped_no_date"] == 1
    cur = conn.cursor()
    cur.execute(
        "select number, signed_on from core.executive_orders"
        " where jurisdiction_id = %s order by number",
        (MI,),
    )
    assert [tuple(r) for r in cur.fetchall()] == [
        ("2025-1", date(2025, 1, 22)),
        ("2025-3", date(2025, 4, 1)),
    ]


def test_a_second_run_with_no_change_writes_nothing(conn: Any, tmp_path: Path) -> None:
    clear(conn)
    for code in STATES:
        run_state(conn, tmp_path, code)
    run_mi(conn, tmp_path, limit=1)
    before = table(conn)
    for code in STATES:
        run = run_state(conn, tmp_path, code)
        assert run.counts["added"] == 0 and run.counts["changed"] == 0
        assert run.counts["unchanged"] == run.counts["listed"]
    mi_run = run_mi(conn, tmp_path, limit=1)
    assert mi_run.counts["added"] == 0 and mi_run.counts["changed"] == 0
    assert mi_run.counts["unchanged"] == 1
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


def test_a_changed_michigan_row_moves_only_that_order(conn: Any, tmp_path: Path) -> None:
    clear(conn)
    run_mi(conn, tmp_path, limit=1)
    cur = conn.cursor()
    cur.execute(
        "select number, changed_at, content_hash, title from core.executive_orders"
        " where jurisdiction_id = %s",
        (MI,),
    )
    before = {r[0]: r for r in cur.fetchall()}
    cur.execute(
        "update core.executive_orders set changed_at = changed_at - interval '1 day'"
        " where jurisdiction_id = %s",
        (MI,),
    )
    run = run_mi(
        conn,
        tmp_path,
        override={sources.MI_LIST: "mi/list-after.html"},
        limit=1,
    )
    assert run.counts["changed"] == 1 and run.counts["added"] == 0
    cur.execute(
        "select number, changed_at, content_hash, title,"
        " changed_at > now() - interval '1 hour' from core.executive_orders"
        " where jurisdiction_id = %s",
        (MI,),
    )
    after = {r[0]: r for r in cur.fetchall()}
    moved = {n for n, r in after.items() if r[4]}
    assert moved == {"2026-1"}
    assert after["2026-1"][3] != before["2026-1"][3]
    assert bytes(after["2026-1"][2]) != bytes(before["2026-1"][2])
