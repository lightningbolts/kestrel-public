"""K-478: the fiscal notes an Illinois bill status page prints (decision 0530).

The status page the adapter reads for every bill prints each note an agency filed under the
Fiscal Note Act, heading and text. The adapter links the fiscal notes ('Fiscal Note', 'State
Mandates Fiscal Note') to that page and leaves the other notes out. The fill gives the bills the
adapter already holds their notes from the stored pages, silently and once.

Fixtures: status pages recorded 2026-12-04 (tests/fixtures/il_ilga/fiscal-status-*.html.gz, see
the README) and the K-154 recording of HB 1016's page. No test calls ilga.gov (rule 14).
"""

from __future__ import annotations

import gzip
from pathlib import Path
from typing import Any

from fast.k478_kit import hold, packages
from fast.kit import count, run_events, run_kind
from kestrel_ingest.adapters.il_ilga import parse
from kestrel_ingest.adapters.il_ilga.fiscal import fiscal_links
from kestrel_ingest.adapters.il_ilga.live import ensure_il
from kestrel_ingest.fiscal import link_fill
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.normalize import canonical_json, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import save_cursor
from kestrel_ingest.snapshot import FiscalLinkSnap
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).parent / "fixtures" / "il_ilga"
GA = parse.Assembly(104, 18, 114)
WITH_NOTES = ("SB25", "HB2827", "HB3247", "SB1950", "HB3596")
WITHOUT = ("HB3773", "HB1016")


def body(code: str) -> bytes:
    name = "status-HB1016.html.gz" if code == "HB1016" else f"fiscal-status-{code}.html.gz"
    return gzip.decompress((FIXTURES / name).read_bytes())


def links(code: str) -> tuple[FiscalLinkSnap, ...]:
    return fiscal_links(GA, parse.bill_ref(code), parse.status_page(body(code)).notes)


def test_a_fiscal_note_on_an_amendment_is_linked_to_the_status_page() -> None:
    assert links("SB25") == (
        FiscalLinkSnap(
            source="il-agency",
            source_key="104/SB25/Fiscal Note, House Floor Amendment No. 4"
            " (Illinois Commerce Commission)",
            title="Fiscal Note, House Floor Amendment No. 4 (Illinois Commerce Commission)",
            url="https://www.ilga.gov/Legislation/BillStatus?GAID=18&DocNum=25&DocTypeID=SB"
            "&SessionID=114",
            version_key="House Amendment 004",
        ),
    )


def test_notes_on_the_bill_and_its_amendments_each_get_a_link() -> None:
    sbe = "(State Board of Education)"
    assert [(f.title, f.version_key) for f in links("HB3247")] == [
        (f"Fiscal Note, House Floor Amendment No. 1 {sbe}", "House Amendment 001"),
        (f"Fiscal Note, House Floor Amendment No. 2 {sbe}", "House Amendment 002"),
        (f"Fiscal Note {sbe}", None),
    ]
    # Two filings of one heading (one with a stray comma), and one naming no agency.
    assert [f.source_key for f in links("HB2827")] == [
        "104/HB2827/Fiscal Note, House Committee Amendment No. 1 (State Board of Education)",
        "104/HB2827/Fiscal Note, House Committee Amendment No. 1 (State Board of Education) #2",
        "104/HB2827/Fiscal Note, House Floor Amendment No. 2 (State Board of Education)",
        "104/HB2827/Fiscal Note",
    ]


def test_only_fiscal_notes_are_linked() -> None:
    page = parse.status_page(body("SB1950"))
    assert len(page.notes) == 12  # pension, racial impact, home rule and others
    assert [f.title for f in links("SB1950")] == [
        "Fiscal Note, House Floor Amendment No. 2 (Dept. of Healthcare & Family Services)",
        "State Mandates Fiscal Note, House Floor Amendment No. 1 (Dept. of Commerce & Economic"
        " Opportunity)",
        "State Mandates Fiscal Note, House Floor Amendment No. 2 (Dept. of Commerce & Economic"
        " Opportunity)",
    ]
    assert parse.status_page(body("HB3773")).notes == (
        "Correctional Note, House Committee Amendment No. 1 (Dept of Corrections)",
    )
    assert links("HB3773") == () and links("HB1016") == ()


def test_the_snapshot_carries_the_notes_and_a_page_without_one_hashes_as_before() -> None:
    snap = parse.snapshot(GA, parse.bill_ref("HB3247"), parse.status_page(body("HB3247")), [])
    assert len(snap.fiscal_links) == 3
    bare = parse.snapshot(GA, parse.bill_ref("HB1016"), parse.status_page(body("HB1016")), [])
    assert bare.fiscal_links == ()
    assert b"fiscal_links" not in canonical_json(normalize(bare))


# --- the fill: the bills the adapter already holds ----------------------------------------------


def test_the_fill_reads_the_stored_pages_silently_and_once(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    ensure_il(conn, GA)
    save_cursor(
        conn,
        parse.SOURCE,
        parse.IL,
        Cursor({"ga": {"number": GA.number, "ga_id": GA.ga_id, "session_id": GA.session_id}}),
    )
    held = [
        (
            parse.snapshot(GA, parse.bill_ref(c), parse.status_page(body(c)), []),
            parse.status_url(GA, parse.bill_ref(c)),
            body(c),
        )
        for c in (*WITH_NOTES, *WITHOUT)
    ]
    hold(conn, store, held, timezone=parse.TZ)
    assert packages(conn) == []
    events = count(conn, "select count(*) from core.bill_events")
    total = sum(len(links(c)) for c in WITH_NOTES)

    dry = link_fill.run_fill(conn, store, "il-ilga", dry_run=True)
    assert dry.counts["bills_with_payload"] == 7 and dry.counts["bills_with_note"] == 5
    assert packages(conn) == []

    result = link_fill.run_fill(conn, store, "il-ilga")
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    written = packages(conn)
    assert len(written) == total == 12
    assert (
        "il-agency",
        "104/HB3247/Fiscal Note (State Board of Education)",
        "link_only",
        "",
    ) in written
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events

    again = link_fill.run_fill(conn, store, "il-ilga")
    assert again.counts["packages_written"] == 0 and len(packages(conn)) == total
