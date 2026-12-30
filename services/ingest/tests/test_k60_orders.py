"""Executive orders (K-60, decision 0071): parsers on recorded fixtures, then the full pipeline
against the local database.

The database tests run as kestrel_normalizer inside one transaction that is rolled back, and
replay the recorded payloads under their real URLs (fixtures/orders/manifest.json): no test calls
a source (rule 14). They check that the Federal and Washington lists load through the normalizer,
that a second run with no change writes nothing (rule 4), that a changed status moves only that
order's changed_at, and that orders write no events.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore, RawObject, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.orders import federal, sources, store, wa
from kestrel_ingest.orders.__main__ import US, WA, load_federal, load_wa
from kestrel_ingest.orders.snapshot import OrderParseError, OrderSkipped

FIXTURES = Path(__file__).parent / "fixtures" / "orders"
MANIFEST: dict[str, str] = json.loads((FIXTURES / "manifest.json").read_text())
URL = {name: url for name, url in MANIFEST.items()}
SRC = Path(__file__).parents[1] / "src" / "kestrel_ingest"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


# --- parsers ---------------------------------------------------------------------------------


def test_federal_list_parses_every_order_and_the_next_page() -> None:
    page = federal.parse_list(fixture("federal/list-1.json"))
    assert page.errors == []
    assert [o.number for o in page.orders] == ["14438", "14437", "14436", "14435", "14434"]
    first = page.orders[0]
    assert first.title == "Decreasing Housing Costs for the American People"
    assert first.signed_on == date(2026, 10, 22)
    assert first.published_on == date(2026, 10, 28)
    assert first.issued_by == "Donald Trump"
    assert first.citation == "91 FR 68007"
    assert first.status == "in_effect"
    assert first.source_url.startswith("https://www.federalregister.gov/documents/2026/10/28/")
    assert first.text_url == URL["federal/text-14438.txt"]
    assert page.next_url == URL["federal/list-2.json"]
    assert federal.parse_list(fixture("federal/revoked.json")).next_url is None


def test_federal_status_reads_the_orders_own_notes() -> None:
    revoked = federal.parse_list(fixture("federal/revoked.json")).orders
    assert {o.number: o.status for o in revoked} == {"14120": "rescinded", "13990": "rescinded"}
    assert revoked[0].notes is not None and "Revoked by: EO 14437" in revoked[0].notes
    # The order that revokes another stays in effect.
    assert federal.notes_status("Revokes: EO 14120, March 18, 2024") == "in_effect"
    assert federal.notes_status("Revoked in part by: EO 1, May 1, 2020") == "in_effect"
    assert federal.notes_status("See: EO 2\nSuperseded by: EO 3, May 1, 2020") == "superseded"
    assert federal.notes_status(None) == "in_effect"


def test_federal_text_is_the_order_in_paragraphs() -> None:
    text = federal.parse_text(fixture("federal/text-14437.txt"))
    assert text is not None
    paragraphs = text.split("\n\n")
    assert paragraphs[0] == "Executive Order 14437 of October 19, 2026"
    assert paragraphs[1] == "Advancing Women's Health To Improve Outcomes in All Phases of Life"
    assert paragraphs[2].startswith("By the authority vested in me as President")
    assert "[[Page" not in text and "<GRAPHIC" not in text and "FR Doc" not in text
    assert paragraphs[-1] == "October 19, 2026."


def test_washington_list_parses_rows_statuses_and_the_pager() -> None:
    page = wa.parse_list(fixture("wa/list-0.html"), URL["wa/list-0.html"])
    assert page.errors == []
    assert len(page.orders) == 25
    assert page.last_page == 21
    first = page.orders[0]
    assert (first.number, first.signed_on, first.issued_by) == (
        "26-07",
        date(2026, 11, 20),
        "Bob Ferguson",
    )
    assert first.title == "Establishing a Statewide Maritime Strategy"
    assert first.status == "in_effect" and first.source_status == "Active"
    assert first.text_url == URL["wa/order-26-07.pdf"]
    old = wa.parse_list(fixture("wa/list-21.html"), URL["wa/list-21.html"])
    assert old.errors == [] and len(old.orders) == 14
    assert {o.status for o in old.orders} == {"expired"}
    assert {o.source_status for o in old.orders} == {"Terminated"}
    assert old.orders[0].text_url == URL["wa/order-06-05-43.pdf"]


def test_washington_status_words() -> None:
    assert wa.status_of("Active - Supersedes 13-02") == "in_effect"
    assert wa.status_of("Active -\xa0Supersedes") == "in_effect"
    assert wa.status_of("Rescinded") == "rescinded"
    assert wa.status_of("Superseded") == "superseded"
    assert wa.status_of("Expired") == "expired"
    with pytest.raises(OrderParseError):
        wa.status_of("Pending")


def test_federal_list_skips_corrections_and_unnumbered_orders() -> None:
    """K-180, decision 0268: a correction and two acquisition orders the Federal Register never
    numbered are counted as skipped, not logged as errors, and the numbered order loads."""
    page = federal.parse_list(fixture("federal/skipped.json"))
    assert page.errors == []
    assert [o.number for o in page.orders] == ["14438"]
    assert page.skipped == {"unnumbered": 2, "correction": 1}


def test_washington_older_status_wording() -> None:
    """K-180, decision 0268: the cells older rows carry, as the Governor's table prints them."""
    cases = {
        "Superceded by 18-01": "superseded",
        "Abolished by 78-06 (PDF)": "rescinded",
        "Amended by 84-22 (PDF)": "in_effect",
        "Amended 80-10": "in_effect",
        "Corrected by 87-08 (PDF)": "in_effect",
        "Modified by 74-03 (PDF)": "in_effect",
        "Supplemented by 74-14 (PDF)": "in_effect",
        "Amended by 81-11 and Superseded by 84-07 (PDF)s": "superseded",
        "Amended by 84-16 and Rescinded by 97-04 (PDF)s": "rescinded",
        "Supplemented by 84-19 and Rescinded by 97-04 (PDF)s": "rescinded",
        "Amended by 84-08, Superseded by 84-16 and Rescinded by 97-04 (PDF)s": "rescinded",
        "Superseded by 84-16 and Rescinded by 97-04": "rescinded",
        "Active - Supersedes 13-02": "in_effect",
    }
    assert {cell: wa.status_of(cell) for cell in cases} == cases
    with pytest.raises(OrderSkipped) as skip:
        wa.status_of(" ")
    assert skip.value.reason == "no_status"


