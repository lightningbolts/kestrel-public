"""K-489: the page fill gives the bills Open States holds their fiscal notes, for every adapter
whose reader declares how it names them (decision 0541): Illinois, Idaho, and Ohio here; Iowa in
test_k489_ia_page_fill.py.

Each test holds recorded bills as Open States wrote them (source 'openstates', no adapter key),
runs the fill against recorded pages (rule 14: never the live source), and checks the notes land
on those bills, silently, once, and only for the session and bill types the reader declares.
"""

from __future__ import annotations

import gzip
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fast.k478_kit import hold, packages
from fast.kit import Recorded, ReplayHttp, count, run_events, run_kind
from fast.oh_solar_kit import fixture as oh_fixture
from fast.test_k155_id_legislature_db import seed as seed_id
from kestrel_ingest.adapters.id_legislature import endpoints as id_endpoints
from kestrel_ingest.adapters.id_legislature import fiscal as id_fiscal
from kestrel_ingest.adapters.id_legislature import parse as id_parse
from kestrel_ingest.adapters.il_ilga import fiscal as il_fiscal
from kestrel_ingest.adapters.il_ilga import parse as il
from kestrel_ingest.adapters.il_ilga.live import ensure_il
from kestrel_ingest.adapters.oh_solar import fiscal as oh_fiscal
from kestrel_ingest.adapters.oh_solar.live import ensure_oh
from kestrel_ingest.adapters.oh_solar.parse import TZ as OH_TZ
from kestrel_ingest.fiscal import link_fill, page_fill
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import save_cursor
from kestrel_ingest.snapshot import BillSnapshot
from test_k478_oh_fiscal import bill as oh_bill
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).parent / "fixtures"


def gz(path: str) -> bytes:
    return gzip.decompress((FIXTURES / path).read_bytes())


def open_states(snap: BillSnapshot, **update: Any) -> BillSnapshot:
    """The bill as Open States wrote it: its source and key, not the adapter's."""
    key = f"ocd-bill/{snap.source_key}/{update.get('bill_type', '')}"
    return snap.model_copy(update={"source": "openstates", "source_key": key, **update})


def check_fill(
    db: Any,
    raw: LocalRawStore,
    source: str,
    site: ReplayHttp,
    expected_pages: int,
    expected_notes: int,
) -> None:
    """The fill as production runs it: a dry run, a run split by --limit, the rest, a no-op."""
    events = count(db, "select count(*) from core.bill_events")
    dry = page_fill.run_page_fill(db, site, raw, source, dry_run=True)
    assert dry.counts["pages_missing"] == expected_pages and site.urls == []

    first = page_fill.run_page_fill(db, site, raw, source, limit=1)
    assert first.status == "succeeded", first.errors
    assert first.counts["pages_fetched"] == 1 and run_kind(db, first.run_id) == "backfill"
    rest = page_fill.run_page_fill(db, site, raw, source)
    assert rest.status == "succeeded", rest.errors
    assert rest.counts["pages_fetched"] == expected_pages - 1
    assert len(site.urls) == expected_pages
    assert len(packages(db)) == expected_notes
    assert run_events(db, first.run_id) == run_events(db, rest.run_id) == []
    assert count(db, "select count(*) from core.bill_events") == events
    # Every note is on a bill Open States wrote, and the adapter wrote no bill.
    assert count(db, f"select count(*) from core.bill_source_ids where source = '{source}'") == 0
    assert (
        count(
            db,
            "select count(*) from core.fiscal_note_packages p where not exists (select 1 from"
            " core.bill_source_ids k where k.bill_id = p.bill_id and k.source = 'openstates')",
        )
        == 0
    )

    again = page_fill.run_page_fill(db, site, raw, source)
    assert again.counts["pages_fetched"] == 0 and len(site.urls) == expected_pages
    assert again.counts["packages_written"] == 0 and len(packages(db)) == expected_notes
    # The adapter's link fill now reads the same stored pages, and writes nothing new.
    fill = link_fill.run_fill(db, raw, source)
    assert fill.status == "succeeded", fill.errors
    assert fill.counts["packages_written"] == 0


# --- Illinois: the cursor's General Assembly, bills only ------------------------------------------

GA = il.Assembly(104, 18, 114)
IL_NOTES = {"SB25": 1, "HB3247": 3, "HB3773": 0}


def il_body(code: str) -> bytes:
    return gz(f"il_ilga/fiscal-status-{code}.html.gz")


