"""K-477: the fiscal impact statements a Virginia bill history names (decision 0529).

The public history API the adapter reads for every bill attaches "Impact" references to its
events: each version's Fiscal Impact Statement, a PDF on LIS's blob host. The fixtures are the
recorded histories (fixtures/va_lis; `events-98950-20261` added for K-477); no test calls the live
source (rule 14).
"""

from __future__ import annotations

import gzip
import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fast.kit import Recorded, ReplayHttp, count, run_events, run_kind
from kestrel_ingest.adapters.va_lis import parse as va_parse
from kestrel_ingest.adapters.va_lis.fiscal import fiscal_links, history_links
from kestrel_ingest.adapters.va_lis.live import VirginiaAdapter, ensure_session
from kestrel_ingest.adapters.va_lis.parse import VA, events_url, parse_bills_csv, parse_events
from kestrel_ingest.fiscal import link_fill
from kestrel_ingest.pipeline.normalize import canonical_json, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import run_refs
from kestrel_ingest.pipeline.runs import finish_run, start_run
from kestrel_ingest.snapshot import FiscalLinkSnap
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).parent / "fixtures" / "va_lis"
TEXT = "Fiscal Impact Statement from Department of Planning and Budget"
BLOB = "https://lis.blob.core.windows.net/files"
BILLS = {98900: "HB201", 98950: "HB247"}


def read(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def rows(name: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = json.loads(read(name))["LegislationEvents"]
    return found


def statement(name: str, label: str, bill: str, file_id: int, on: date) -> FiscalLinkSnap:
    return FiscalLinkSnap(
        source="va-dpb",
        source_key=f"20261/{name}",
        title=f"{TEXT} ({bill})",
        url=f"{BLOB}/{file_id}.PDF",
        version_key=label,
        published_on=on,
    )


def test_histories_name_each_version_s_statement_once() -> None:
    assert fiscal_links(rows("events-98900-20261.json"), "20261") == (
        statement("HB201F122", "HB201", "HB201", 1087642, date(2026, 1, 14)),
        statement("HB201S1F122", "HB201S1", "HB201", 1171767, date(2026, 2, 22)),
        statement("HB201ERF122", "HB201ER", "HB201", 1191791, date(2026, 3, 3)),
    )
    number, links = history_links(read("events-98950-20261.json"), "20261")
    assert number == "HB247"
    assert [(f.source_key, f.version_key) for f in links] == [
        ("20261/HB247F122", "HB247"),
        ("20261/HB247EF122", "HB247E"),
        ("20261/HB247ERF122", "HB247ER"),
    ]


def test_a_bill_without_a_statement_has_none_and_texts_are_not_statements() -> None:
    for name in ("102475", "102495", "102510"):
        assert fiscal_links(rows(f"events-{name}-20271.json"), "20271") == ()
    links = fiscal_links(rows("events-98900-20261.json"), "20261")
    texts = {t.url for e in parse_events(rows("events-98900-20261.json")) for t in e.texts}
    assert texts and not texts & {f.url for f in links}  # bill texts are versions, not notes


def test_a_statement_from_another_agency_names_it() -> None:
    row = rows("events-98900-20261.json")[0]
    ref = dict(row["BillHistoryReferences"][2])
    ref.update(SponsorName="HB201F778", ReferenceText="Fiscal Impact Statement from Department"
               " of Taxation (HB201)")  # fmt: skip
    links = fiscal_links([{**row, "BillHistoryReferences": [ref]}], "20261")
    assert [f.version_key for f in links] == ["HB201, Department of Taxation"]


def test_snapshots_carry_the_statements_and_a_bill_without_hashes_as_before() -> None:
    bills = parse_bills_csv(read("bills-20261.csv"))
    snap = va_parse.snapshot("20261", bills["HB201"], parse_events(rows("events-98900-20261.json")))
    assert [f.source_key for f in snap.fiscal_links] == [
        "20261/HB201F122",
        "20261/HB201S1F122",
        "20261/HB201ERF122",
    ]
    bills27 = parse_bills_csv(read("bills-20271.csv"))
    bare = va_parse.snapshot(
        "20271", bills27["SB842"], parse_events(rows("events-102475-20271.json"))
    )
    assert bare.fiscal_links == ()
    assert b"fiscal_links" not in canonical_json(normalize(bare))


def packages(db: Any) -> list[tuple[Any, ...]]:
    cur = db.cursor()
    cur.execute(
        "select source, source_key, parse_status, version_key from core.fiscal_note_packages"
        " order by source_key"
    )
    out = [tuple(r) for r in cur.fetchall()]
    db.commit()
    return out


def read_bills(db: Any, raw: LocalRawStore) -> None:
    """HB 201 and HB 247 as the adapter reads them, in a backfill run."""
    ensure_session(db, "20261")
    http = ReplayHttp(
        {events_url(i, "20261"): Recorded(read(f"events-{i}-20261.json")) for i in BILLS}
    )
    adapter = VirginiaAdapter(http, "20261", parse_bills_csv(read("bills-20261.csv")))
    run_id = start_run(db, "va-lis", VA, "backfill")
    result = run_refs(
        db,
        adapter,
        raw,
        run_id,
        "backfill",
        [adapter.ref(i, n) for i, n in BILLS.items()],
        timezone="America/New_York",
    )
    finish_run(db, run_id, "succeeded", dict(result.counts), result.errors)
    assert not result.errors, result.errors


def test_the_fill_links_the_stored_histories_silently_and_once(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Production as it stands: the bills were read before K-477, which left the statements.
    with monkeypatch.context() as m:
        m.setattr(va_parse, "links", lambda found, session: ())
        read_bills(conn, store)
    assert packages(conn) == []
    events = count(conn, "select count(*) from core.bill_events")

    dry = link_fill.run_fill(conn, store, "va-lis", dry_run=True)
    assert dry.counts["bills_with_payload"] == 2 and dry.counts["bills_with_note"] == 2
    assert packages(conn) == []

    result = link_fill.run_fill(conn, store, "va-lis")
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    assert [p[1] for p in packages(conn)] == [
        "20261/HB201ERF122",
        "20261/HB201F122",
        "20261/HB201S1F122",
        "20261/HB247EF122",
        "20261/HB247ERF122",
        "20261/HB247F122",
    ]
    assert {(p[0], p[2]) for p in packages(conn)} == {("va-dpb", "link_only")}
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events

    again = link_fill.run_fill(conn, store, "va-lis")
    assert again.counts["packages_written"] == 0 and len(packages(conn)) == 6


def test_the_fill_makes_no_request(conn: Any, store: LocalRawStore) -> None:  # noqa: F811
    read_bills(conn, store)
    empty = LocalRawStore(store.root.parent / "empty")
    result = link_fill.run_fill(conn, empty, "va-lis")
    assert result.status == "partial" and len(result.errors) == 2