def test_washington_pdf_text() -> None:
    text = wa.parse_pdf(fixture("wa/order-26-07.pdf"))
    assert text is not None
    assert text.startswith("EXECUTIVE ORDER 26-07\n\nESTABLISHING A STATEWIDE MARITIME STRATEGY")
    assert "\n\nWHEREAS, Washington's maritime industry has played a vital role" in text
    old = wa.parse_pdf(fixture("wa/order-06-05-43.pdf"))
    assert old is not None and "June 5, 1943" in old


def test_only_the_order_store_writes_orders() -> None:
    write = re.compile(r"\b(?:insert\s+into|update|delete\s+from)\s+core\.executive_orders\b", re.I)
    found = {
        p.relative_to(SRC).as_posix() for p in SRC.rglob("*.py") if write.search(p.read_text())
    }
    assert found == {"orders/store.py"}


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
        self.missed: list[str] = []

    def __call__(self, url: str) -> RawObject | None:
        assert self.run is not None
        name = self.files.get(url)
        if name is None:
            self.missed.append(url)
            return None
        return record_raw(self.conn, self.store, self.run.id, self.adapter, url, fixture(name))


def run_federal(conn: Any, tmp: Path) -> Run:
    get = Replay(conn, tmp, sources.FEDERAL_ADAPTER)
    run = get.run = Run(conn, sources.FEDERAL_ADAPTER, "live", US, commit_every=None)
    load_federal(conn, run, get, text_limit=2, first_url=URL["federal/list-1.json"], max_pages=2)
    load_federal(conn, run, get, text_limit=0, first_url=URL["federal/revoked.json"])
    run.finish()
    assert run.errors == []
    return run


def run_wa(conn: Any, tmp: Path, override: dict[str, str] | None = None) -> Run:
    get = Replay(conn, tmp, sources.WA_ADAPTER, override)
    run = get.run = Run(conn, sources.WA_ADAPTER, "live", WA, commit_every=None)
    load_wa(conn, run, get, text_limit=1, pages=[21])
    run.finish()
    assert run.errors == []
    return run


def table(conn: Any) -> list[tuple[Any, ...]]:
    """Every order row, every column, in a fixed order."""
    cur = conn.cursor()
    cur.execute(
        "select o.* from core.executive_orders o"
        " where o.jurisdiction_id in (%s, %s) order by jurisdiction_id, number",
        (US, WA),
    )
    return [tuple(r) for r in cur.fetchall()]


def count(conn: Any, sql: str, *args: Any) -> int:
    cur = conn.cursor()
    cur.execute(sql, args)
    return int(cur.fetchone()[0])


def clear(conn: Any) -> None:
    """Start from no orders, so the test also works on a database that holds real ones."""
    conn.cursor().execute(
        "delete from core.executive_orders where jurisdiction_id in (%s, %s)", (US, WA)
    )


