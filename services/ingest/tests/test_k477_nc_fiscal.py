"""K-477: the fiscal notes a North Carolina bill page names (decision 0529).

The bill page the adapter reads for every bill lists, beside each edition, the Fiscal Research
Division's notes on it: fiscal, incarceration and actuarial notes, as PDFs. The fixtures are the
recorded pages (fixtures/nc_ncleg; `page-S257` added for K-477); no test calls the live source
(rule 14).
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from fast import nc_fixtures as nc
from fast.kit import count, run_events, run_kind
from fast.test_k112_nc_db import backfill
from kestrel_ingest.adapters.nc_ncleg import parse as nc_parse
from kestrel_ingest.adapters.nc_ncleg.fiscal import fiscal_links
from kestrel_ingest.fiscal import link_fill
from kestrel_ingest.pipeline.normalize import canonical_json, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.snapshot import FiscalLinkSnap
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

PDF = "https://www.ncleg.gov/Sessions/2025/FiscalNotes"


def note(chamber: str, file: str, title: str, label: str) -> FiscalLinkSnap:
    return FiscalLinkSnap(
        source="nc-frd",
        source_key=f"2025/{file}",
        title=title,
        url=f"{PDF}/{chamber}/PDF/{file}.pdf",
        version_key=label,
    )


def test_bill_pages_name_their_notes_by_edition() -> None:
    assert fiscal_links(nc.raw("page-H83.html")) == (
        note("House", "HIN83v1", "Incarceration Note", "Edition 1: Incarceration"),
    )
    assert fiscal_links(nc.raw("page-H34.html")) == (
        note("House", "HIN34v2", "Incarceration Note", "Edition 2: Incarceration"),
    )
    s257 = fiscal_links(nc.raw("page-S257.html"))
    assert len(s257) == 12
    assert s257[:4] == (
        note("Senate", "SFN257v2", "Fiscal Note", "Edition 2: Fiscal Note"),
        note("Senate", "SAR257v2", "Actuarial Retirement Note", "Edition 2: Actuarial Retirement"),
        note("Senate", "SAH257v2", "Actuarial Health Note", "Edition 2: Actuarial Health"),
        note("Senate", "SIN257v2", "Incarceration Note", "Edition 2: Incarceration"),
    )
    # A revised note is its own note; the ratified edition keeps its label.
    assert note("Senate", "SFN257v4r1n1", "Fiscal Note Rev.", "Edition 4: Fiscal Note Rev.") in s257
    assert s257[-1] == note("Senate", "SFN257v7", "Fiscal Note", "Ratified: Fiscal Note")


def test_a_bill_without_a_note_has_none_and_editions_are_not_notes() -> None:
    assert fiscal_links(nc.raw("page-S876.html")) == ()
    page = nc.raw("page-S257.html")
    assert b"/Bills/Senate/PDF/S257v" in page  # the editions themselves are left out
    assert all("/FiscalNotes/" in f.url for f in fiscal_links(page))


def test_snapshots_carry_the_notes_and_a_bill_without_hashes_as_before() -> None:
    def snap(code: str) -> Any:
        page = nc.page_until(code, date(2026, 6, 25))
        return nc_parse.snapshot(
            nc.YEAR, nc.ref(code), nc.history_until(code, date(2026, 6, 25)), page, {}
        )

    assert [f.source_key for f in snap("H83").fiscal_links] == ["2025/HIN83v1"]
    bare = snap("S876")
    assert bare.fiscal_links == ()
    assert b"fiscal_links" not in canonical_json(normalize(bare))


def packages(db: Any) -> list[tuple[Any, ...]]:
    cur = db.cursor()
    cur.execute(
        "select source, source_key, parse_status, version_key from core.fiscal_note_packages"
        " order by source_key"
    )
    rows = [tuple(r) for r in cur.fetchall()]
    db.commit()
    return rows


def test_the_fill_links_the_stored_pages_silently_and_once(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Production as it stands: the bills were read before K-477, which left the notes unread.
    with monkeypatch.context() as m:
        m.setattr(nc_parse, "fiscal_links", lambda page: ())
        first = backfill(conn, store)
    assert first is not None and first.status == "succeeded", first and first.errors
    assert packages(conn) == []
    events = count(conn, "select count(*) from core.bill_events")

    dry = link_fill.run_fill(conn, store, "nc-ncleg", dry_run=True)
    assert dry.counts["bills_with_payload"] == 3 and dry.counts["bills_with_note"] == 2
    assert packages(conn) == []

    result = link_fill.run_fill(conn, store, "nc-ncleg")
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    assert packages(conn) == [
        ("nc-frd", "2025/HIN34v2", "link_only", "Edition 2: Incarceration"),
        ("nc-frd", "2025/HIN83v1", "link_only", "Edition 1: Incarceration"),
    ]
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events

    again = link_fill.run_fill(conn, store, "nc-ncleg")
    assert again.counts["packages_written"] == 0 and len(packages(conn)) == 2


def test_the_fill_makes_no_request(conn: Any, store: LocalRawStore) -> None:  # noqa: F811
    backfill(conn, store)
    empty = LocalRawStore(store.root.parent / "empty")
    result = link_fill.run_fill(conn, empty, "nc-ncleg")
    assert result.status == "partial" and len(result.errors) == 3
