"""The second batch of governor executive order adapters (K-568, decision 0606).

Puerto Rico, Alabama, Alaska, Arkansas, and California. Parser tests replay the recorded lists
and detail files; no test calls a source (AGENTS.md rule 14). The pipeline tests run as
kestrel_normalizer inside one transaction that is rolled back, and check that each list loads,
that a second run with no change writes nothing (rule 4), and that a changed row moves only that
order's changed_at.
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
from kestrel_ingest.orders import ak, al, ar, ca, pr, sources, store
from kestrel_ingest.orders.__main__ import (
    AK,
    AL,
    AR,
    CA,
    PR,
    load_ak,
    load_al,
    load_ar,
    load_ca,
    load_pr,
)

FIXTURES = Path(__file__).parent / "fixtures" / "orders"
MANIFEST: dict[str, str] = json.loads((FIXTURES / "manifest.json").read_text())


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


STATES: dict[str, tuple[str, str, Any, str]] = {
    "pr": (PR, sources.PR_ADAPTER, load_pr, sources.PR_LIST),
    "al": (AL, sources.AL_ADAPTER, load_al, sources.AL_LIST),
    "ak": (AK, sources.AK_ADAPTER, load_ak, sources.AK_LIST),
    "ar": (AR, sources.AR_ADAPTER, load_ar, sources.AR_LIST),
    "ca": (CA, sources.CA_ADAPTER, load_ca, sources.ca_list_url(1, 5)),
}
LOAD_KWARGS: dict[str, dict[str, Any]] = {
    "ar": {"delay": 0.0},  # never sleep in a test
    "ca": {"per_page": 5},
}
CHANGED = {"pr": "OE-2026-056", "al": "746", "ak": "364", "ar": "26-16", "ca": "N-9-26"}
EXT = {"pr": "html", "al": "html", "ak": "html", "ar": "html", "ca": "json"}
ADDED = {"pr": 98, "al": 19, "ak": 99, "ar": 13, "ca": 2}
PAGES = {"pr": 2, "al": 2, "ak": 2, "ar": 2, "ca": 2}


# --- parsers ---------------------------------------------------------------------------------


def test_puerto_rico_parses_cards_and_maps_status() -> None:
    page = pr.parse_list(fixture("pr/list.html"), sources.PR_LIST)
    assert page.errors == [] and page.skipped == {}
    assert len(page.orders) == 50
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("OE-2026-056", date(2026, 11, 12))
    assert first.title.startswith("ORDEN EJECUTIVA DE LA GOBERNADORA DE PUERTO RICO")
    assert (first.status, first.source_status) == ("in_effect", "Activa")
    assert first.order_type == "executive_order"
    assert first.text_url == (
        "https://docs.pr.gov/files/Estado/OrdenesEjecutivas/2026/OE-2026-056.pdf"
    )
    rescinded = next(o for o in page.orders if o.number == "OE-2026-020")
    assert (rescinded.status, rescinded.source_status) == ("rescinded", "Derogada")
    amended = next(o for o in page.orders if o.number == "OE-2026-035")
    assert (amended.status, amended.source_status) == ("in_effect", "Enmendada")
    assert page.next_url == f"{sources.PR_LIST}?75a730f5_page=2"


def test_puerto_rico_second_page_skips_english_copies() -> None:
    page = pr.parse_list(fixture("pr/list-2.html"), f"{sources.PR_LIST}?75a730f5_page=2")
    assert page.errors == []
    assert len(page.orders) == 48
    assert page.skipped == {"no_number": 2}  # OE-2025-035 ENG and OE-2025-030 ENG
    assert page.orders[0].number == "OE-2026-006"
    assert page.orders[0].signed_on == date(2026, 2, 5)


def test_puerto_rico_pdf_text() -> None:
    text = pr.parse_pdf(fixture("pr/order-OE-2026-056.pdf"))
    assert text is not None
    assert "ORDEN EJECUTIVA" in text
    assert "2026-056" in text


def test_alabama_parses_articles_and_skips_an_amendment() -> None:
    page = al.parse_list(fixture("al/list.html"), sources.AL_LIST)
    assert page.errors == []
    assert len(page.orders) == 9
    assert page.skipped == {"no_number": 1}  # Amendment No. 1 to Executive Order 709
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("746", date(2026, 10, 1))
    assert first.title == "Rescinding Executive Orders"
    assert first.source_url == "https://governor.alabama.gov/newsroom/2026/10/executive-order-746/"
    assert first.text_url is None
    assert first.status == "in_effect" and first.order_type == "executive_order"
    assert page.next_url == (
        "https://governor.alabama.gov/newsroom/category/executive-orders/page/2/"
    )


def test_alabama_second_page_uses_the_heading_when_the_excerpt_is_empty() -> None:
    page = al.parse_list(
        fixture("al/list-2.html"),
        "https://governor.alabama.gov/newsroom/category/executive-orders/page/2/",
    )
    assert page.errors == [] and len(page.orders) == 10
    assert page.orders[0].number == "737"
    empty = next(o for o in page.orders if o.number == "735")
    assert empty.title == "Executive Order 735"


def test_alaska_parses_administrative_orders() -> None:
    page = ak.parse_list(fixture("ak/list.html"), sources.AK_LIST)
    assert page.errors == [] and page.skipped == {}
    assert len(page.orders) == 50
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("364", date(2026, 9, 21))
    assert first.title.startswith("I, Mike Dunleavy, Governor of the State of Alaska")
    assert first.order_type == "administrative_order"
    assert first.status == "in_effect"
    assert first.source_url == "https://gov.alaska.gov/admin-orders/administrative-order-no-364/"
    assert first.text_url is None
    assert page.next_url == "https://gov.alaska.gov/administrative-orders/page/2/?et_blog"


def test_alaska_second_page() -> None:
    page = ak.parse_list(
        fixture("ak/list-2.html"), "https://gov.alaska.gov/administrative-orders/page/2/?et_blog"
    )
    assert page.errors == [] and len(page.orders) == 50
    assert page.orders[0].number == "315"
    assert page.orders[0].signed_on == date(2020, 3, 11)


def test_arkansas_parses_the_number_from_the_post_text() -> None:
    page = ar.parse_list(fixture("ar/list.html"), sources.AR_LIST)
    assert page.errors == []
    assert len(page.orders) == 7
    assert page.skipped == {"no_number": 3}
    first = page.orders[0]
    assert (first.number, first.signed_on) == ("26-16", date(2026, 10, 30))
    assert first.title.startswith("Sanders Signs Executive Order to Extend")
    assert first.source_url.endswith(
        "/sanders-signs-executive-order-to-extend-allowing-farmers-loggers-to-use-"
        "tax-free-dyed-diesel-fuel-on-highways/"
    )
    assert first.text_url is None
    assert first.order_type == "executive_order"
    assert page.next_url == (
        "https://governor.arkansas.gov/newsroom/page/2/?_post_type=executive_orders"
    )


def test_arkansas_second_page_skips_proclamations() -> None:
    page = ar.parse_list(
        fixture("ar/list-2.html"),
        "https://governor.arkansas.gov/newsroom/page/2/?_post_type=executive_orders",
    )
    assert page.errors == []
    assert len(page.orders) == 6
    assert page.skipped == {"no_number": 4}
    assert page.orders[0].number == "26-5"


def test_california_parses_the_number_and_pdf_from_the_body() -> None:
    page = ca.parse_list(fixture("ca/list-1.json"), sources.ca_list_url(1, 5))
    assert page.errors == []
    assert len(page.orders) == 1
    assert page.skipped == {"no_number": 4}
    order = page.orders[0]
    assert (order.number, order.signed_on) == ("N-9-26", date(2026, 9, 18))
    assert order.title.startswith("Governor Newsom issues executive order")
    assert order.order_type == "executive_order"
    assert order.source_url == (
        "https://www.gov.ca.gov/2026/09/18/governor-newsom-issues-executive-order-to-"
        "accelerate-independent-oversight-and-advance-the-creation-of-an-ai-kill-switch/"
    )
    assert order.text_url == (
        "https://www.gov.ca.gov/wp-content/uploads/2026/09/FINAL-N-9-26-AI-EO-9.18.26-SIGNED.pdf"
    )
    assert page.next_url == sources.ca_list_url(2, 5)


def test_california_second_page_and_a_numbered_proclamation() -> None:
    page = ca.parse_list(fixture("ca/list-2.json"), sources.ca_list_url(2, 5))
    assert page.errors == [] and len(page.orders) == 1
    assert page.orders[0].number == "N-5-26"
    assert page.orders[0].signed_on == date(2026, 3, 30)

    proc = ca.parse_list(fixture("ca/proclamation.json"), sources.ca_list_url(1, 5))
    assert proc.errors == [] and len(proc.orders) == 1
    assert proc.orders[0].number == "N-3-24"
    assert proc.orders[0].order_type == "proclamation"


def test_california_pdf_text() -> None:
    text = ca.parse_pdf(fixture("ca/order-N-9-26.pdf"))
    assert text is not None
    assert "ORDER N-9-26" in text


def test_order_type_is_a_content_field() -> None:
    snap = ca.parse_list(fixture("ca/proclamation.json"), sources.ca_list_url(1, 5)).orders[0]
    from dataclasses import asdict

    fields = asdict(snap)
    assert fields["order_type"] == "proclamation"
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


def run_state(
    conn: Any,
    tmp: Path,
    code: str,
    override: dict[str, str] | None = None,
    text_limit: int = 0,
) -> Run:
    jurisdiction_id, adapter, load, url = STATES[code]
    get = Replay(conn, tmp, adapter, override)
    run = get.run = Run(conn, adapter, "live", jurisdiction_id, commit_every=None)
    load(conn, run, get, text_limit=text_limit, **LOAD_KWARGS.get(code, {}))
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
        (PR, AL, AK, AR, CA),
    )


def table(conn: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(
        "select o.* from core.executive_orders o"
        " where o.jurisdiction_id in (%s, %s, %s, %s, %s)"
        " order by o.jurisdiction_id, o.number",
        (PR, AL, AK, AR, CA),
    )
    return [tuple(r) for r in cur.fetchall()]


def test_the_five_state_lists_load_through_the_pipeline(conn: Any, tmp_path: Path) -> None:
    clear(conn)
    events = count(conn, "select count(*) from core.bill_events")
    runs = {code: run_state(conn, tmp_path, code) for code in STATES}
    for code, added in ADDED.items():
        assert runs[code].counts["added"] == added
        assert runs[code].counts["listed"] == added
    assert (
        count(
            conn,
            "select count(*) from core.executive_orders where order_type = 'executive_order'",
        )
        == 132
    )
    assert (
        count(
            conn,
            "select count(*) from core.executive_orders where order_type = 'administrative_order'",
        )
        == 99
    )
    for code, run in runs.items():
        # One raw object per list page read (rule 3), and no text was read.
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
    run = run_state(conn, tmp_path, code, override={url: f"{code}/list-after.{EXT[code]}"})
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


def test_puerto_rico_pdf_text_loads_through_the_pipeline(conn: Any, tmp_path: Path) -> None:
    clear(conn)
    run = run_state(conn, tmp_path, "pr", text_limit=1)
    assert run.counts["text_changed"] == 1
    cur = conn.cursor()
    cur.execute(
        "select full_text from core.executive_orders where number = 'OE-2026-056'"
        " and jurisdiction_id = %s",
        (PR,),
    )
    text = cur.fetchone()[0]
    assert "ORDEN EJECUTIVA" in text


def test_california_pdf_text_loads_through_the_pipeline(conn: Any, tmp_path: Path) -> None:
    clear(conn)
    run = run_state(conn, tmp_path, "ca", text_limit=1)
    assert run.counts["text_changed"] == 1
    cur = conn.cursor()
    cur.execute(
        "select full_text from core.executive_orders where number = 'N-9-26'"
        " and jurisdiction_id = %s",
        (CA,),
    )
    text = cur.fetchone()[0]
    assert "ORDER N-9-26" in text
