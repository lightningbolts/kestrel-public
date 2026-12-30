"""K-478: the House and Senate Fiscal Agency analyses a Michigan bill page lists (decision 0530).

The adapter now reads each bill's page with its four LITWebServices calls and links the SFA and
HFA analyses listed under "Analysis" (not the LSB's compiler notes). The page fill fetches, once,
the page of each bill the adapter held before, and writes the links silently; a second run
fetches and writes nothing. The command line runs as written.

Fixtures: bill pages recorded 2026-12-04 (tests/fixtures/mi_legislature/*-page.html.gz, see the
README) beside the K-111 API payloads. No test calls legislature.mi.gov (rule 14).
"""

from __future__ import annotations

import gzip
import runpy
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fast.k478_kit import hold, packages
from fast.kit import Recorded, ReplayHttp, count, run_events, run_kind
from kestrel_ingest.adapters.mi_legislature.fiscal import fiscal_links, page_url
from kestrel_ingest.adapters.mi_legislature.live import ensure_mi
from kestrel_ingest.adapters.mi_legislature.parse import OPS, TZ, BillName, parse_bill
from kestrel_ingest.fiscal import page_fill
from kestrel_ingest.pipeline.normalize import canonical_json, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.snapshot import FiscalLinkSnap
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).parent / "fixtures" / "mi_legislature"
BILLS = ("2025-HB-4135", "2025-HB-4961", "2025-SB-1", "2026-HB-6489", "2026-SB-1218")
DOCS = "https://legislature.mi.gov/documents/2025-2026/billanalysis"


