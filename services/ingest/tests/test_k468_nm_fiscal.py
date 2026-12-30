"""K-468: the Fiscal Impact Report a New Mexico measure page names (decision 0521).

The Analysis tab of a measure page links the Legislative Finance Committee's Fiscal Impact Report
in the session's `firs` folder. The adapter links it (link only, nothing more fetched); the agency
analysis list beside it, bill texts, amendments and roll calls are not fiscal notes. The fill gives
the measures the adapter already holds their reports from the stored pages, silently and once.

Fixtures: the recorded K-147 pages (tests/fixtures/nm_nmlegis), replayed as in
`fast.test_k147_nm_nmlegis_db`. No test calls the site (rule 14).
"""

from __future__ import annotations

import gzip
import re
from pathlib import Path
from typing import Any

import pytest
from fast.kit import count, run_events, run_kind
from fast.test_k147_nm_nmlegis_db import D0, http, late_on, seed
from kestrel_ingest.adapters.nm_nmlegis import parse as nm_parse
from kestrel_ingest.adapters.nm_nmlegis.fiscal import fiscal_links
from kestrel_ingest.adapters.nm_nmlegis.live import run_live
from kestrel_ingest.adapters.nm_nmlegis.parse import parse_bill
from kestrel_ingest.adapters.nm_nmlegis.record import BILLS
from kestrel_ingest.fiscal import link_fill
from kestrel_ingest.pipeline.normalize import canonical_json, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.snapshot import FiscalLinkSnap
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).parent / "fixtures" / "nm_nmlegis"
FIRS = "https://www.nmlegis.gov/Sessions/26%20Regular/firs"


def page(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"bill-{name}.html.gz").read_bytes())


def test_a_measure_page_names_its_fiscal_impact_report() -> None:
    assert fiscal_links(page("HB153")) == (
        FiscalLinkSnap(
            source="nm-lfc",
            source_key="26 Regular/HB0153",
            title="Fiscal Impact Report",
            url=f"{FIRS}/HB0153.PDF",
        ),
    )
    (hjr,) = fiscal_links(page("HJR1"))
    assert (hjr.source_key, hjr.url) == ("26 Regular/HJR01", f"{FIRS}/HJR01.PDF")
    (sb,) = fiscal_links(page("SB100"))
    assert sb.source_key == "26 Regular/SB0100" and sb.version_key is None


def test_eleven_of_twelve_pages_have_a_report_and_nothing_else_is_taken() -> None:
    with_report = {}
    for bill_type, number in BILLS:
        links = fiscal_links(page(f"{bill_type}{number}"))
        assert all("/firs/" in f.url for f in links)  # no text, amendment, vote or agency list
        assert len(links) <= 1
        if links:
            with_report[f"{bill_type}{number}"] = links[0].source_key
    assert len(with_report) == 11 and "HB5" not in with_report
    assert fiscal_links(page("HB5")) == ()


def test_a_report_on_a_substitute_keeps_its_suffix_as_the_version() -> None:
    body = page("HB153").replace(
        b"</table>",
        b'<a class="btn" href="/Sessions/26%20Regular/firs/HB0153S1.PDF">FIR</a></table>',
        1,
    )
    links = fiscal_links(body)
    assert [(f.source_key, f.version_key) for f in links] == [
        ("26 Regular/HB0153S1", "S1"),
        ("26 Regular/HB0153", None),
    ]


def test_the_snapshot_carries_the_report_and_a_page_without_one_hashes_as_before() -> None:
    snap = parse_bill(page("HB153"), 2026, "HB", 153)
    assert [f.source_key for f in snap.fiscal_links] == ["26 Regular/HB0153"]
    bare = parse_bill(page("HB5"), 2026, "HB", 5)
    assert bare.fiscal_links == ()
    assert b"fiscal_links" not in canonical_json(normalize(bare))
    cut = re.sub(rb'<a id="[^"]*FIRAnalysis_linkPDF".*?</a>', b"", page("HB153"), flags=re.S)
    assert b"fiscal_links" not in canonical_json(normalize(parse_bill(cut, 2026, "HB", 153)))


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
    # Production as it stands: the measures were read before K-468 linked their reports.
    seed(conn)
    with monkeypatch.context() as m:
        m.setattr(nm_parse, "fiscal_links", lambda body: ())
        first = run_live(conn, http(D0), store, now=late_on(D0))
    assert first is not None and first.status == "succeeded", first and first.errors
    assert packages(conn) == []
    events = count(conn, "select count(*) from core.bill_events")

    dry = link_fill.run_fill(conn, store, "nm-nmlegis", dry_run=True)
    assert dry.counts["bills_with_payload"] == 12 and dry.counts["bills_with_note"] == 11
    assert packages(conn) == []

    result = link_fill.run_fill(conn, store, "nm-nmlegis")
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    written = packages(conn)
    assert len(written) == 11
    assert ("nm-lfc", "26 Regular/HB0153", "link_only") in written
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events

    again = link_fill.run_fill(conn, store, "nm-nmlegis")
    assert again.counts["packages_written"] == 0 and len(packages(conn)) == 11
