"""K-468: the fiscal notes a Kansas bill_status row names (decision 0521).

Each version of a bill in the API's `bill_status` answer has `associated_documents`; its
`fiscal_note` is the Division of the Budget's note. The supplemental note beside it is the
Revisor's summary and is left out.

Fixtures: the recorded API answers (fixtures/ks_kslegislature). No test calls the API (rule 14).
"""

from __future__ import annotations

import gzip
import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import fast.test_k123_ks_db as ks_db
import pytest
from fast.kit import ReplayHttp, count, run_events, run_kind
from kestrel_ingest.adapters.ks_kslegislature import parse
from kestrel_ingest.adapters.ks_kslegislature.fiscal import fiscal_links
from kestrel_ingest.fiscal import link_fill
from kestrel_ingest.pipeline.normalize import canonical_json, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.snapshot import FiscalLinkSnap
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).parent / "fixtures" / "ks_kslegislature"
B = "b2025_26"
DOWNLOAD = "https://kslegislature.gov/bills/download/?apn=b2025_26/ds_docs_li"


def rows() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for f in sorted(FIXTURES.glob("bills-*.json.gz")):
        for row in json.loads(gzip.decompress(f.read_bytes()))["results"]:
            out[row["BILLNO"]] = row
    return out


def detail(billno: str) -> dict[str, Any]:
    doc = json.loads(gzip.decompress((FIXTURES / f"bill-{billno}.json.gz").read_bytes()))
    return doc["results"][0]  # type: ignore[no-any-return]


def note(folder: str, stem: str | None = None, version: str = "As introduced") -> FiscalLinkSnap:
    key = f"{B}/{folder}" + (f"/{stem}" if stem else "")
    return FiscalLinkSnap(
        source="ks-dob",
        source_key=key,
        title="Fiscal note",
        url=f"{DOWNLOAD}/{folder}/{stem or folder}.pdf",
        version_key=version,
    )


def test_the_introduced_versions_note_is_keyed_by_its_folder() -> None:
    assert fiscal_links(detail("HB2760")) == (note("fisc_note_hb2760_00_0000"),)
    assert parse.bill_snapshot(detail("SB430"), B).fiscal_links == (
        note("fisc_note_sb430_00_0000"),
    )


def test_a_note_on_an_amended_version_carries_that_version() -> None:
    assert fiscal_links(rows()["SB85"]) == (
        note("fisc_note_sb85_00_0000"),
        note(
            "fisc_note_sb85_01_0000",
            version="As Amended by Senate Committee on Government Efficiency",
        ),
    )


def test_a_file_named_apart_from_its_folder_keeps_its_name_and_a_repeat_is_taken_once() -> None:
    every = rows()
    assert fiscal_links(every["SB316"]) == (
        note("fisc_note_sb316_00_0000_2versions", "fisc_note_sb316_00_0000_1st_version"),
    )
    # HB 2299 lists one note under two versions: it is the earlier version's.
    assert fiscal_links(every["HB2299"]) == (
        note("fisc_note_hb2299_01_0000", "fisc_note_hb2299_00_0000"),
    )


def test_supplemental_notes_and_bill_texts_are_not_fiscal_notes() -> None:
    row = detail("HB2760")
    docs = [v.get("associated_documents") or {} for v in row["versions"]]
    assert any("supp_note" in d for d in docs)
    for link in fiscal_links(row):
        assert "/fisc_note_" in link.url and "supp_note" not in link.url
    every = rows()
    with_notes = sum(1 for r in every.values() if fiscal_links(r))
    assert (len(every), with_notes) == (1483, 1324)


def test_a_bill_without_a_note_hashes_as_before() -> None:
    every = rows()
    for billno in ("HB2007", "HB2082"):
        snap = parse.bill_snapshot(every[billno], B)
        assert snap.fiscal_links == ()
        assert b"fiscal_links" not in canonical_json(normalize(snap))
    assert b"fiscal_links" in canonical_json(normalize(parse.bill_snapshot(detail("HB2760"), B)))


# --- the fill: the bills the adapter already holds ----------------------------------------------


def packages(db: Any) -> list[tuple[str, ...]]:
    cur = db.cursor()
    cur.execute(
        "select source, source_key, parse_status from core.fiscal_note_packages"
        " where source = 'ks-dob' order by source_key"
    )
    out = [tuple(r) for r in cur.fetchall()]
    db.commit()
    return out


def test_the_fill_reads_the_stored_pages_silently_and_once(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Production as it stands: the bills were read before K-468 took the fiscal notes. The
    # backfill writes the kept bills from the list pages, and the next run reads the three that
    # died again (rows stored under their page's URL, newer than the page).
    ks_db.in_session(conn)
    with monkeypatch.context() as m:
        m.setattr(parse, "fiscal_links", lambda row: ())
        first = ks_db.backfill(conn, store)
        assert first is not None and first.status == "succeeded", first and first.errors
        then = ks_db.MAY5 + timedelta(minutes=5)
        second = ks_db.run(conn, ReplayHttp(ks_db.routes()), store, then)
        assert second is not None and second.status == "succeeded", second.errors
    assert packages(conn) == []
    events = count(conn, "select count(*) from core.bill_events")

    dry = link_fill.run_fill(conn, store, "ks-kslegislature", dry_run=True)
    assert dry.counts["bills_with_payload"] == 4 and dry.counts["bills_with_note"] == 4
    assert packages(conn) == []

    result = link_fill.run_fill(conn, store, "ks-kslegislature")
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    assert packages(conn) == [
        ("ks-dob", f"{B}/fisc_note_{n}_00_0000", "link_only")
        for n in ("hb2760", "hb2762", "hb2767", "sb430")
    ]
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events

    again = link_fill.run_fill(conn, store, "ks-kslegislature")
    assert again.counts["packages_written"] == 0 and len(packages(conn)) == 4

    # The raw store only (rule 3): a store that lost the pages is an error, not a fetch.
    empty = link_fill.run_fill(conn, LocalRawStore(store.root.parent / "empty"), "ks-kslegislature")
    assert empty.status == "partial" and empty.counts["bills_with_payload"] == 0
