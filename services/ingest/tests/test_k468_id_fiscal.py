"""K-468: the fiscal note an Idaho measure page names (decision 0521).

Every Idaho measure page links its "Statement of Purpose / Fiscal Note", one PDF that carries
both. The adapter links it (link only, nothing more fetched); the bill text and the 'Legislative
Co-sponsors' PDF beside it are not fiscal notes. The fill gives the bills the adapter already holds
their notes from the stored pages, silently and once.

Fixtures: the recorded K-155 pages (tests/fixtures/id_legislature), replayed as in
`fast.test_k155_id_legislature_db`. No test calls the site (rule 14).
"""

from __future__ import annotations

import gzip
import re
from pathlib import Path
from typing import Any

import pytest
from fast.kit import count, run_events, run_kind
from fast.test_k155_id_legislature_db import T2, http, seed, utc
from kestrel_ingest.adapters.id_legislature import parse as id_parse
from kestrel_ingest.adapters.id_legislature.fiscal import fiscal_links
from kestrel_ingest.adapters.id_legislature.live import run_live
from kestrel_ingest.adapters.id_legislature.parse import parse_bill
from kestrel_ingest.adapters.id_legislature.record import BILLS
from kestrel_ingest.fiscal import link_fill
from kestrel_ingest.pipeline.normalize import canonical_json, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.snapshot import FiscalLinkSnap
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).parent / "fixtures" / "id_legislature"
DOCS = "https://legislature.idaho.gov/wp-content/uploads/sessioninfo/2026/legislation"


def page(number: str) -> bytes:
    return gzip.decompress((FIXTURES / f"bill-{number}.html.gz").read_bytes())


def test_a_measure_page_names_its_statement_of_purpose_and_fiscal_note() -> None:
    assert fiscal_links(page("H0589"), 2026, "H0589") == (
        FiscalLinkSnap(
            source="id-sop",
            source_key="2026/H0589SOP",
            title="Statement of Purpose / Fiscal Note",
            url=f"{DOCS}/H0589SOP.pdf",
        ),
    )
    (scr,) = fiscal_links(page("SCR114"), 2026, "SCR114")
    assert (scr.source_key, scr.url) == ("2026/SCR114SOP", f"{DOCS}/SCR114SOP.pdf")


def test_every_fixture_page_has_one_note_and_no_other_document() -> None:
    for number in BILLS:
        links = fiscal_links(page(number), 2026, number)
        assert [f.source_key for f in links] == [f"2026/{number}SOP"], number
    # Beside the bill text and the co-sponsors PDF, only the note is taken.
    (hjm,) = fiscal_links(page("HJM009"), 2026, "HJM009")
    assert "LegCo" not in hjm.url and hjm.url.endswith("HJM009SOP.pdf")


def test_an_amended_statement_is_a_second_note() -> None:
    body = page("H0589").replace(
        b"</main>",
        b'<a class="plain" id="H0589SOPA" href="/wp-content/uploads/sessioninfo/2026/legislation/'
        b'H0589SOPA.pdf">Amended Statement of Purpose / Fiscal Note</a></main>',
    )
    keys = [(f.source_key, f.title) for f in fiscal_links(body, 2026, "H0589")]
    assert keys == [
        ("2026/H0589SOP", "Statement of Purpose / Fiscal Note"),
        ("2026/H0589SOPA", "Amended Statement of Purpose / Fiscal Note"),
    ]


def test_the_snapshot_carries_the_note_and_a_page_without_one_hashes_as_before() -> None:
    snap = parse_bill(page("H0500"), 2026, "H0500")
    assert [f.source_key for f in snap.fiscal_links] == ["2026/H0500SOP"]
    assert b"fiscal_links" in canonical_json(normalize(snap))
    bare = re.sub(rb'<a class="plain" id="H0500SOP".*?</a>', b"", page("H0500"), flags=re.S)
    snap = parse_bill(bare, 2026, "H0500")
    assert snap.fiscal_links == ()
    assert b"fiscal_links" not in canonical_json(normalize(snap))


# --- the fill: the measures the adapter already holds -------------------------------------------


def packages(db: Any) -> list[tuple[Any, ...]]:
    cur = db.cursor()
    cur.execute(
        "select source, source_key, parse_status from core.fiscal_note_packages order by source_key"
    )
    rows = [tuple(r) for r in cur.fetchall()]
    db.commit()
    return rows


def test_the_fill_reads_the_stored_pages_silently_and_once(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Production as it stands: the measures were read before K-468 linked their notes.
    seed(conn)
    with monkeypatch.context() as m:
        m.setattr(id_parse, "fiscal_links", lambda body, year, number: ())
        first = run_live(conn, http(T2), store, now=utc(T2[0]))
    assert first is not None and first.status == "succeeded", first and first.errors
    assert packages(conn) == []
    events = count(conn, "select count(*) from core.bill_events")

    dry = link_fill.run_fill(conn, store, "id-legislature", dry_run=True)
    assert dry.counts["bills_with_payload"] == len(BILLS)
    assert dry.counts["bills_with_note"] == len(BILLS)
    assert packages(conn) == []

    result = link_fill.run_fill(conn, store, "id-legislature")
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    assert packages(conn) == sorted(("id-sop", f"2026/{n}SOP", "link_only") for n in BILLS)
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events

    again = link_fill.run_fill(conn, store, "id-legislature")
    assert again.counts["packages_written"] == 0 and len(packages(conn)) == len(BILLS)


def test_the_fill_makes_no_request(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    seed(conn)
    run_live(conn, http(T2), store, now=utc(T2[0]))
    empty = LocalRawStore(store.root.parent / "empty")
    result = link_fill.run_fill(conn, empty, "id-legislature")
    assert result.status == "partial"
    assert sorted(e["ref"] for e in result.errors) == sorted(f"2026/{n}" for n in BILLS)
