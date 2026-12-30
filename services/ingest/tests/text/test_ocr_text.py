"""Scanned PDFs read by OCR (decision 0103), from recorded Massachusetts scans.

Some Massachusetts bills are letters or reports, printed, signed, and scanned, with no text
layer. The text job reads them by OCR: it renders each page with pypdfium2 and reads it with
Tesseract. OCR misreads characters, so its text is marked, and no diff or "what changed" summary
is made from it.

HD6027 (194th) is two pages of JBIG2 images; HD5236 (194th) is one JPEG page.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import pytest
from kestrel_ingest.http import Response
from kestrel_ingest.jobs import PermanentJobError
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.text import ocr
from kestrel_ingest.text.fetch import diff_pair, read_text
from kestrel_ingest.text.ocr import OcrUnavailable, extract_ocr, paragraphs
from kestrel_ingest.text.worker import run

from .conftest import FakeModel, FixtureFetcher
from .test_text_jobs import _load_bill, _rows, _versions

MA_SCANS = Path(__file__).resolve().parent.parent / "fixtures" / "ma_scan_text"


def _scan(name: str) -> bytes:
    return (MA_SCANS / f"{name}.pdf").read_bytes()


def test_a_jbig2_scan_reads_by_ocr_with_no_line_table() -> None:
    text = extract_ocr(_scan("194_HD6027"))
    assert text.ocr and text.lines == () and text.page_count == 2
    assert (
        "During calendar year 2025, this office made no applications for wiretap warrants"
        " pursuant to Chapter 272 s 99 of the General Laws."
    ) in text.text.split("\n")
    # One letter to each clerk, one a page.
    assert "Clerk of the Massachusetts State Senate State House" in text.text
    assert "Clerk of the Massachusetts House of Representatives State House" in text.text


def test_a_pdf_with_no_text_layer_falls_back_to_ocr() -> None:
    url = "https://malegislature.gov/Bills/194/HD5236.pdf"
    text = read_text(url, _scan("194_HD5236"), "application/pdf")
    assert text.ocr and text.lines == () and text.page_count == 1
    assert "drug rehabilitation, drug education" in text.text


def test_a_text_layer_is_never_read_by_ocr() -> None:
    oregon = Path(__file__).resolve().parent.parent / "fixtures" / "or_text"
    text = read_text(
        "https://example.test/a.pdf", (oregon / "HB4022-Enrolled.pdf").read_bytes(), None
    )
    assert not text.ocr


def test_tesseract_blocks_join_into_paragraphs() -> None:
    page = "Section 1. The office shall re-\nport each year.\n\n  x \n\nDear  Mr.   Hurley:\n"
    assert paragraphs(page) == [
        "Section 1. The office shall re-port each year.",
        "Dear Mr. Hurley:",
    ]


def test_a_host_with_no_tesseract_fails_the_attempt_not_the_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing program is the host's fault, so the job retries rather than failing for good."""
    monkeypatch.setattr(ocr.shutil, "which", lambda _name: None)
    with pytest.raises(OcrUnavailable):
        extract_ocr(_scan("194_HD6027"))
    assert not issubclass(OcrUnavailable, PermanentJobError)


def test_a_scan_over_the_page_limit_fails_for_good(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ocr, "MAX_PAGES", 1)
    with pytest.raises(PermanentJobError, match="OCR limit"):
        extract_ocr(_scan("194_HD6027"))


class _ScanFor(FixtureFetcher):
    """Serves the recorded HB 1128 PDFs, except one URL, which answers with a scan."""

    def __init__(self, scan_url: str) -> None:
        super().__init__()
        self.scan_url = scan_url

    def get(self, url: str) -> Response:
        if unquote(url) == self.scan_url:
            self.requests.append(url)
            return Response(url, 200, "application/pdf", _scan("194_HD6027"))
        return super().get(url)


def test_a_scanned_version_gets_text_and_no_diff_or_change_summary(
    conn: Any, store: LocalRawStore
) -> None:
    _load_bill(conn, store)
    versions = _versions(conn)
    scanned = versions["1128-S"]
    [(url,)] = _rows(conn, "select url from core.bill_versions where id = %s", (scanned,))
    model = FakeModel()
    run(conn, store, _ScanFor(url), model)

    flags = dict(
        _rows(
            conn,
            "select id::text, text_from_ocr from core.bill_versions"
            " where id = any(%s::uuid[]) and text_sha256 is not null",
            (list(versions.values()),),
        )
    )
    assert flags == {v: v == scanned for v in versions.values()}
    # Text, sections, and a page count like any version; no line table.
    assert _rows(conn, "select page_count from core.bill_versions where id = %s", (scanned,)) == [
        (2,)
    ]
    assert _rows(
        conn,
        "select count(*) > 0 from core.bill_version_sections where version_id = %s",
        (scanned,),
    ) == [(True,)]
    assert _rows(
        conn, "select count(*) from core.bill_version_line_maps where version_id = %s", (scanned,)
    ) == [(0,)]
    # No diff and no "what changed" summary touches the scan.
    assert _rows(
        conn,
        "select count(*) from core.bill_version_diffs"
        " where from_version_id = %s or to_version_id = %s",
        (scanned, scanned),
    ) == [(0,)]
    assert _rows(
        conn,
        "select count(*) from core.summaries where style = 'what_changed'"
        " and (version_id = %s or compare_to_version_id = %s)",
        (scanned, scanned),
    ) == [(0,)]
    # Its plain summary is written as for any version, in English and Spanish (K-72).
    assert _rows(
        conn,
        "select array_agg(language order by language) from core.summaries"
        " where style = 'plain' and version_id = %s",
        (scanned,),
    ) == [(["en", "es"],)]
    # A reader asking for the comparison gets nothing queued or stored.
    assert diff_pair(conn, store, versions["1128"], scanned) is False
    assert diff_pair(conn, store, scanned, versions["1128-S2"]) is False
    jobs = [
        json.loads(p) if isinstance(p, str) else p
        for (p,) in _rows(conn, "select payload from ingest.jobs where kind = 'diff_versions'")
    ]
    assert all(scanned not in (j.get("from"), j.get("to")) for j in jobs)
