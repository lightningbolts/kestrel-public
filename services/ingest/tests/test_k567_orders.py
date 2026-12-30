"""The second batch of state governor executive order adapters (K-567, decision 0605).

Parser tests replay the recorded list and PDF fixtures; no test calls a source (AGENTS.md rule
14). The pipeline tests run as kestrel_normalizer inside one transaction that is rolled back, and
check that each list loads through the normalizer, that a second run with no change writes
nothing (rule 4), and that a changed row moves only that order's changed_at. Each state also has
a before-and-after list pair for change detection.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore, RawObject, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.orders import mo, nc, ny, sources, store, va, wi
from kestrel_ingest.orders.__main__ import (
    MO,
    NC,
    NY,
    VA,
    WI,
    load_mo,
    load_nc,
    load_ny,
    load_va,
    load_wi,
)

FIXTURES = Path(__file__).parent / "fixtures" / "orders"
MANIFEST: dict[str, str] = json.loads((FIXTURES / "manifest.json").read_text())


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


STATES: dict[str, tuple[str, str, Any, str]] = {
    "mo": (MO, sources.MO_ADAPTER, load_mo, sources.MO_LIST),
    "ny": (NY, sources.NY_ADAPTER, load_ny, sources.NY_LIST),
    "nc": (NC, sources.NC_ADAPTER, load_nc, sources.NC_LIST),
    "va": (VA, sources.VA_ADAPTER, load_va, sources.VA_LIST),
    "wi": (WI, sources.WI_ADAPTER, load_wi, sources.WI_LIST),
}
CHANGED = {"mo": "26-22", "ny": "66", "nc": "42", "va": "EO-23", "wi": "308"}
PAGES = {"mo": 2, "ny": 2, "nc": 2, "va": 1, "wi": 1}


# --- parsers ---------------------------------------------------------------------------------


def test_missouri_list_parses_rows_and_the_rescission() -> None:
    page = mo.parse_list(fixture("mo/list.html"), sources.MO_LIST)
    assert page.errors == []
    assert len(page.orders) == 15
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("26-22", date(2026, 11, 6))
    assert first.title.startswith("Gov. Mike Kehoe orders state offices to be closed")
    assert first.source_url == "https://www.sos.mo.gov/library/reference/orders/2026/eo22"
    assert first.text_url is None
    assert first.status == "in_effect" and first.order_type == "executive_order"
    second = page.orders[1]
    assert (second.number, second.signed_on) == ("26-21", date(2026, 10, 19))
    rescinded = next(o for o in page.orders if o.number == "26-19")
    assert rescinded.status == "rescinded"
    assert rescinded.source_status == "Executive Order 26-19 is rescinded"
    assert page.next_url == "https://governor.mo.gov/actions/executive-orders?page=1"


def test_missouri_second_page_parses_rows() -> None:
    page = mo.parse_list(fixture("mo/list-1.html"), sources.mo_list_url(1))
    assert page.errors == []
    assert len(page.orders) == 15
    assert (page.orders[0].number, page.orders[0].signed_on) == ("26-07", date(2026, 2, 27))
    assert page.next_url == "https://governor.mo.gov/actions/executive-orders?page=2"


def test_new_york_list_parses_cards() -> None:
    page = ny.parse_list(fixture("ny/list.html"), sources.NY_LIST)
    assert page.errors == []
    assert len(page.orders) == 10
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("66", date(2026, 11, 25))
    assert first.title.startswith("Declaring a Disaster Emergency in the Counties of Bronx")
    assert first.source_url == (
        "https://www.governor.ny.gov/executive-order/no-66-declaring-disaster-emergency-"
        "counties-bronx-kings-nassau-new-york-queens"
    )
    assert first.text_url == (
        "https://www.governor.ny.gov/sites/default/files/2026-11/eo_66_disaster_emergency.pdf"
    )
    assert first.status == "in_effect" and first.order_type == "executive_order"
    second = page.orders[1]
    assert (second.number, second.signed_on) == ("65.2", date(2026, 12, 4))
    assert page.next_url == "https://www.governor.ny.gov/executiveorders?page=1"


def test_new_york_pdf_is_a_scan() -> None:
    assert ny.parse_pdf(fixture("ny/order-66.pdf")) is None


def test_north_carolina_list_skips_concurrence_documents() -> None:
    page = nc.parse_list(fixture("nc/list.html"), sources.NC_LIST)
    assert page.errors == []
    assert len(page.orders) == 18
    assert page.skipped == {"not_an_order": 2}
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("42", date(2026, 11, 18))
    assert first.title == (
        "Amending And Extending The North Carolina Task Force On Child Care And Early Education"
    )
    assert first.source_url == (
        "https://governor.nc.gov/executive-order-no-42-amending-and-extending-north-carolina-"
        "task-force-child-care-and-early"
    )
    assert first.text_url is None
    second = page.orders[1]
    assert (second.number, second.signed_on) == ("41", date(2026, 10, 22))
    assert page.next_url == "https://governor.nc.gov/news/executive-orders?page=1"


def test_north_carolina_second_page_parses_rows() -> None:
    page = nc.parse_list(fixture("nc/list-1.html"), sources.nc_list_url(1))
    assert page.errors == []
    assert len(page.orders) == 17
    assert page.skipped == {"not_an_order": 3}
    assert (page.orders[0].number, page.orders[0].signed_on) == ("24", date(2025, 9, 2))
    assert page.next_url == "https://governor.nc.gov/news/executive-orders?page=2"


def test_virginia_list_parses_one_copy_of_each_row() -> None:
    page = va.parse_list(fixture("va/list.html"), sources.VA_LIST)
    assert page.errors == []
    assert len(page.orders) == 29
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("EO-23", date(2026, 11, 27))
    assert first.title == "Declaration of a State of Emergency Due to Severe Coastal Storm"
    assert first.order_type == "executive_order"
    assert first.source_url.endswith(
        "/pdf/eo/eo-23-declaration-of-a-state-of-emergency-due-to-severe-coastal-storm.pdf"
    )
    assert first.text_url == first.source_url
    directive = next(o for o in page.orders if o.number == "ED-6")
    assert directive.order_type == "executive_directive"
    assert directive.signed_on == date(2026, 10, 23)
    assert page.next_url is None


def test_virginia_pdf_text() -> None:
    text = va.parse_pdf(fixture("va/order-EO-23.pdf"))
    assert text is not None
    assert text.startswith("EXECUTIVE ORDER 23 (2026)")


def test_wisconsin_list_parses_executive_orders_and_skips_emergency_orders() -> None:
    page = wi.parse_list(fixture("wi/list.html"), sources.WI_LIST)
    assert page.errors == []
    assert len(page.orders) == 305
    assert page.skipped == {"not_an_order": 36, "duplicate_number": 1}
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("308", date(2026, 12, 4))
    assert first.title.startswith("Relating to a Proclamation that the Flag of the United States")
    assert first.source_url == (
        "https://evers.wi.gov/Documents/EO/EO308-PearlHarborRemembranceDay.pdf"
    )
    assert first.text_url == first.source_url
    second = page.orders[1]
    assert (second.number, second.signed_on) == ("307", date(2026, 11, 30))
    assert page.next_url is None


def test_wisconsin_pdf_is_a_scan() -> None:
    assert wi.parse_pdf(fixture("wi/order-280.pdf")) is None


def test_a_directive_type_is_a_content_field() -> None:
    page = va.parse_list(fixture("va/list.html"), sources.VA_LIST)
    directive = next(o for o in page.orders if o.number == "ED-6")
    fields = asdict(directive)
    assert fields["order_type"] == "executive_directive"
    assert store.content_hash(fields) != store.content_hash(
        {**fields, "order_type": "executive_order"}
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
        "delete from core.executive_orders where jurisdiction_id in (%s, %s, %s, %s, %s)",
        (MO, NY, NC, VA, WI),
    )


def table(conn: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(
        "select o.* from core.executive_orders o"
        " where o.jurisdiction_id in (%s, %s, %s, %s, %s)"
        " order by o.jurisdiction_id, o.number",
        (MO, NY, NC, VA, WI),
    )
    return [tuple(r) for r in cur.fetchall()]


def test_the_five_state_lists_load_through_the_pipeline(conn: Any, tmp_path: Path) -> None:
    clear(conn)
    events = count(conn, "select count(*) from core.bill_events")
    runs = {code: run_state(conn, tmp_path, code) for code in STATES}
    assert runs["mo"].counts["added"] == 30 and runs["mo"].counts["listed"] == 30
    assert runs["ny"].counts["added"] == 20 and runs["ny"].counts["listed"] == 20
    assert runs["nc"].counts["added"] == 35 and runs["nc"].counts["listed"] == 35
    assert runs["va"].counts["added"] == 29 and runs["va"].counts["listed"] == 29
    assert runs["wi"].counts["added"] == 305 and runs["wi"].counts["listed"] == 305
    assert (
        count(
            conn,
            "select count(*) from core.executive_orders"
            " where order_type = 'executive_order'"
            " and jurisdiction_id in (%s, %s, %s, %s, %s)",
            MO,
            NY,
            NC,
            VA,
            WI,
        )
        == 413
    )
    assert (
        count(
            conn,
            "select count(*) from core.executive_orders"
            " where order_type = 'executive_directive'"
            " and jurisdiction_id in (%s, %s, %s, %s, %s)",
            MO,
            NY,
            NC,
            VA,
            WI,
        )
        == 6
    )
    for code, run in runs.items():
        # One list payload per page, stored before parsing (rule 3), and no text was read.
        assert (
            count(conn, "select count(*) from ingest.raw_objects where run_id = %s", run.id)
            == (PAGES[code])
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