def il_held(db: Any, raw: LocalRawStore) -> None:
    ensure_il(db, GA)
    save_cursor(
        db,
        il.SOURCE,
        il.IL,
        Cursor({"ga": {"number": GA.number, "ga_id": GA.ga_id, "session_id": GA.session_id}}),
    )
    snaps = [
        open_states(il.snapshot(GA, il.bill_ref(c), il.status_page(il_body(c)), []))
        for c in IL_NOTES
    ]
    # A resolution: the Fiscal Note Act covers bills, so it costs no request.
    snaps.append(open_states(snaps[0], bill_type="HR", identifier="HR 25"))
    hold(db, raw, [(s, "", None) for s in snaps], timezone=il.TZ)


def il_site() -> ReplayHttp:
    return ReplayHttp(
        {il.status_url(GA, il.bill_ref(c)): Recorded(il_body(c), "text/html") for c in IL_NOTES}
    )


def test_illinois_names_open_states_bills_as_the_adapter_does(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    il_held(conn, store)
    assert il_fiscal.pages(conn) == [
        (f"104th/{c}", il.status_url(GA, il.bill_ref(c))) for c in ("HB3247", "HB3773", "SB25")
    ]
    assert il_fiscal.NOTE_TYPES == {"HB", "SB"}


def test_illinois_page_fill(conn: Any, store: LocalRawStore) -> None:  # noqa: F811
    il_held(conn, store)
    check_fill(conn, store, il.SOURCE, il_site(), 3, sum(IL_NOTES.values()))


def test_illinois_without_a_cursor_fetches_nothing(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    ensure_il(conn, GA)
    snap = open_states(il.snapshot(GA, il.bill_ref("SB25"), il.status_page(il_body("SB25")), []))
    hold(conn, store, [(snap, "", None)], timezone=il.TZ)
    assert il_fiscal.pages(conn) == []


def test_illinois_a_page_the_parser_refuses_fails_that_bill(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    il_held(conn, store)
    site = il_site()
    site.routes[il.status_url(GA, il.bill_ref("SB25"))] = Recorded(b"<html></html>", "text/html")
    result = page_fill.run_page_fill(conn, site, store, il.SOURCE)
    assert result.status == "partial"
    assert [e["ref"] for e in result.errors] == ["104th/SB25"]
    assert len(packages(conn)) == 3


# --- Idaho: the latest session, bill numbers padded as the site pads them -------------------------

ID_BILLS = ("H0500", "S1221")


def id_page(number: str) -> bytes:
    return gz(f"id_legislature/bill-{number}.html.gz")


def id_snapshot(number: str) -> BillSnapshot:
    return id_parse.parse_bill(id_page(number), 2026, number)


@pytest.mark.parametrize(
    ("bill_type", "number", "key"),
    [("H", 500, "2026/H0500"), ("S", 1221, "2026/S1221"), ("HCR", 20, "2026/HCR020")],
)
def test_idaho_keys_pad_as_the_site_does(bill_type: str, number: int, key: str) -> None:
    assert id_fiscal.open_states_key("2026", bill_type, number) == key


def test_idaho_page_fill(conn: Any, store: LocalRawStore) -> None:  # noqa: F811
    seed_id(conn)
    snaps = [open_states(id_snapshot(n)) for n in ID_BILLS]
    hold(conn, store, [(s, "", None) for s in snaps], timezone=id_parse.TZ)
    assert id_fiscal.pages(conn) == [(f"2026/{n}", id_endpoints.bill(2026, n)) for n in ID_BILLS]
    site = ReplayHttp(
        {id_endpoints.bill(2026, n): Recorded(id_page(n), "text/html") for n in ID_BILLS}
    )
    check_fill(conn, store, id_parse.SOURCE, site, 2, 2)


# --- Ohio: the one bill the adapter lacks ---------------------------------------------------------

OH_GA = "general_assembly_136"


def test_ohio_page_fill(conn: Any, store: LocalRawStore) -> None:  # noqa: F811
    ensure_oh(conn, OH_GA, date(2025, 1, 6), date(2026, 12, 31))
    snap = open_states(oh_bill("hb10", documents=False), session_identifier="136")
    hold(conn, store, [(snap, "", None)], timezone=OH_TZ)
    url = oh_fiscal.documents_url(OH_GA, "hb10")
    assert oh_fiscal.pages(conn) == [(f"{OH_GA}/hb10", url)]
    site = ReplayHttp({url: Recorded(oh_fixture("hb10-documents.html"), "text/html")})
    notes = len(oh_fiscal.fiscal_links(oh_fixture("hb10-documents.html"), OH_GA, "hb10"))
    assert notes > 0
    check_fill(conn, store, "oh-solar", site, 1, notes)
