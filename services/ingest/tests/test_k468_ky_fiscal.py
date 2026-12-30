"""K-468: the fiscal impact statements a Kentucky bill page names (decision 0521).

The Record's bill page has a "Fiscal Impact Statement(s)" row for the bill as introduced and one
per committee substitute or amendment. Only the PDFs under `recorddocuments/note/` in those rows
are taken: fiscal notes and local mandate statements, never the bill text or a substitute's text.

Fixtures: the recorded bill pages (fixtures/ky_lrc). No test calls the Record (rule 14).
"""

from __future__ import annotations

import dataclasses
import gzip
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import fast.test_k125_ky_lrc_db as ky_db
import pytest
from fast.kit import ReplayHttp, count, run_events, run_kind
from kestrel_ingest.adapters.ky_lrc import live, parse
from kestrel_ingest.adapters.ky_lrc.fiscal import fiscal_links
from kestrel_ingest.fiscal import link_fill
from kestrel_ingest.pipeline.normalize import canonical_json, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.snapshot import FiscalLinkSnap
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).parent / "fixtures" / "ky_lrc"
NOTE = "https://apps.legislature.ky.gov/recorddocuments/note/26RS"


def page(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.html.gz").read_bytes())


def snap(name: str) -> Any:
    parsed = parse.parse_bill_page(page(name), "26RS", f"{name}.html")
    return parse.snapshot(parsed, session_identifier="2026RS", code="26RS")


def test_a_substitutes_fiscal_note_is_keyed_by_its_file() -> None:
    expected = FiscalLinkSnap(
        source="ky-lrc",
        source_key="26RS/hb1/HCS1FN",
        title="Fiscal Note to House Committee Substitute 1",
        url=f"{NOTE}/hb1/HCS1FN.pdf",
        version_key="HCS 1",
    )
    assert fiscal_links(page("hb1")) == (expected,)
    assert snap("hb1").fiscal_links == (expected,)
    (hb869,) = fiscal_links(page("hb869"))
    assert hb869.source_key == "26RS/hb869/HCS1FN" and hb869.version_key == "HCS 1"


def test_local_mandate_statements_count_and_the_introduced_one_has_no_version() -> None:
    assert fiscal_links(page("hb311")) == (
        FiscalLinkSnap(
            source="ky-lrc",
            source_key="26RS/hb311/LM",
            title="Local Mandate",
            url=f"{NOTE}/hb311/LM.pdf",
        ),
        FiscalLinkSnap(
            source="ky-lrc",
            source_key="26RS/hb311/HCS1LM",
            title="Local Mandate to House Committee Substitute 1",
            url=f"{NOTE}/hb311/HCS1LM.pdf",
            version_key="HCS 1",
        ),
        FiscalLinkSnap(
            source="ky-lrc",
            source_key="26RS/hb311/SCS1LM",
            title="Local Mandate to Senate Committee Substitute 1",
            url=f"{NOTE}/hb311/SCS1LM.pdf",
            version_key="SCS 1",
        ),
    )


def test_bill_texts_and_page_jumps_are_not_notes() -> None:
    # HB 311's page links the substitutes' texts (recorddocuments/bill/...) and an "Additional
    # Fiscal Impact Statements Exist" jump inside the fiscal row: neither is taken.
    body = page("hb311").decode()
    assert "recorddocuments/bill/26RS/HB311/HCS1.pdf" in body and 'href="#amendments"' in body
    for name in ("hb1", "hb311", "hb869"):
        assert all("/recorddocuments/note/" in link.url for link in fiscal_links(page(name)))


def test_a_bill_without_a_statement_hashes_as_before() -> None:
    for name in ("hb826", "sb197", "sb261", "hcr137", "hr139"):
        assert fiscal_links(page(name)) == ()
        assert b"fiscal_links" not in canonical_json(normalize(snap(name)))
    assert b"fiscal_links" in canonical_json(normalize(snap("hb1")))


# --- the fill: the bills the adapter already holds ----------------------------------------------

APR15 = datetime(2026, 4, 16, 0, 30, tzinfo=UTC)


def packages(db: Any) -> list[tuple[str, ...]]:
    cur = db.cursor()
    cur.execute(
        "select source, source_key, parse_status from core.fiscal_note_packages"
        " where source = 'ky-lrc' order by source_key"
    )
    out = [tuple(r) for r in cur.fetchall()]
    db.commit()
    return out


def test_the_fill_reads_the_stored_pages_silently_and_once(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Only the eight recorded bills of the ~1,700 the real lists name, as in test_k125.
    real_list, real_proceedings = parse.listed_bills, parse.parse_proceedings

    def listed(body: bytes) -> list[str]:
        return [p for p in real_list(body) if p in ky_db.BILLS]

    def proceedings(body: bytes) -> parse.Proceedings:
        day = real_proceedings(body)
        return dataclasses.replace(day, lines=tuple(x for x in day.lines if x.page in ky_db.BILLS))

    monkeypatch.setattr(live, "listed_bills", listed)
    monkeypatch.setattr(live, "parse_proceedings", proceedings)
    ky_db.seed(conn)
    # Production as it stands: the bills were read before K-468 took the fiscal rows.
    with monkeypatch.context() as m:
        m.setattr(parse, "fiscal_links", lambda body: ())
        first = live.run_live(conn, ReplayHttp(ky_db.routes()), store, now=APR15)
    assert first is not None and first.status == "succeeded", first and first.errors
    assert packages(conn) == []
    events = count(conn, "select count(*) from core.bill_events")

    dry = link_fill.run_fill(conn, store, "ky-lrc", dry_run=True)
    assert dry.counts["bills_with_payload"] == 8 and dry.counts["bills_with_note"] == 3
    assert packages(conn) == []

    result = link_fill.run_fill(conn, store, "ky-lrc")
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    assert packages(conn) == [
        ("ky-lrc", "26RS/hb1/HCS1FN", "link_only"),
        ("ky-lrc", "26RS/hb311/HCS1LM", "link_only"),
        ("ky-lrc", "26RS/hb311/LM", "link_only"),
        ("ky-lrc", "26RS/hb311/SCS1LM", "link_only"),
        ("ky-lrc", "26RS/hb869/HCS1FN", "link_only"),
    ]
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events

    again = link_fill.run_fill(conn, store, "ky-lrc")
    assert again.counts["packages_written"] == 0 and len(packages(conn)) == 5

    # The fill reads the raw store only (rule 3): a store that lost the pages is an error per
    # bill, not a fetch.
    empty = link_fill.run_fill(conn, LocalRawStore(store.root.parent / "empty"), "ky-lrc")
    assert empty.status == "partial" and len(empty.errors) == 8