def test_federal_and_washington_orders_load_through_the_pipeline(conn: Any, tmp_path: Path) -> None:
    clear(conn)
    events = count(conn, "select count(*) from core.bill_events")
    fed = run_federal(conn, tmp_path)
    assert fed.counts["added"] == 12 and fed.counts["listed"] == 12
    assert fed.counts["text_changed"] == 2
    cur = conn.cursor()
    cur.execute(
        "select number, status, signed_on, issued_by, full_text is not null, text_fetched_at"
        " is not null, raw_object_id is not null, last_run_id from core.executive_orders"
        " where jurisdiction_id = %s order by number desc",
        (US,),
    )
    rows = {r[0]: tuple(r[1:]) for r in cur.fetchall()}
    assert rows["14438"] == (
        "in_effect",
        date(2026, 10, 22),
        "Donald Trump",
        True,
        True,
        True,
        fed.id,
    )
    assert rows["14437"][3] is True
    assert rows["14436"][3:5] == (False, False)  # past the text limit: still due
    assert rows["14120"][0] == "rescinded" and rows["13990"][0] == "rescinded"

    wa_run = run_wa(conn, tmp_path)
    assert wa_run.counts["added"] == 39 and wa_run.counts["text_changed"] == 1
    cur.execute(
        "select status, source_status, signed_on, left(full_text, 21) from core.executive_orders"
        " where jurisdiction_id = %s and number = '26-07'",
        (WA,),
    )
    assert cur.fetchone() == ["in_effect", "Active", date(2026, 11, 20), "EXECUTIVE ORDER 26-07"]
    assert (
        count(
            conn,
            "select count(*) from core.executive_orders where jurisdiction_id = %s"
            " and status = 'expired'",
            WA,
        )
        == 14
    )
    # Every fetched payload has its raw object row, written before parsing (rule 3).
    assert count(conn, "select count(*) from ingest.raw_objects where run_id = %s", fed.id) == 5
    assert count(conn, "select count(*) from ingest.raw_objects where run_id = %s", wa_run.id) == 3
    # Orders are not bill events (decision 0071).
    assert count(conn, "select count(*) from core.bill_events") == events


def test_a_second_run_with_no_change_writes_nothing(conn: Any, tmp_path: Path) -> None:
    clear(conn)
    run_federal(conn, tmp_path)
    run_wa(conn, tmp_path)
    before = table(conn)
    fed = run_federal(conn, tmp_path)
    wa_run = run_wa(conn, tmp_path)
    assert table(conn) == before
    for run in (fed, wa_run):
        assert run.counts["added"] == 0 and run.counts["changed"] == 0
        assert run.counts["unchanged"] == run.counts["listed"]
        assert not any(k.startswith("text_") for k in run.counts)


def test_a_changed_status_moves_only_that_order(conn: Any, tmp_path: Path) -> None:
    clear(conn)
    run_wa(conn, tmp_path)
    cur = conn.cursor()
    cur.execute(
        "select number, changed_at, content_hash, status, full_text from core.executive_orders"
        " where jurisdiction_id = %s",
        (WA,),
    )
    before = {r[0]: r for r in cur.fetchall()}
    # Make the stored rows look older, so a move of changed_at shows inside one transaction.
    cur.execute(
        "update core.executive_orders set changed_at = changed_at - interval '1 day'"
        " where jurisdiction_id = %s",
        (WA,),
    )
    run = run_wa(conn, tmp_path, override={URL["wa/list-0.html"]: "wa/list-0-after.html"})
    assert run.counts["changed"] == 1 and run.counts["added"] == 0
    cur.execute(
        "select number, changed_at, content_hash, status, source_status, full_text,"
        " changed_at > now() - interval '1 hour' from core.executive_orders"
        " where jurisdiction_id = %s",
        (WA,),
    )
    after = {r[0]: r for r in cur.fetchall()}
    moved = {n for n, r in after.items() if r[6]}
    assert moved == {"26-06"}
    assert tuple(after["26-06"][3:5]) == ("rescinded", "Rescinded")
    assert bytes(after["26-06"][2]) != bytes(before["26-06"][2])
    assert after["26-07"][5] == before["26-07"][4]  # the text read earlier stays


def test_a_new_text_address_makes_the_text_due_again(conn: Any, tmp_path: Path) -> None:
    clear(conn)
    run_wa(conn, tmp_path)
    cur = conn.cursor()
    cur.execute(
        "select id::text, full_text from core.executive_orders"
        " where jurisdiction_id = %s and number = '26-07'",
        (WA,),
    )
    order_id, text = cur.fetchone()
    snap = next(
        o
        for o in wa.parse_list(fixture("wa/list-0.html"), URL["wa/list-0.html"]).orders
        if o.number == "26-07"
    )
    moved = snap.__class__(
        **{
            **snap.__dict__,
            "source_url": "https://governor.wa.gov/x.pdf",
            "text_url": "https://governor.wa.gov/x.pdf",
        }
    )
    raw_id = count(conn, "select max(id) from ingest.raw_objects")
    run_id = count(conn, "select max(id) from ingest.runs")
    assert store.upsert(conn, WA, moved, raw_id, run_id) == "changed"
    cur.execute(
        "select full_text, text_fetched_at from core.executive_orders where id = %s", (order_id,)
    )
    assert cur.fetchone() == [None, None]
    assert store.due_texts(conn, WA, 5)[0] == (order_id, "https://governor.wa.gov/x.pdf")
    assert text is not None
