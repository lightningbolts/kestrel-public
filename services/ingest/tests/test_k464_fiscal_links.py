"""K-464: fiscal note links that the bill adapters already read (decision 0517).

- Maryland: the bill page the adapter fetches names the Department of Legislative Services'
  "Fiscal and Policy Note" in its Analysis row. Only the note is taken, not the Attorney General's
  letter or a commission report beside it.
- New Jersey: the text database's BILLWP table lists each bill's fiscal estimates (DocType FE),
  which the adapter skipped.
- The normalizer writes each link as one `link_only` core.fiscal_note_packages row keyed by
  (source, source_key): no event, no core.fiscal_notes row, nothing on an unchanged read, and a
  note the source stops naming is marked removed.

Fixtures: the recorded Maryland bill pages (fixtures/md_mgaleg) and New Jersey text database
(fixtures/nj_njleg_bills). No test calls a live source (rule 14).
"""

from __future__ import annotations

import gzip
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from fast import md_kit
from fast.kit import count, run_events, run_kind
from kestrel_ingest.adapters.md_mgaleg import fiscal_fill, live
from kestrel_ingest.adapters.md_mgaleg import parse as md_parse
from kestrel_ingest.adapters.md_mgaleg.fiscal import fiscal_links as md_links
from kestrel_ingest.adapters.nj_njleg.bills import parse_text_zip, session_of
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.normalize import canonical_json, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import start_run
from kestrel_ingest.snapshot import BillSnapshot, FiscalLinkSnap
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).parent / "fixtures"
MD_PAGES = FIXTURES / "md_mgaleg" / "2026RS"
NJ_DB = FIXTURES / "nj_njleg_bills" / "DB2026_TEXT.zip"
MD = "ocd-jurisdiction/country:us/state:md/government"


def md_page(bill: str) -> bytes:
    return gzip.decompress((MD_PAGES / bill / "details.html.gz").read_bytes())


# --- Maryland ----------------------------------------------------------------------------------


def test_maryland_bill_page_names_its_fiscal_and_policy_note() -> None:
    assert md_links(md_page("HB0001"), "2026RS") == (
        FiscalLinkSnap(
            source="md-dls",
            source_key="2026RS/hb0001",
            title="Fiscal and Policy Note (Revised)",
            url="https://mgaleg.maryland.gov/2026RS/fnotes/bil_0001/hb0001.pdf",
            version_key="Revised",
        ),
    )
    # A note filed under another bill's folder number still keys by its own file name.
    (hb14,) = md_links(md_page("HB0014"), "2026RS")
    assert hb14.source_key == "2026RS/hb0014"
    assert hb14.url.endswith("/2026RS/fnotes/bil_0004/hb0014.pdf")


def test_maryland_takes_only_the_note_not_letters_or_reports() -> None:
    (sb1,) = md_links(md_page("SB0001"), "2026RS")  # beside an Attorney General's letter
    assert sb1.title == "Fiscal and Policy Note (Revised)"
    (hj5,) = md_links(md_page("HJ0005"), "2026RS")  # beside a salary commission report
    assert hj5.title == "Fiscal and Policy Note" and hj5.version_key is None


def test_maryland_bill_with_an_empty_analysis_row_has_no_note() -> None:
    assert md_links(md_page("HB0390"), "2026RS") == ()
    assert md_links(md_page("SJ0005"), "2026RS") == ()


def test_maryland_snapshots_carry_the_note() -> None:
    import lzma

    from kestrel_ingest.adapters.md_mgaleg.history import parse_history
    from kestrel_ingest.adapters.md_mgaleg.parse import master_records, snapshot

    records = master_records(lzma.decompress((MD_PAGES / "legislation.json.xz").read_bytes()))
    page = md_page("HB0001")
    snap = snapshot("2026RS", records["HB0001"], parse_history(page), {}, date(2026, 12, 4), page)
    assert [f.source_key for f in snap.fiscal_links] == ["2026RS/hb0001"]


# --- New Jersey --------------------------------------------------------------------------------


def nj_bills() -> dict[str, BillSnapshot]:
    parsed = parse_text_zip(NJ_DB.read_bytes(), session_of(2026))
    return {b.identifier: b for b in parsed.bills}


def test_new_jersey_fiscal_estimates_become_links() -> None:
    bills = nj_bills()
    # One estimate as introduced, one on the first reprint.
    a425, reprint = bills["A 425"].fiscal_links
    assert (reprint.source_key, reprint.title) == ("2026/A0500/425_E2", "Fiscal estimate, 1R")
    assert a425 == FiscalLinkSnap(
        source="nj-ols",
        source_key="2026/A0500/425_E1",
        title="Fiscal estimate, as introduced",
        url="https://pub.njleg.gov/Bills/2026/A0500/425_E1.HTM",
        version_key="as introduced",
        published_on=date(2026, 8, 7),
    )
    with_notes = {k for k, b in bills.items() if b.fiscal_links}
    assert len(with_notes) >= 10
    # Committee statements, floor statements and vetoes are not fiscal notes.
    for b in bills.values():
        assert all(f.source_key.rsplit("_", 1)[1].startswith("E") for f in b.fiscal_links)


