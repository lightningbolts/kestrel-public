"""PDFs that print no margin line numbers (decision 0077), from recorded Oregon documents.

Oregon's enrolled bills and resolutions print no line numbers, so the numbered reading finds no
line and the text job used to fail them for good. The plain reading keeps their text with no
line table. A scanned amendment with no text layer is read by OCR (decision 0103).
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.http import Response
from kestrel_ingest.identity import WA
from kestrel_ingest.jobs import PermanentJobError
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import start_run
from kestrel_ingest.text.fetch import fetch_text
from kestrel_ingest.text.pdf_lines import extract, extract_plain
from PIL import Image

from .conftest import FixtureFetcher
from .test_text_jobs import _load_bill, _rows, _versions

OR_FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "or_text"


def _pdf(name: str) -> bytes:
    return (OR_FIXTURES / f"{name}.pdf").read_bytes()


def test_an_enrolled_oregon_bill_has_no_numbered_lines_and_plain_text() -> None:
    body = _pdf("HB4022-Enrolled")
    assert extract(body).lines == ()
    text = extract_plain(body)
    assert text.lines == ()
    assert text.page_count == 2
    paragraphs = text.text.split("\n")
    assert paragraphs[0] == "83rd OREGON LEGISLATIVE ASSEMBLY--2026 Regular Session"
    assert "Relating to children’s literacy." in paragraphs
    # A paragraph that wraps in the PDF reads as one paragraph.
    assert (
        "(b) Encouraging children from birth to five years of age to develop a deep love of"
        " reading and learning; and"
    ) in paragraphs
    # The running footer and the signature dot leaders are gone.
    assert "Page 1" not in text.text and "Page 2" not in text.text
    assert "....." not in text.text


def test_an_enrolled_resolution_reads_to_its_last_signature() -> None:
    text = extract_plain(_pdf("SCR209-Enrolled"))
    assert text.text.startswith("83rd OREGON LEGISLATIVE ASSEMBLY--2026 Regular Session\n")
    assert "Be It Resolved by the Legislative Assembly of the State of Oregon:" in text.text
    assert text.text.endswith("Julie Fahey, Speaker of House")


def test_a_scanned_amendment_has_no_text() -> None:
    assert extract_plain(_pdf("amendment-30588")).text == ""


class _Serving(FixtureFetcher):
    """Serves one recorded Oregon PDF for every URL."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.body = _pdf(name)

    def get(self, url: str) -> Any:
        self.requests.append(url)
        return Response(url, 200, "application/pdf", self.body)


def test_a_version_with_no_margin_numbers_stores_its_text_and_no_line_table(
    conn: Any, store: LocalRawStore
) -> None:
    _load_bill(conn, store)
    vid = _versions(conn)["1128"]
    run_id = start_run(conn, "bill-text", WA, "live")
    result = fetch_text(conn, store, _Serving("HB4022-Enrolled"), run_id, vid)
    assert result.fetched and result.lines == 0
    [(sha, pages)] = _rows(
        conn, "select text_sha256, page_count from core.bill_versions where id = %s", (vid,)
    )
    assert sha is not None and pages == 2
    assert _rows(
        conn, "select count(*) from core.bill_version_line_maps where version_id = %s", (vid,)
    ) == [(0,)]
    # Sections split the text as for any version, and its summary job follows.
    assert _rows(
        conn, "select count(*) > 0 from core.bill_version_sections where version_id = %s", (vid,)
    ) == [(True,)]
    jobs = [
        json.loads(p) if isinstance(p, str) else p
        for (p,) in _rows(conn, "select payload from ingest.jobs where kind = 'summarize'")
    ]
    assert {"version_id": vid} in jobs


def test_a_pdf_with_no_text_layer_reads_by_ocr(conn: Any, store: LocalRawStore) -> None:
    """The scanned amendment is read by OCR now (decision 0103) and marked as OCR text."""
    _load_bill(conn, store)
    vid = _versions(conn)["1128"]
    run_id = start_run(conn, "bill-text", WA, "live")
    assert fetch_text(conn, store, _Serving("amendment-30588"), run_id, vid).fetched
    assert _rows(conn, "select text_from_ocr from core.bill_versions where id = %s", (vid,)) == [
        (True,)
    ]


def test_a_blank_scan_still_fails_for_good(conn: Any, store: LocalRawStore) -> None:
    """A PDF with no text layer and nothing OCR can read stores no text."""
    blank = io.BytesIO()
    Image.new("L", (850, 1100), 255).save(blank, "PDF")  # one white scanned page
    _load_bill(conn, store)
    vid = _versions(conn)["1128"]
    run_id = start_run(conn, "bill-text", WA, "live")
    fetcher = _Serving("amendment-30588")
    fetcher.body = blank.getvalue()
    with pytest.raises(PermanentJobError, match="no text OCR can read"):
        fetch_text(conn, store, fetcher, run_id, vid)
    assert _rows(conn, "select text_sha256 from core.bill_versions where id = %s", (vid,)) == [
        (None,)
    ]


def test_an_unnumbered_pdf_clears_the_line_table_of_an_earlier_numbered_one(
    conn: Any, store: LocalRawStore
) -> None:
    """A version whose numbered PDF is replaced by one with no margin numbers keeps no line table
    from the old PDF, so no diff or draft cites lines the new text does not have."""
    _load_bill(conn, store)
    vid = _versions(conn)["1128"]
    run_id = start_run(conn, "bill-text", WA, "live")
    assert fetch_text(conn, store, FixtureFetcher(), run_id, vid).lines > 0
    cur = conn.cursor()
    cur.execute("update core.bill_versions set text_sha256 = null where id = %s", (vid,))
    conn.commit()
    fetch_text(conn, store, _Serving("HB4022-Enrolled"), run_id, vid)
    assert _rows(
        conn, "select count(*) from core.bill_version_line_maps where version_id = %s", (vid,)
    ) == [(0,)]


def test_a_retired_illinois_host_is_fetched_from_www() -> None:
    from kestrel_ingest.text.fetch import quote_url

    old = "https://beta.ilga.gov/documents/legislation/103/SB/PDF/10300SB1740.pdf"
    assert quote_url(old) == "https://www.ilga.gov/documents/legislation/103/SB/PDF/10300SB1740.pdf"
    wa = "https://lawfilesext.leg.wa.gov/biennium/2025-26/Pdf/Bills/House Bills/1000.pdf"
    assert quote_url(wa) == wa.replace(" ", "%20")
