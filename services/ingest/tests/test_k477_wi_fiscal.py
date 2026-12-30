"""K-477: the fiscal estimates a Wisconsin bill page names (decision 0529).

The proposal page the adapter reads for every bill links, once an estimate has been received,
the bill's "Fiscal Estimates and Reports" list on docs.legis.wisconsin.gov. The fixtures are the
recorded pages (fixtures/wi_legis); no test calls the live source (rule 14).
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from fast import wi_fixtures as wi
from fast.kit import count, run_events, run_kind
from fast.test_k129_wi_db import backfill
from kestrel_ingest.adapters.wi_legis import parse as wi_parse
from kestrel_ingest.adapters.wi_legis.fiscal import fiscal_links
from kestrel_ingest.fiscal import link_fill
from kestrel_ingest.pipeline.normalize import canonical_json, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.snapshot import FiscalLinkSnap
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)


def estimates(code: str, received: date) -> FiscalLinkSnap:
    return FiscalLinkSnap(
        source="wi-lrb",
        source_key=f"2025/REG/{code}",
        title="Fiscal Estimates and Reports",
        url=f"https://docs.legis.wisconsin.gov/document/fiscalestimates/2025/REG/{code}",
        published_on=received,
    )


def test_bill_pages_link_their_fiscal_estimates() -> None:
    assert fiscal_links(wi.raw("ab3.html")) == (estimates("AB3", date(2025, 2, 6)),)
    # Two estimates received: the list is one link, dated by the first.
    assert fiscal_links(wi.raw("ab604.html")) == (estimates("AB604", date(2025, 11, 18)),)
    assert fiscal_links(wi.raw("sb929.html")) == (estimates("SB929", date(2026, 2, 10)),)


def test_a_bill_without_an_estimate_has_none_and_other_documents_are_not_estimates() -> None:
    assert fiscal_links(wi.raw("ab905.html")) == ()
    assert fiscal_links(wi.raw("ar15.html")) == ()
    page = wi.raw("ab3.html")
    assert b"/document/proposaltext/2025/REG/AB3" in page and b"ROCP" in page
    assert [f.url for f in fiscal_links(page)] == [estimates("AB3", date(2025, 2, 6)).url]


def test_snapshots_carry_the_estimates_and_a_bill_without_hashes_as_before() -> None:
    page = wi_parse.proposal_page(wi.raw("sb18.html"), wi.ref("sb18"))
    assert [f.source_key for f in page.fiscal] == ["2025/REG/SB18"]
    bare = wi_parse.proposal_page(wi.raw("ab905.html"), wi.ref("ab905"))
    snap = wi_parse.snapshot(2025, bare, {})
    assert snap.fiscal_links == ()
    assert b"fiscal_links" not in canonical_json(normalize(snap))


def packages(db: Any) -> list[tuple[Any, ...]]:
    cur = db.cursor()
    cur.execute(
        "select source, source_key, parse_status from core.fiscal_note_packages order by source_key"
    )
    rows = [tuple(r) for r in cur.fetchall()]
    db.commit()
    return rows


def test_the_fill_links_the_stored_pages_silently_and_once(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Production as it stands: the bills were read before K-477, which left the link unread.
    with monkeypatch.context() as m:
        m.setattr(wi_parse, "fiscal_links", lambda body: ())
        first = backfill(conn, store)
    assert first is not None and first.status == "succeeded", first and first.errors
    assert packages(conn) == []
    events = count(conn, "select count(*) from core.bill_events")

    dry = link_fill.run_fill(conn, store, "wi-legis", dry_run=True)
    assert dry.counts["bills_with_payload"] == 10 and dry.counts["bills_with_note"] == 9
    assert packages(conn) == []

    result = link_fill.run_fill(conn, store, "wi-legis")
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    keys = [p[1] for p in packages(conn)]
    assert len(keys) == 9 and "2025/REG/AB905" not in keys and "2025/REG/AB3" in keys
    assert {p[0] for p in packages(conn)} == {"wi-lrb"}
    assert {p[2] for p in packages(conn)} == {"link_only"}
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events

    again = link_fill.run_fill(conn, store, "wi-legis")
    assert again.counts["packages_written"] == 0 and len(packages(conn)) == 9


def test_the_fill_makes_no_request(conn: Any, store: LocalRawStore) -> None:  # noqa: F811
    backfill(conn, store)
    empty = LocalRawStore(store.root.parent / "empty")
    result = link_fill.run_fill(conn, empty, "wi-legis")
    assert result.status == "partial" and len(result.errors) == 10