def test_new_jersey_bill_without_an_estimate_hashes_as_before() -> None:
    bills = nj_bills()
    bare = next(b for b in bills.values() if not b.fiscal_links)
    assert b"fiscal_links" not in canonical_json(normalize(bare))


# --- the normalizer ----------------------------------------------------------------------------


def snap(*links: FiscalLinkSnap) -> BillSnapshot:
    return BillSnapshot(
        source="md-mgaleg",
        source_key="2026RS/HB0001",
        jurisdiction_id=MD,
        session_identifier="2026",
        bill_type="HB",
        base_number=1,
        identifier="HB 1",
        origin_chamber_id="md-lower",
        title="Cost recovery",
        fiscal_links=links,
    )


NOTE = FiscalLinkSnap(
    source="md-dls",
    source_key="2026RS/hb0001",
    title="Fiscal and Policy Note",
    url="https://mgaleg.maryland.gov/2026RS/fnotes/bil_0001/hb0001.pdf",
)


def packages(db: Any) -> list[tuple[Any, ...]]:
    cur = db.cursor()
    cur.execute(
        "select source, source_key, title, parse_status, status, removed_at is not null,"
        " source_url from core.fiscal_note_packages order by source_key"
    )
    rows = [tuple(r) for r in cur.fetchall()]
    db.commit()
    return rows


def scalar(db: Any, sql: str) -> Any:
    cur = db.cursor()
    cur.execute(sql)
    value = cur.fetchone()[0]
    db.commit()
    return value


def commit(db: Any, s: BillSnapshot) -> Any:
    run_id = start_run(db, "md-mgaleg", MD, "live")
    return commit_snapshot(
        db, s, run_id=run_id, run_kind="live", raw_object_id=None, timezone="America/New_York"
    )


def test_the_normalizer_writes_link_only_packages_without_events(conn: Any) -> None:  # noqa: F811
    ensure_state(conn, "md")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026', '2026 Regular Session', 'regular', true,"
        " '2026-01-14', '2026-04-13')",
        (MD,),
    )
    conn.commit()
    commit(conn, snap(NOTE))
    url = NOTE.url
    assert packages(conn) == [
        ("md-dls", "2026RS/hb0001", "Fiscal and Policy Note", "link_only", "published", False, url)
    ]
    assert scalar(conn, "select count(*) from core.fiscal_notes") == 0
    assert scalar(conn, "select count(*) from core.bill_events where type like 'fiscal%'") == 0
    first_id = scalar(conn, "select package_id from core.fiscal_note_packages")
    assert first_id >= 1_000_000_000

    # The same read again writes nothing.
    again = commit(conn, snap(NOTE))
    assert not again.changed
    assert scalar(conn, "select package_id from core.fiscal_note_packages") == first_id

    # A revised note keeps its row and takes the new label.
    revised = NOTE.model_copy(update={"title": "Fiscal and Policy Note (Revised)"})
    commit(conn, snap(revised))
    assert packages(conn)[0][2] == "Fiscal and Policy Note (Revised)"
    assert scalar(conn, "select package_id from core.fiscal_note_packages") == first_id

    # A note the page stops naming is marked removed, and comes back if it reappears.
    commit(conn, snap())
    assert packages(conn)[0][5] is True
    commit(conn, snap(revised))
    assert packages(conn)[0][5] is False
    assert scalar(conn, "select count(*) from core.bill_events where type like 'fiscal%'") == 0


# --- --fill-fiscal: the bills Maryland's adapter already holds -----------------------------------

OUT = datetime(2026, 11, 20, 15, 0, tzinfo=UTC)  # after sine die: out of session


def test_fill_fiscal_reads_the_stored_pages_silently_and_once(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Production as it stands: the bills were read by the adapter before K-464, which left the
    # Analysis row unread.
    with monkeypatch.context() as m:
        m.setattr(md_parse, "fiscal_links", lambda page, code: ())
        first = live.run_live(conn, md_kit.source(("HB0001", "HB0390")), store, now=OUT)
    assert first is not None and first.status == "succeeded", first and first.errors
    assert packages(conn) == []
    events = count(conn, "select count(*) from core.bill_events")

    dry = fiscal_fill.run_fill(conn, store, dry_run=True)
    assert dry.counts["bills_with_page"] == 2 and dry.counts["bills_with_note"] == 1
    assert packages(conn) == []

    result = fiscal_fill.run_fill(conn, store)
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    assert [p[:4] for p in packages(conn)] == [
        ("md-dls", "2026RS/hb0001", "Fiscal and Policy Note (Revised)", "link_only")
    ]
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events

    again = fiscal_fill.run_fill(conn, store)
    assert again.counts["packages_written"] == 0 and len(packages(conn)) == 1


def test_fill_fiscal_makes_no_request(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    """The fill reads the raw store only (rule 3): a store that lost a page is an error for that
    bill, not a fetch."""
    live.run_live(conn, md_kit.source(("HB0001",)), store, now=OUT)
    empty = LocalRawStore(store.root.parent / "empty")
    result = fiscal_fill.run_fill(conn, empty)
    assert result.status == "partial"
    assert [e["ref"] for e in result.errors] == ["2026RS/HB0001"]
