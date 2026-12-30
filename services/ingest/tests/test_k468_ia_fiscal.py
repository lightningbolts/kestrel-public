"""K-468: the fiscal notes an Iowa bill history names (decision 0521).

The history page the adapter reads for every bill prints each Legislative Services Agency note as
a dated 'Fiscal note.' row of the bill's own action table, linked to a PDF. The fixtures are the
recorded pages (fixtures/ia_legis); no test calls the live source (rule 14).
"""

from __future__ import annotations

import gzip
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fast.kit import ReplayHttp, count, run_events, run_kind
from fast.test_k131_ia_legis_db import at, prepare, recorded
from kestrel_ingest.adapters.ia_legis import parse as ia_parse
from kestrel_ingest.adapters.ia_legis.fiscal import fiscal_links
from kestrel_ingest.adapters.ia_legis.live import run_live
from kestrel_ingest.adapters.ia_legis.parse import bill_name, parse_history, snapshot
from kestrel_ingest.fiscal import link_fill
from kestrel_ingest.pipeline.normalize import canonical_json, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.snapshot import FiscalLinkSnap
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).parent / "fixtures" / "ia_legis"


def history(bill: str) -> bytes:
    return gzip.decompress((FIXTURES / f"history-{bill}.html.gz").read_bytes())


def note(file_id: str, day: date) -> FiscalLinkSnap:
    return FiscalLinkSnap(
        source="ia-lsa",
        source_key=f"91/FN/{file_id}",
        title="Fiscal note",
        url=f"https://www.legis.iowa.gov/docs/publications/FN/{file_id}.pdf",
        published_on=day,
    )


def test_history_pages_name_their_fiscal_notes() -> None:
    assert fiscal_links(history("HF2801"), 91) == (
        note("1616835", date(2026, 10, 2)),
        note("1616857", date(2026, 11, 2)),
    )
    assert fiscal_links(history("SF2508"), 91) == (note("1616829", date(2026, 10, 2)),)


def test_a_bill_without_a_linked_note_has_none() -> None:
    # HSB 785's page prints 'Fiscal note.' rows only in the related bill's history, unlinked.
    assert fiscal_links(history("HSB785"), 91) == ()


def test_journal_and_signed_bill_links_are_not_notes() -> None:
    links = fiscal_links(history("HF2801"), 91)
    assert all("/docs/publications/FN/" in f.url for f in links)
    assert b"HJNL" in history("HF2801")  # the page links journals, which are left out


def test_snapshots_carry_the_notes_and_a_bill_without_hashes_as_before() -> None:
    hf = bill_name("HF2801")
    snap = snapshot(parse_history(history("HF2801"), hf), (), 91, history("HF2801"))
    assert [f.source_key for f in snap.fiscal_links] == ["91/FN/1616835", "91/FN/1616857"]
    hsb = bill_name("HSB785")
    bare = snapshot(parse_history(history("HSB785"), hsb), (), 91, history("HSB785"))
    assert bare.fiscal_links == ()
    assert b"fiscal_links" not in canonical_json(normalize(bare))
    # Without the page (an older caller), the snapshot is as it was.
    assert snapshot(parse_history(history("HF2801"), hf), (), 91).fiscal_links == ()


def packages(db: Any) -> list[tuple[Any, ...]]:
    cur = db.cursor()
    cur.execute(
        "select source, source_key, parse_status, source_url from core.fiscal_note_packages"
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
    prepare(conn)
    # Production as it stands: the bills were read before K-468, which left the notes unread.
    with monkeypatch.context() as m:
        m.setattr(ia_parse, "fiscal_links", lambda page, ga: ())
        first = run_live(conn, ReplayHttp(recorded()), store, now=at(18))
    assert first is not None and first.status == "succeeded", first and first.errors
    assert packages(conn) == []
    events = count(conn, "select count(*) from core.bill_events")

    dry = link_fill.run_fill(conn, store, "ia-legis", dry_run=True)
    assert dry.counts["bills_with_payload"] == 3 and dry.counts["bills_with_note"] == 2
    assert packages(conn) == []

    result = link_fill.run_fill(conn, store, "ia-legis")
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    assert [p[:3] for p in packages(conn)] == [
        ("ia-lsa", "91/FN/1616829", "link_only"),
        ("ia-lsa", "91/FN/1616835", "link_only"),
        ("ia-lsa", "91/FN/1616857", "link_only"),
    ]
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events

    again = link_fill.run_fill(conn, store, "ia-legis")
    assert again.counts["packages_written"] == 0 and len(packages(conn)) == 3


def test_the_fill_makes_no_request(conn: Any, store: LocalRawStore) -> None:  # noqa: F811
    prepare(conn)
    run_live(conn, ReplayHttp(recorded()), store, now=at(18))
    empty = LocalRawStore(store.root.parent / "empty")
    result = link_fill.run_fill(conn, empty, "ia-legis")
    assert result.status == "partial" and len(result.errors) == 3
