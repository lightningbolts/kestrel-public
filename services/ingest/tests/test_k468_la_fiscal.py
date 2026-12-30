"""K-468: the fiscal notes a Louisiana bill page names (decision 0521).

The bill page the adapter reads for every bill has a "Notes" document menu that lists the
Legislative Fiscal Office's notes, one per version of the bill. A menu cut short links to its full
list (BillDocs.aspx), which is read instead, as for the floor votes. The fixtures are the recorded
pages (fixtures/la_legis); no test calls the live source (rule 14).
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from fast import la_fixtures as fx
from fast.kit import ReplayHttp, count, run_events, run_kind
from fast.test_k134_la_legis_db import MAY11_MORNING, seed
from kestrel_ingest.adapters.la_legis import endpoints
from kestrel_ingest.adapters.la_legis import parse as la_parse
from kestrel_ingest.adapters.la_legis.fiscal import fiscal_links
from kestrel_ingest.adapters.la_legis.live import run_live
from kestrel_ingest.adapters.la_legis.parse import (
    BillPage,
    Link,
    full_menu,
    needed_docs,
    notes_docs,
    parse_bill,
    parse_bill_page,
)
from kestrel_ingest.fiscal import link_fill
from kestrel_ingest.pipeline.normalize import canonical_json, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.snapshot import FiscalLinkSnap
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

DOC = "https://www.legis.la.gov/legis/ViewDocument.aspx?d="


def page(bill: str) -> BillPage:
    return parse_bill_page(fx.page(bill), endpoints.bill_info(fx.CODE, bill))


def links(bill: str) -> tuple[FiscalLinkSnap, ...]:
    return fiscal_links(full_menu(page(bill), "Notes", {}), fx.CODE)


def note(doc: str, bill: str, version: str) -> FiscalLinkSnap:
    return FiscalLinkSnap(
        source="la-lfo",
        source_key=f"26RS/{doc}",
        title=f"Fiscal Note - {bill} {version}",
        url=f"{DOC}{doc}",
        version_key=version,
    )


def test_bill_pages_name_a_fiscal_note_per_version() -> None:
    assert links("HB4") == (
        note("1473014", "HB4", "ReReEngrossed"),
        note("1471371", "HB4", "ReEngrossed"),
        note("1458751", "HB4", "Engrossed"),
        note("1447886", "HB4", "Original"),
    )
    assert links("HB5") == (note("1448430", "HB5", "Original"),)


def test_bills_without_a_notes_menu_have_none() -> None:
    for bill in ("HB1", "HB2", "HB3", "HCR1", "SB1", "SB2", "SR1"):
        assert links(bill) == (), bill


def test_only_fiscal_notes_are_taken() -> None:
    other = [
        Link(f"{DOC}1", "Actuarial Note - HB4 Original"),
        Link(f"{DOC}2", "HB4 Engrossed"),  # a text version
        Link("https://www.legis.la.gov/legis/BillDocs.aspx?i=1&t=notes", "Fiscal Note - more"),
        Link(f"{DOC}3", "Fiscal Note - HB4, Enrolled"),  # the BillDocs list's form
    ]
    (only,) = fiscal_links(other, "26RS")
    assert (only.source_key, only.version_key) == ("26RS/3", "Enrolled")


def test_a_cut_short_notes_menu_is_read_from_its_full_list() -> None:
    hb4 = page("HB4")
    hb4.truncated.add("Notes")
    url = endpoints.bill_docs(hb4.instrument, "notes")
    assert notes_docs(hb4) == [url] and url in needed_docs(hb4)
    full = (
        b'<a href="ViewDocument.aspx?d=9">Fiscal Note - HB4, Enrolled</a>'
        b'<a href="ViewDocument.aspx?d=1473014">Fiscal Note - HB4, ReReEngrossed</a>'
    )
    found = fiscal_links(full_menu(hb4, "Notes", {url: full}), "26RS")
    assert [f.source_key for f in found] == ["26RS/9", "26RS/1473014"]
    with pytest.raises(KeyError):
        full_menu(hb4, "Notes", {})


def test_snapshots_carry_the_notes_and_a_bill_without_hashes_as_before() -> None:
    docs = fx.votes()
    hb5 = parse_bill(fx.SESSION, fx.page("HB5"), endpoints.bill_info(fx.CODE, "HB5"), docs)
    assert [f.source_key for f in hb5.fiscal_links] == ["26RS/1448430"]
    sb1 = parse_bill(fx.SESSION, fx.page("SB1"), endpoints.bill_info(fx.CODE, "SB1"), docs)
    assert sb1.fiscal_links == ()
    assert b"fiscal_links" not in canonical_json(normalize(sb1))


def packages(db: Any) -> list[tuple[Any, ...]]:
    cur = db.cursor()
    cur.execute(
        "select source, source_key, parse_status from core.fiscal_note_packages order by source_key"
    )
    rows = [tuple(r) for r in cur.fetchall()]
    db.commit()
    return rows


def test_the_fill_links_the_stored_pages_silently_and_once(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed(conn)
    # Production as it stands: the bills were read before K-468, which left the notes unread.
    with monkeypatch.context() as m:
        m.setattr(la_parse, "fiscal_links", lambda notes, code: ())
        first = run_live(conn, ReplayHttp(fx.routes(date(2026, 5, 10))), store, now=MAY11_MORNING)
    assert first is not None and first.status == "succeeded", first and first.errors
    assert packages(conn) == []
    events = count(conn, "select count(*) from core.bill_events")

    dry = link_fill.run_fill(conn, store, "la-legis", dry_run=True)
    assert dry.counts["bills_with_payload"] == len(fx.BILLS)
    assert dry.counts["bills_with_note"] == 2
    assert packages(conn) == []

    result = link_fill.run_fill(conn, store, "la-legis")
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    assert packages(conn) == [
        ("la-lfo", f"26RS/{d}", "link_only")
        for d in ("1447886", "1448430", "1458751", "1471371", "1473014")
    ]
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events

    again = link_fill.run_fill(conn, store, "la-legis")
    assert again.counts["packages_written"] == 0 and len(packages(conn)) == 5


def test_the_fill_makes_no_request(conn: Any, store: LocalRawStore) -> None:  # noqa: F811
    seed(conn)
    run_live(conn, ReplayHttp(fx.routes(date(2026, 5, 10))), store, now=MAY11_MORNING)
    empty = LocalRawStore(store.root.parent / "empty")
    result = link_fill.run_fill(conn, empty, "la-legis")
    assert result.status == "partial" and len(result.errors) == len(fx.BILLS)
