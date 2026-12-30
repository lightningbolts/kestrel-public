"""K-468: the fiscal notes and fee impact statements a Delaware bill page names (decision 0521).

The BillDetail page's "Fiscal Note/Fee Impact" row links the Controller General's statement once
it is complete: `F/N` a fiscal note, `F/I` a fee impact statement. "Not Required", and a note
still "(Incomplete)", have no link. A bill and its substitutes are one bill (decision 0186): the
snapshot carries every member's statements, a substitute's under its short name.

Fixtures: the recorded site (fixtures/de_legis). No test calls the site (rule 14).
"""

from __future__ import annotations

from datetime import date
from typing import Any

import fast.test_k143_de_legis_db as de_db
import pytest
from fast.de_fixtures import body, site
from fast.kit import count, run_events, run_kind
from kestrel_ingest.adapters.de_legis import parse
from kestrel_ingest.adapters.de_legis.family import fetch_family
from kestrel_ingest.adapters.de_legis.fiscal import fiscal_links, version_of
from kestrel_ingest.fiscal import link_fill
from kestrel_ingest.pipeline.adapter import RawRef
from kestrel_ingest.pipeline.normalize import canonical_json, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.snapshot import FiscalLinkSnap
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

PDF = "https://legis.delaware.gov/json/BillDetail/GetPdfDocument?fileAttachmentId="


def page(legislation_id: int) -> bytes:
    return body("GET", parse.bill_url(legislation_id))


def link(file_id: int, title: str = "Fiscal note", version: str | None = None) -> FiscalLinkSnap:
    return FiscalLinkSnap(
        source="de-cg",
        source_key=f"153/{file_id}",
        title=title,
        url=f"{PDF}{file_id}",
        version_key=version,
    )


def family(legislation_id: int, key: str) -> Any:
    raw = fetch_family(site(), RawRef(parse.SOURCE, key, {"id": legislation_id}))
    return parse.family_snapshot(raw)


def test_a_complete_fiscal_note_is_keyed_by_its_file() -> None:
    assert fiscal_links(page(141739), 153) == (link(648028),)  # SB 26
    assert fiscal_links(page(143504), 153) == (link(655681),)  # HB 469


def test_a_fee_impact_statement_counts() -> None:
    assert fiscal_links(page(142726), 153) == (link(651967, "Fee impact statement"),)  # SB 208


def test_not_required_incomplete_and_blank_give_nothing() -> None:
    assert 'fiscalNoteStatus">(Incomplete)' in page(143609).decode()  # HB 477
    for lid in (142100, 143609, 143678):  # Not Required, (Incomplete), blank
        assert fiscal_links(page(lid), 153) == ()


def test_a_substitutes_note_lands_on_the_bill_under_its_short_name() -> None:
    assert version_of("House Substitute 1 for House Bill 183") == "HS 1"
    assert version_of("Senate Substitute 1 for Senate Bill 208") == "SS 1"
    assert version_of("House Bill 183") is None
    snap = family(142737, "153/HB 183")  # started at the substitute: walks up to HB 183
    assert snap.source_key == "153/HB 183"
    assert snap.fiscal_links == (link(649787), link(651897, version="HS 1"))
    # SB 208's substitute needs none: the bill's fee impact statement stays.
    assert family(142726, "153/SB 208").fiscal_links == (link(651967, "Fee impact statement"),)


def test_bill_texts_are_not_notes_and_a_bill_without_one_hashes_as_before() -> None:
    for lid in (141739, 142372, 142737):
        text = page(lid).decode()
        assert "GenerateHtmlDocument" in text
        assert all("GetPdfDocument" in x.url for x in fiscal_links(page(lid), 153))
    snap = family(142100, "153/SB 106")  # Not Required; its amendment page has no row
    assert snap.fiscal_links == ()
    assert b"fiscal_links" not in canonical_json(normalize(snap))
    assert b"fiscal_links" in canonical_json(normalize(family(141739, "153/SB 26")))


# --- the fill: the bills the adapter already holds ----------------------------------------------


def packages(db: Any) -> list[tuple[str, ...]]:
    cur = db.cursor()
    cur.execute(
        "select source, source_key, parse_status from core.fiscal_note_packages"
        " where source = 'de-cg' order by source_key"
    )
    out = [tuple(r) for r in cur.fetchall()]
    db.commit()
    return out


JAN12 = date(2026, 1, 12)


def test_the_fill_reads_the_stored_pages_silently_and_once(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Production as it stands: the bills were read before K-468 took the fiscal row.
    with monkeypatch.context() as m:
        m.setattr(parse, "fiscal_links", lambda page, ga, version=None: ())
        de_db.backfill(conn, store)
    assert packages(conn) == []
    events = count(conn, "select count(*) from core.bill_events")
    bills = count(conn, "select count(*) from core.bill_source_ids where source = %s", parse.SOURCE)

    dry = link_fill.run_fill(conn, store, "de-legis", dry_run=True)
    assert dry.counts["bills_with_payload"] == bills
    assert packages(conn) == []

    result = link_fill.run_fill(conn, store, "de-legis")
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    found = packages(conn)
    # SB 26, SB 179, HB 183 and its substitute, SB 27, and SB 208's fee impact statement: five
    # bills of the eighteen the backfill wrote.
    assert dry.counts["bills_with_note"] == 5
    assert found == [
        ("de-cg", f"153/{n}", "link_only") for n in (648028, 649319, 649787, 651732, 651897, 651967)
    ]
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events

    again = link_fill.run_fill(conn, store, "de-legis")
    assert again.counts["packages_written"] == 0 and packages(conn) == found

    # The raw store only (rule 3): a store that lost the pages is an error per bill.
    empty = link_fill.run_fill(conn, LocalRawStore(store.root.parent / "empty"), "de-legis")
    assert empty.status == "partial" and len(empty.errors) == bills
