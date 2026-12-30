"""K-478: the LSC fiscal notes an Ohio bill's documents page lists (decision 0530).

The SOLAR API names no fiscal note, so the adapter now reads each bill's documents page on
www.legislature.ohio.gov with its three API calls and links the notes under "Fiscal Notes" (not
the analyses or other documents). The page fill fetches, once, the page of each bill the adapter
held before, and writes the links silently; a second run fetches and writes nothing.

Fixtures: documents pages recorded 2026-12-04 (tests/fixtures/oh_solar/*-documents.html.gz, see
the README) beside the K-114 API payloads. No test calls the site (rule 14).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from fast.k478_kit import hold, packages
from fast.kit import Recorded, ReplayHttp, count, run_events, run_kind
from fast.oh_solar_kit import BILLS, GA, fixture
from kestrel_ingest.adapters.oh_solar.fiscal import documents_url, fiscal_links
from kestrel_ingest.adapters.oh_solar.live import ensure_oh
from kestrel_ingest.adapters.oh_solar.parse import SOURCE, TZ, member_names, parse_bill
from kestrel_ingest.fiscal import page_fill
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.normalize import canonical_json, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.snapshot import BillSnapshot, FiscalLinkSnap
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

NAMES = member_names(fixture("legislators.json"))
SITE = "https://www.legislature.ohio.gov"


def page(number: str) -> bytes:
    return fixture(f"{number}-documents.html")


def links(number: str) -> tuple[FiscalLinkSnap, ...]:
    return fiscal_links(page(number), GA, number)


def bill(number: str, *, documents: bool = True) -> BillSnapshot:
    names = ["versions", "actions", "meetings"] + (["documents"] if documents else [])
    raw = RawObject(
        RawRef(SOURCE, f"{GA}/{number}", {"number": number}),
        tuple(
            RawPart(
                p,
                f"https://x/{p}",
                datetime.now(UTC),
                200,
                "application/json",
                page(number) if p == "documents" else fixture(f"{number}-{p}.json"),
            )
            for p in names
        ),
    )
    return parse_bill(
        raw, ga=GA, names=NAMES, today=date(2026, 11, 26), session_end=date(2026, 12, 31)
    )


def test_each_costed_version_and_the_final_note_are_linked() -> None:
    notes = links("hb10")
    assert notes[0] == FiscalLinkSnap(
        source="oh-lsc",
        source_key="136/hb10/26705",
        title="Final Fiscal Note",
        url=f"{SITE}/download?key=26705",
    )
    assert [(f.source_key, f.version_key) for f in notes[1:]] == [
        ("136/hb10/26512", "As Passed By Senate"),
        ("136/hb10/26474", "As Reported By Senate Committee"),
        ("136/hb10/25600", "As Passed By House"),
        ("136/hb10/25596", "As Reported By House Committee"),
        ("136/hb10/24983", "As Introduced"),
    ]
    assert notes[1].title == "Fiscal Note (As Passed By Senate)"
    assert [f.source_key for f in links("sb2")] == [
        "136/sb2/24892",
        "136/sb2/24854",
        "136/sb2/24591",
    ]


def test_analyses_and_other_documents_are_left_out() -> None:
    assert b"Final Analysis" in page("hb96")  # analyses, a veto message: no fiscal note
    assert links("hb96") == ()
    assert b"download?key=26879" in page("hb10")  # HB 10's final analysis
    assert all(f.source_key != "136/hb10/26879" for f in links("hb10"))
    assert {b: len(links(b)) for b in BILLS} == {
        "hb10": 6,
        "hb1043": 1,
        "hb405": 3,
        "hb96": 0,
        "hb992": 0,
        "hcr21": 0,
        "hjr2": 1,
        "hr1": 0,
        "sb120": 4,
        "sb2": 3,
    }
    assert documents_url(GA, "hb10") == f"{SITE}/legislation/136/hb10/documents"


def test_the_snapshot_carries_the_notes_and_a_bill_without_one_hashes_as_before() -> None:
    assert len(bill("sb120").fiscal_links) == 4
    bare = bill("hb96")
    assert bare.fiscal_links == ()
    assert b"fiscal_links" not in canonical_json(normalize(bare))
    old = bill("sb120", documents=False)  # a payload stored before K-478
    assert b"fiscal_links" not in canonical_json(normalize(old))


def test_the_page_fill_fetches_each_page_once_and_writes_silently(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    ensure_oh(conn, GA, date(2025, 1, 6), date(2026, 12, 31))
    hold(conn, store, [(bill(b, documents=False), "", None) for b in BILLS], timezone=TZ)
    events = count(conn, "select count(*) from core.bill_events")
    total = sum(len(links(b)) for b in BILLS)
    http = ReplayHttp({documents_url(GA, b): Recorded(page(b), "text/html") for b in BILLS})

    dry = page_fill.run_page_fill(conn, http, store, "oh-solar", dry_run=True)
    assert dry.counts["pages_missing"] == len(BILLS) and http.urls == []

    result = page_fill.run_page_fill(conn, http, store, "oh-solar")
    assert result.status == "succeeded", result.errors
    assert result.counts["pages_fetched"] == len(BILLS) == len(http.urls)
    assert run_kind(conn, result.run_id) == "backfill"
    written = packages(conn)
    assert len(written) == total == 18
    assert ("oh-lsc", "136/hjr2/24822", "link_only", "As Introduced") in written
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events

    again = page_fill.run_page_fill(conn, http, store, "oh-solar")
    assert again.counts["pages_fetched"] == 0 and len(http.urls) == len(BILLS)
    assert again.counts["packages_written"] == 0 and len(packages(conn)) == total
