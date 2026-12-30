"""K-468: the fiscal notes a Missouri House bill file names (decision 0521).

The House XML the adapter reads for every House bill lists one `<FiscalNote>` per note the
Oversight Division prepared, one per bill version that had one, sometimes a corrected one beside
the original. The adapter links them (link only, nothing more fetched), each with the bill version
whose LR number it carries. Senate bills carry none: their notes sit behind a request the adapter
does not make. The fill gives the House bills the adapter already holds their notes from the
stored files, silently and once.

Fixtures: the recorded K-126 payloads (tests/fixtures/mo_legislature), replayed as in
`fast.test_k126_mo_db`. No test calls a live source (rule 14).
"""

from __future__ import annotations

import gzip
import re
from pathlib import Path
from typing import Any

import pytest
from fast.kit import count, run_events, run_kind
from fast.test_k126_mo_db import HOUSE, MAY14, backfill, mo  # noqa: F401  (pytest fixture)
from kestrel_ingest.adapters.mo_legislature import parse as mo_parse
from kestrel_ingest.adapters.mo_legislature.fiscal import fiscal_links
from kestrel_ingest.adapters.mo_legislature.parse import BillRef, _xml, parse_house_bill
from kestrel_ingest.fiscal import link_fill
from kestrel_ingest.pipeline.normalize import canonical_json, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.snapshot import FiscalLinkSnap
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).parent / "fixtures" / "mo_legislature"
FIS = "https://documents.house.mo.gov/billtracking/bills261/fiscal/fispdf"


def body(number: int) -> bytes:
    return gzip.decompress((FIXTURES / f"house-HB{number}.gz").read_bytes())


def links(number: int) -> tuple[FiscalLinkSnap, ...]:
    info = _xml(body(number)).find("BillInformation")
    assert info is not None
    return fiscal_links(info, 2026)


def test_a_house_bill_names_a_note_per_version() -> None:
    notes = links(2292)
    assert notes[0] == FiscalLinkSnap(
        source="mo-oversight",
        source_key="2026/4920H.02I.ORG",
        title="Fiscal Note (Introduced)",
        url=f"{FIS}/4920H.02I.ORG.pdf",
        version_key="Introduced",
    )
    assert [(f.source_key, f.version_key) for f in notes] == [
        ("2026/4920H.02I.ORG", "Introduced"),
        ("2026/4920H.03C.ORG", "House Committee Substitute"),
        ("2026/4920H.03P.ORG", "Perfected"),
        ("2026/4920S.05C.ORG", "Senate Committee Substitute"),
        # No bill text has this LR number: the code stays in the title, no version.
        ("2026/4920S.10A.ORG", None),
        ("2026/4920S.10T.ORG", "Truly Agreed and Finally Passed"),
    ]
    assert notes[4].title == "Fiscal Note (4920S.10A)"


def test_a_corrected_note_is_its_own_link() -> None:
    notes = {f.source_key: f for f in links(1840)}
    assert len(notes) == 7
    corrected = notes["2026/4186S.07F.COR"]
    assert corrected.title == "Fiscal Note (Senate Substitute (Senate Floor Substitute)), corrected"
    assert corrected.version_key == "Senate Substitute (Senate Floor Substitute)"
    assert notes["2026/4186S.07F.ORG"].url == f"{FIS}/4186S.07F.ORG.pdf"


def test_ten_of_twenty_two_house_files_name_notes_and_only_notes() -> None:
    with_notes = {ref.number: links(ref.number) for ref in HOUSE if links(ref.number)}
    assert sorted(with_notes) == [1740, 1840, 2097, 2292, 2372, 2397, 2508, 2576, 2636, 3231]
    for notes in with_notes.values():
        assert all("/fiscal/fispdf/" in f.url for f in notes)  # never a bill text
    assert links(2002) == ()


def test_the_snapshot_carries_the_notes_and_a_file_without_one_hashes_as_before() -> None:
    snap = parse_house_bill(2026, BillRef("HB", 2292), body(2292))
    assert len(snap.fiscal_links) == 6
    bare = parse_house_bill(2026, BillRef("HB", 2002), body(2002))
    assert bare.fiscal_links == ()
    assert b"fiscal_links" not in canonical_json(normalize(bare))
    cut = re.sub(rb"<FiscalNote>.*?</FiscalNote>", b"", body(2292), flags=re.S)
    plain = parse_house_bill(2026, BillRef("HB", 2292), cut)
    assert b"fiscal_links" not in canonical_json(normalize(plain))


# --- the fill: the House bills the adapter already holds ----------------------------------------


def packages(db: Any) -> list[tuple[Any, ...]]:
    cur = db.cursor()
    cur.execute(
        "select source, source_key, parse_status from core.fiscal_note_packages order by source_key"
    )
    rows = [tuple(r) for r in cur.fetchall()]
    db.commit()
    return rows


def test_the_fill_reads_the_stored_files_silently_and_once(
    mo: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Production as it stands: the bills were read before K-468 linked their notes.
    with monkeypatch.context() as m:
        m.setattr(mo_parse, "fiscal_links", lambda info, year: ())
        backfill(mo, store, MAY14)
    assert packages(mo) == []
    events = count(mo, "select count(*) from core.bill_events")
    total = sum(len(links(ref.number)) for ref in HOUSE)

    dry = link_fill.run_fill(mo, store, "mo-legislature", dry_run=True)
    assert dry.counts["bills_with_payload"] == len(HOUSE)  # Senate bills are not read
    assert dry.counts["bills_with_note"] == 10
    assert packages(mo) == []

    result = link_fill.run_fill(mo, store, "mo-legislature")
    assert result.status == "succeeded", result.errors
    assert run_kind(mo, result.run_id) == "backfill"
    written = packages(mo)
    assert len(written) == total
    assert ("mo-oversight", "2026/4920H.02I.ORG", "link_only") in written
    assert run_events(mo, result.run_id) == []
    assert count(mo, "select count(*) from core.bill_events") == events

    again = link_fill.run_fill(mo, store, "mo-legislature")
    assert again.counts["packages_written"] == 0 and len(packages(mo)) == total