def read(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


def name_of(object_name: str) -> BillName:
    name = BillName.parse(object_name)
    assert name is not None
    return name


def links(object_name: str) -> tuple[FiscalLinkSnap, ...]:
    return fiscal_links(read(f"{object_name}-page.html.gz"), name_of(object_name))


def parts(object_name: str, *, page: bool = True) -> dict[str, bytes]:
    out = {p: read(f"{object_name}-{p}.xml.gz") for p in OPS}
    if page:
        out["page"] = read(f"{object_name}-page.html.gz")
    return out


def test_both_agencies_analyses_are_linked_with_their_dates() -> None:
    assert links("2025-HB-4135") == (
        FiscalLinkSnap(
            source="mi-sfa",
            source_key="2025-2026/HB4135/2025-SFA-4135-G",
            title="SUMMARY OF INTRODUCED BILL IN COMMITTEE (Date Completed: 10-21-25)",
            url=f"{DOCS}/Senate/pdf/2025-SFA-4135-G.pdf",
            published_on=date(2025, 10, 21),
        ),
        FiscalLinkSnap(
            source="mi-sfa",
            source_key="2025-2026/HB4135/2025-SFA-4135-F",
            title="SUMMARY OF BILL REPORTED FROM COMMITTEE (Date Completed: 10-22-25)",
            url=f"{DOCS}/Senate/pdf/2025-SFA-4135-F.pdf",
            published_on=date(2025, 10, 22),
        ),
        FiscalLinkSnap(
            source="mi-hfa",
            source_key="2025-2026/HB4135/2025-HLA-4135-2MW1TBLR",
            title="Summary As Introduced (05/13/2025)",
            url=f"{DOCS}/House/pdf/2025-HLA-4135-2MW1TBLR.pdf",
            published_on=date(2025, 5, 13),
        ),
    )


def test_compiler_notes_are_left_out_and_a_shared_analysis_is_keyed_per_bill() -> None:
    notes = links("2025-HB-4961")
    assert [f.source for f in notes] == ["mi-sfa", "mi-sfa", "mi-hfa", "mi-hfa", "mi-hfa"]
    assert all("/LSB/" not in f.url for f in notes)
    assert notes[-1].source_key == "2025-2026/HB4961/2025-HLA-4180-RKCTL62W"  # covers 7 bills
    # SB 1's page is reached by its padded name and lists SB 2's analyses too, as it prints them.
    assert page_url(name_of("2025-SB-1")).endswith("ObjectName=2025-SB-0001")
    assert [f.source_key for f in links("2025-SB-1")] == [
        "2025-2026/SB1/2025-SFA-0001-G",
        "2025-2026/SB1/2025-SFA-0002-G",
        "2025-2026/SB1/2025-SFA-0002-U",
    ]
    assert links("2026-SB-1218") == () and links("2026-HB-6376") == ()


def test_the_snapshot_carries_the_analyses_and_a_bill_without_one_hashes_as_before() -> None:
    snap = parse_bill(parts("2025-HB-4961"), name_of("2025-HB-4961"))
    assert len(snap.fiscal_links) == 5
    bare = parse_bill(parts("2026-SB-1218"), name_of("2026-SB-1218"))
    assert bare.fiscal_links == ()
    assert b"fiscal_links" not in canonical_json(normalize(bare))
    # A payload stored before K-478 has no page: no links, and the same hash as then.
    old = parse_bill(parts("2025-HB-4961", page=False), name_of("2025-HB-4961"))
    assert b"fiscal_links" not in canonical_json(normalize(old))


# --- the page fill: the bills the adapter already holds -----------------------------------------


def site() -> ReplayHttp:
    return ReplayHttp(
        {page_url(name_of(b)): Recorded(read(f"{b}-page.html.gz"), "text/html") for b in BILLS}
    )


def held(db: Any, raw: LocalRawStore) -> None:
    """Production before K-478: the bills read whole, with no page stored."""
    ensure_mi(db, "2025-2026")
    hold(
        db,
        raw,
        [(parse_bill(parts(b, page=False), name_of(b)), "", None) for b in BILLS],
        timezone=TZ,
    )


def test_the_page_fill_fetches_each_page_once_and_writes_silently(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    held(conn, store)
    events = count(conn, "select count(*) from core.bill_events")
    total = sum(len(links(b)) for b in BILLS)

    http = site()
    dry = page_fill.run_page_fill(conn, http, store, "mi-legislature", dry_run=True)
    assert dry.counts["pages_missing"] == len(BILLS) and http.urls == []

    first = page_fill.run_page_fill(conn, http, store, "mi-legislature", limit=2)
    assert first.status == "succeeded", first.errors
    assert first.counts["pages_fetched"] == 2 and len(http.urls) == 2
    assert run_kind(conn, first.run_id) == "backfill"

    rest = page_fill.run_page_fill(conn, http, store, "mi-legislature")
    assert rest.status == "succeeded", rest.errors
    assert rest.counts["pages_fetched"] == 3 and len(http.urls) == len(BILLS)
    written = packages(conn)
    assert len(written) == total == 12
    assert ("mi-hfa", "2025-2026/HB6489/2026-HLA-6489-9YK5Q0C7", "link_only", "") in written
    assert run_events(conn, first.run_id) == run_events(conn, rest.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events

    again = page_fill.run_page_fill(conn, http, store, "mi-legislature")
    assert again.counts["pages_fetched"] == 0 and len(http.urls) == len(BILLS)
    assert again.counts["packages_written"] == 0 and len(packages(conn)) == total


def test_a_page_the_site_refuses_is_an_error_for_that_bill_only(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    held(conn, store)
    http = site()
    http.routes[page_url(name_of("2025-SB-1"))] = Recorded(b"gone", "text/html", status=404)
    result = page_fill.run_page_fill(conn, http, store, "mi-legislature")
    assert result.status == "partial"
    assert [e["ref"] for e in result.errors] == ["2025-SB-1"]
    assert len(packages(conn)) == 12 - 3


def test_the_command_line_runs_as_written(
    conn: Any,  # noqa: F811
    scratch_db: str,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`python -m kestrel_ingest.fiscal.page_fill mi-legislature --dry-run`, as the PR's
    production command runs it: `__main__` hands off to the imported module (rule 7 of the
    brief, after K-468's link_fill failure)."""
    held(conn, LocalRawStore(tmp_path / "raw"))
    monkeypatch.setenv(
        "KESTREL_NORMALIZER_DATABASE_URL",
        f"postgres://kestrel_normalizer:kestrel_normalizer@localhost:5432/{scratch_db}",
    )
    monkeypatch.setenv("KESTREL_RAW_DIR", str(tmp_path / "raw"))
    monkeypatch.setenv("KESTREL_BOT_DOMAIN", "kestrel.example")
    monkeypatch.setenv("SCRAPER_CONTACT_EMAIL", "bot@kestrel.example")
    monkeypatch.delenv("R2_ACCOUNT_ID", raising=False)
    monkeypatch.setattr("sys.argv", ["page_fill", "mi-legislature", "--dry-run"])
    with pytest.raises(SystemExit) as done:
        runpy.run_module(page_fill.MODULE, run_name="__main__")
    assert done.value.code == 0
    assert "dry run mi-legislature fiscal page fill: dry_run" in capsys.readouterr().out
