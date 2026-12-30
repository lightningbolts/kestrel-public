"""K-468: the fiscal notes Pennsylvania's Bill History XML names, and the fill (decision 0521).

The House and Senate Appropriations Committees' notes are listed per printer's number under each
bill's `<supportingDocuments>`. Each becomes one link-only package keyed by its file name. The
fill (`python -m kestrel_ingest.fiscal.link_fill pa-palegis`) reads the stored export, never the
legislature (rule 3), as a silent backfill (rule 5).

Fixtures: the export recorded from palegis.us on 2026-11-26 (tests/fixtures/pa_palegis). No test
calls a live source (rule 14).
"""

from __future__ import annotations

from typing import Any

import pytest
from kestrel_ingest.adapters.pa_palegis import parse as pa_parse
from kestrel_ingest.adapters.pa_palegis.live import run_live
from kestrel_ingest.adapters.pa_palegis.parse import bill_snapshot, history_bills, unzip_history
from kestrel_ingest.fiscal import link_fill
from kestrel_ingest.pipeline.normalize import canonical_json, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.snapshot import FiscalLinkSnap

from fast.kit import count, run_events, run_kind
from fast.test_k108_pa_db import NOW, STAMP, bills_client, read, seed

BASE = "https://www.palegis.us/WU01/LI/BI"


def snaps() -> dict[str, Any]:
    return {
        s.source_key: s
        for s in map(bill_snapshot, history_bills(unzip_history(read("history.zip"))))
    }


def test_each_printers_number_names_its_house_and_senate_notes() -> None:
    hb17 = snaps()["2025-2026/HB 17"]
    assert hb17.fiscal_links == (
        FiscalLinkSnap(
            source="pa-approp",
            source_key="2025-2026/FN/HB0017P0002",
            title="House Fiscal Note",
            url=f"{BASE}/FN/2025/0/HB0017P0002.pdf",
            version_key="PN 2",
        ),
        FiscalLinkSnap(
            source="pa-approp",
            source_key="2025-2026/SFN/HB0017P0002",
            title="Senate Fiscal Note",
            url=f"{BASE}/SFN/2025/0/HB0017P0002.pdf",
            version_key="PN 2",
        ),
    )
    # A bill with notes on two printer's numbers keeps both.
    hb69 = {f.source_key for f in snaps()["2025-2026/HB 69"].fiscal_links}
    assert hb69 == {
        "2025-2026/FN/HB0069P4073",
        "2025-2026/SFN/HB0069P4073",
        "2025-2026/FN/HB0069P3487",
    }


def test_the_fixture_counts_and_a_bill_without_notes_hashes_as_before() -> None:
    all_snaps = snaps()
    with_notes = [k for k, s in all_snaps.items() if s.fiscal_links]
    assert len(with_notes) == 5
    assert sum(len(s.fiscal_links) for s in all_snaps.values()) == 10
    bare = next(s for s in all_snaps.values() if not s.fiscal_links)
    assert b"fiscal_links" not in canonical_json(normalize(bare))


def packages(db: Any) -> list[tuple[Any, ...]]:
    cur = db.cursor()
    cur.execute(
        "select source, source_key, parse_status, version_key from core.fiscal_note_packages"
        " where removed_at is null order by source_key"
    )
    rows = [tuple(r) for r in cur.fetchall()]
    db.commit()
    return rows


def test_the_fill_links_the_stored_bills_silently_and_once(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(conn)
    # Production as it stands: the bills were read before K-468, which left the notes unread.
    with monkeypatch.context() as m:
        m.setattr(pa_parse, "fiscal_links", lambda bill, session: ())
        first = run_live(conn, bills_client(read("history.zip"), STAMP), store, now=NOW)
    assert first is not None and first.status == "succeeded", first and first.errors
    assert packages(conn) == []
    events = count(conn, "select count(*) from core.bill_events")

    dry = link_fill.run_fill(conn, store, "pa-palegis", dry_run=True)
    assert dry.counts["bills_with_note"] == 5 and packages(conn) == []

    result = link_fill.run_fill(conn, store, "pa-palegis")
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    rows = packages(conn)
    assert len(rows) == 10 and {r[2] for r in rows} == {"link_only"}
    assert ("pa-approp", "2025-2026/FN/HB0017P0002", "link_only", "PN 2") in rows
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events

    again = link_fill.run_fill(conn, store, "pa-palegis")
    assert again.counts["packages_written"] == 0 and len(packages(conn)) == 10


def test_the_fill_makes_no_request(conn: Any, store: LocalRawStore) -> None:
    """A store that lost the export is an error, not a fetch (rule 3)."""
    seed(conn)
    run_live(conn, bills_client(read("history.zip"), STAMP), store, now=NOW)
    result = link_fill.run_fill(conn, LocalRawStore(store.root.parent / "empty"), "pa-palegis")
    assert result.status == "partial" and [e["ref"] for e in result.errors] == ["2025_0"]


def test_an_unknown_adapter_is_refused() -> None:
    assert link_fill.main(["xx-nowhere"]) == 2
    with pytest.raises(KeyError):
        link_fill.reader("xx-nowhere")
