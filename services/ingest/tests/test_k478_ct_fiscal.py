"""K-478: the Office of Fiscal Analysis notes the CGA's FTP fiscal note folder lists (decision
0530).

The adapter already lists the newest session's bill text folders on `ftp.cga.ct.gov`; it now also
lists `/<year>/fn/pdf/` and links each note to the bill its file name names, on www.cga.ct.gov.
A note on a file copy names its File No. ('2025HB-05002-R000222-FN.pdf'), one on a later text
names the text's revision ('R01'). Only the session's own files are linked: on 2026-12-04 the
CGA's `/2026/fn/pdf/` holds the 2025 files, so the 2026 bills the adapter holds get none.

Fixtures: the NLST of `/2026/fn/pdf/` and the LIST of `/2025/fn/pdf/` recorded 2026-12-04
(tests/fixtures/ct_cga/fn.txt.gz and fn-2025.txt.gz), and the K-146 recording. No test calls the
CGA (rule 14).
"""

from __future__ import annotations

import gzip
from pathlib import Path
from typing import Any

from fast.k478_kit import packages
from fast.kit import assert_silent_backfill, count
from fast.test_k146_ct_db import MAY5, files, raw_rows, session_2026
from fast.test_k146_ct_db import client as ftp_client
from kestrel_ingest.adapters.ct_cga import parse
from kestrel_ingest.adapters.ct_cga.live import run_live
from kestrel_ingest.pipeline.normalize import canonical_json, normalize
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.snapshot import FiscalLinkSnap
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).parent / "fixtures" / "ct_cga"
WWW = "https://www.cga.ct.gov/2025/FN/PDF"


def listing(name: str) -> list[str]:
    return gzip.decompress((FIXTURES / f"{name}.txt.gz").read_bytes()).decode().split()


def test_each_note_is_linked_to_the_bill_its_file_names() -> None:
    notes = parse.fiscal_links(listing("fn-2025"), "2025")
    assert notes["HB05002"] == (
        FiscalLinkSnap(
            source="ct-ofa",
            source_key="2025HB-05002-R000222",
            title="Fiscal Note, File No. 222",
            url=f"{WWW}/2025HB-05002-R000222-FN.pdf",
        ),
        FiscalLinkSnap(
            source="ct-ofa",
            source_key="2025HB-05002-R01",
            title="Fiscal Note (R01)",
            url=f"{WWW}/2025HB-05002-R01-FN.pdf",
            version_key="R01",
        ),
        FiscalLinkSnap(
            source="ct-ofa",
            source_key="2025HB-05002-R010973",
            title="Fiscal Note, File No. 973",
            url=f"{WWW}/2025HB-05002-R010973-FN.pdf",
        ),
    )
    assert [f.title for f in notes["HB05001"]] == ["Fiscal Note, File No. 828", "Fiscal Note (R01)"]
    assert len(notes) == 918 and sum(len(v) for v in notes.values()) == 1208


def test_only_the_sessions_own_files_are_linked_and_bill_texts_are_not_notes() -> None:
    stale = listing("fn")
    assert len(stale) == 1208 and all("/2026/fn/pdf/2025" in p for p in stale)
    assert parse.fiscal_links(stale, "2026") == {}
    texts = listing("tob-h")
    assert parse.fiscal_links(texts, "2026") == {}  # '-HB.PDF', never '-FN.pdf'


def test_the_snapshots_carry_the_notes_and_bills_without_one_hash_as_before() -> None:
    bodies = {n: gzip.decompress((FIXTURES / f"{n}.gz").read_bytes()) for n in parse.DATA_FILES}
    texts = listing("tob-h") + listing("tob-s")
    plain = {s.source_key: s for s in parse.snapshots(parse.read_files(bodies, texts))}
    with_fn = parse.snapshots(parse.read_files(bodies, texts, listing("fn")))
    for snap in with_fn:  # the 2026 folder names no 2026 note
        assert snap.fiscal_links == ()
        assert canonical_json(normalize(snap)) == canonical_json(normalize(plain[snap.source_key]))
    # A note listed for the session goes on its bill only, and into its hash.
    one = [p.replace("2025HB-05001", "2026HB-05001") for p in listing("fn-2025")[:2]]
    linked = {s.source_key: s for s in parse.snapshots(parse.read_files(bodies, texts, one))}
    assert [f.source_key for f in linked["2026/HB05001"].fiscal_links] == [
        "2026HB-05001-R000828",
        "2026HB-05001-R01",
    ]
    assert b"fiscal_links" in canonical_json(normalize(linked["2026/HB05001"]))
    assert sum(len(s.fiscal_links) for s in linked.values()) == 2


def test_the_live_run_lists_the_folder_stores_it_raw_and_writes_no_stale_note(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    session_2026(conn)
    fake = files()
    fake.files = {**fake.files, **{p: (b"%PDF", "20260505180000") for p in listing("fn")}}
    first = run_live(conn, ftp_client(fake), store, now=MAY5)
    assert_silent_backfill(conn, first)
    assert first is not None
    assert "NLST /2026/fn/pdf" in fake.commands
    url = parse.listing_url(2026, "fn")
    assert (
        count(
            conn,
            "select count(*) from ingest.raw_objects where run_id = %s and url = %s",
            first.run_id,
            url,
        )
        == 1
    )
    assert raw_rows(conn, first.run_id) == 5 + 2 + 1 + 8
    assert packages(conn, "ct-ofa") == []
