"""K-468: the fiscal note a Nebraska bill page names (decision 0521).

The bill page the adapter reads for every bill links, among its extra documents, the Legislative
Fiscal Office's note page (`view_fiscal.php?DocumentID=<id>`). The fixtures are the recorded pages
(fixtures/ne_legislature); no test calls the live source (rule 14).
"""

from __future__ import annotations

from typing import Any

import pytest
from fast.kit import count, run_events, run_kind
from fast.test_k148_ne_db import APR8, at, site
from fast.test_k148_ne_parse import bill, recorded
from kestrel_ingest.adapters.ne_legislature import parse as ne_parse
from kestrel_ingest.adapters.ne_legislature.fiscal import fiscal_links
from kestrel_ingest.adapters.ne_legislature.live import run_live
from kestrel_ingest.adapters.ne_legislature.parse import parse_bill, parse_bill_page, vote_url
from kestrel_ingest.fiscal import link_fill
from kestrel_ingest.pipeline.normalize import canonical_json, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.snapshot import FiscalLinkSnap
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)


def note(document_id: int) -> FiscalLinkSnap:
    return FiscalLinkSnap(
        source="ne-lfo",
        source_key=f"109/{document_id}",
        title="Fiscal Note",
        url=f"https://nebraskalegislature.gov/bills/view_fiscal.php?DocumentID={document_id}",
    )


def test_bill_pages_name_their_fiscal_note_once() -> None:
    # The page prints the link twice (wide and narrow screens): one note.
    assert fiscal_links(bill("LB737"), 109) == (note(63128),)
    assert fiscal_links(bill("LB878"), 109) == (note(63092),)
    assert fiscal_links(bill("LB1050"), 109) == (note(63185),)


def test_bills_without_a_note_have_none() -> None:
    for name in ("LB1237A", "LR508", "LR5CA"):
        assert fiscal_links(bill(name), 109) == (), name


def test_statements_and_text_copies_are_not_notes() -> None:
    page = bill("LB737")
    assert b"PDF/CS/LB737.pdf" in page and b"PDF/SI/LB737.pdf" in page
    assert b"/divisions/fiscal.php" in page  # the site menu's Fiscal Office link
    assert [f.url for f in fiscal_links(page, 109)] == [note(63128).url]


def snapshot(name: str) -> Any:
    page = bill(name)
    votes = {k: recorded(vote_url(k)) for k in parse_bill_page(page).vote_keys}
    return parse_bill(page, votes, 109)


def test_snapshots_carry_the_note_and_a_bill_without_hashes_as_before() -> None:
    assert snapshot("LB737").fiscal_links == (note(63128),)
    bare = snapshot("LR508")
    assert bare.fiscal_links == ()
    assert b"fiscal_links" not in canonical_json(normalize(bare))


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
    # Production as it stands: the bills were read before K-468, which left the notes unread.
    with monkeypatch.context() as m:
        m.setattr(ne_parse, "fiscal_links", lambda page, legislature: ())
        first = run_live(conn, site(APR8), store, now=at(APR8, 18), clock=lambda: 0.0)
    assert first is not None and first.status == "succeeded", first and first.errors
    assert packages(conn) == []
    events = count(conn, "select count(*) from core.bill_events")

    dry = link_fill.run_fill(conn, store, "ne-legislature", dry_run=True)
    assert dry.counts["bills_with_payload"] == 5 and dry.counts["bills_with_note"] == 3
    assert packages(conn) == []

    result = link_fill.run_fill(conn, store, "ne-legislature")
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    assert packages(conn) == [
        ("ne-lfo", f"109/{d}", "link_only", note(d).url) for d in (63092, 63128, 63185)
    ]
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events

    again = link_fill.run_fill(conn, store, "ne-legislature")
    assert again.counts["packages_written"] == 0 and len(packages(conn)) == 3


def test_the_fill_makes_no_request(conn: Any, store: LocalRawStore) -> None:  # noqa: F811
    run_live(conn, site(APR8), store, now=at(APR8, 18), clock=lambda: 0.0)
    empty = LocalRawStore(store.root.parent / "empty")
    result = link_fill.run_fill(conn, empty, "ne-legislature")
    assert result.status == "partial" and len(result.errors) == 5
