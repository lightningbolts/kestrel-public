"""The first four state governor executive order adapters (K-169, decision 0596).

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
from kestrel_ingest.orders import mt, ne, nj, sd, sources, store
from kestrel_ingest.orders.__main__ import MT, NE, NJ, SD, load_mt, load_ne, load_nj, load_sd

FIXTURES = Path(__file__).parent / "fixtures" / "orders"
MANIFEST: dict[str, str] = json.loads((FIXTURES / "manifest.json").read_text())


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


STATES: dict[str, tuple[str, str, Any, str]] = {
    "ne": (NE, sources.NE_ADAPTER, load_ne, sources.NE_LIST),
    "nj": (NJ, sources.NJ_ADAPTER, load_nj, sources.NJ_LIST),
    "mt": (MT, sources.MT_ADAPTER, load_mt, sources.MT_LIST),
    "sd": (SD, sources.SD_ADAPTER, load_sd, sources.SD_LIST),
}
CHANGED = {"ne": "26-25", "nj": "32", "mt": "11-2026", "sd": "2026-01"}


# --- parsers ---------------------------------------------------------------------------------


def test_nebraska_list_parses_rows_and_skips_undated() -> None:
    page = ne.parse_list(fixture("ne/list.html"), sources.NE_LIST)
    assert page.errors == []
    assert len(page.orders) == 269
    assert page.skipped == {"no_date": 6, "no_number": 4}
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("26-25", date(2026, 10, 19))
    assert first.title == "Emergency Relief Due to Motor Fuel Supply Shortage"
    assert first.status == "in_effect" and first.order_type == "executive_order"
    assert first.text_url == "http://govdocs.nebraska.gov/docs/pilot/pubs/eofiles/26-25.pdf"
    old = next(o for o in page.orders if o.number == "20-01")
    assert old.signed_on == date(2020, 3, 13)


def test_nebraska_pdf_text() -> None:
    text = ne.parse_pdf(fixture("ne/order-20-01.pdf"))
    assert text is not None
    assert text.startswith("STATE of NEBRASKA")
    assert "EXECUTIVE ORDER NO. 20-01" in text
    assert "COVID-19" in text


def test_new_jersey_list_parses_rows() -> None:
    page = nj.parse_list(fixture("nj/list.html"), sources.NJ_LIST)
    assert page.errors == []
    assert len(page.orders) == 32
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("32", date(2026, 11, 28))
    assert first.title.startswith("Governor Sherrill declares State of Emerge")
    assert first.status == "in_effect" and first.order_type == "executive_order"
    assert first.text_url == "https://www.nj.gov/infobank/eo/057sherrill/pdf/EO-32.pdf"
    assert page.orders[-1].number == "1"


def test_new_jersey_pdf_text() -> None:
    text = nj.parse_pdf(fixture("nj/order-32.pdf"))
    assert text is not None
    assert text.startswith("EXECUTIVE ORDER NO. 32")


def test_montana_list_parses_cards_and_the_misspelled_number() -> None:
    page = mt.parse_list(fixture("mt/list.html"), sources.MT_LIST)
    assert page.errors == []
    assert len(page.orders) == 63
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("11-2026", date(2026, 10, 9))
    assert first.title.startswith("Executive Order Declaring a Statewide Diesel Emergency")
    assert first.text_url == (
        "https://gov.mt.gov/Documents/GovernorsOffice/executiveorders/View?doc=EO112026.pdf"
    )
    typo = next(o for o in page.orders if o.number == "6-2024")
    assert typo.signed_on == date(2024, 4, 16)


def test_montana_pdf_text() -> None:
    text = mt.parse_pdf(fixture("mt/order-6-2026.pdf"))
    assert text is not None
    assert text.startswith("STATE OF MONTANA")
    assert "EXECUTIVE ORDER No. 6-2026" in text


def test_south_dakota_list_parses_rows_and_encodes_the_pdf_path() -> None:
    page = sd.parse_list(fixture("sd/list.html"), sources.SD_LIST)
    assert page.errors == []
    assert len(page.orders) == 103
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("2026-01", date(2026, 1, 7))
    assert first.title == "Windstorm Declaration"
    assert first.text_url == (
        "https://sdsos.gov/general-information/executive-actions/executive-orders/assets/"
        "2026%20Executive%20Orders/2026-01.pdf"
    )
    many = next(o for o in page.orders if o.number == "2025-08")
    assert many.title == "Rescind Obsolete Executive Orders"
    assert many.text_url == (
        "https://sdsos.gov/general-information/executive-actions/executive-orders/assets/"
        "2025%20Executive%20Orders/2025-08.PDF"
    )
    assert page.orders[-1].number == "2020-34"


def test_south_dakota_pdf_is_a_scan() -> None:
    assert sd.parse_pdf(fixture("sd/order-2026-01.pdf")) is None


def test_order_type_is_a_content_field() -> None:
    snap = ne.parse_list(fixture("ne/list.html"), sources.NE_LIST).orders[0]
    fields = asdict(snap)
    assert fields["order_type"] == "executive_order"
    changed = {**fields, "order_type": "proclamation"}
    assert store.content_hash(fields) != store.content_hash(changed)


def test_the_default_type_keeps_hashes_stored_before_the_column() -> None:
    # Rule 4: adding order_type must not move changed_at on orders whose content is the same.
    fields = asdict(ne.parse_list(fixture("ne/list.html"), sources.NE_LIST).orders[0])
    before = {k: v for k, v in fields.items() if k != "order_type"}
    assert store.content_hash(fields) == store.content_hash(before)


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
        (NE, NJ, MT, SD),
    )


def table(conn: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(
        "select o.* from core.executive_orders o"
        " where o.jurisdiction_id in (%s, %s, %s, %s)"
        " order by o.jurisdiction_id, o.number",
        (NE, NJ, MT, SD),
    )
    return [tuple(r) for r in cur.fetchall()]


def test_the_four_state_lists_load_through_the_pipeline(conn: Any, tmp_path: Path) -> None:
    clear(conn)
    events = count(conn, "select count(*) from core.bill_events")
    runs = {code: run_state(conn, tmp_path, code) for code in STATES}
    assert runs["ne"].counts["added"] == 269 and runs["ne"].counts["listed"] == 269
    assert runs["nj"].counts["added"] == 32 and runs["nj"].counts["listed"] == 32
    assert runs["mt"].counts["added"] == 63 and runs["mt"].counts["listed"] == 63
    assert runs["sd"].counts["added"] == 103 and runs["sd"].counts["listed"] == 103
    assert (
        count(
            conn,
            "select count(*) from core.executive_orders where order_type = 'executive_order'",
        )
        == 467
    )
    for run in runs.values():
        # One list payload per run, stored before parsing (rule 3), and no text was read.
        assert count(conn, "select count(*) from ingest.raw_objects where run_id = %s", run.id) == 1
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
