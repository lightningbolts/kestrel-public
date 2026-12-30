"""PDFs that failed every text job before decision 0221, from recorded Massachusetts files.

* 194/SD4293 is encrypted with AES. pypdf needs the `cryptography` package for it; the text is
  read through pdfium instead, with no line table.
* 194/HD4641 holds NUL bytes, which Postgres text refuses; they are dropped and the printed lines'
  offsets move to match, with or without a line table.
* A page with no content stream reads as empty instead of failing the version.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.text import pdf_lines
from kestrel_ingest.text.fetch import read_text
from kestrel_ingest.text.pdf_lines import BillText, PrintedLine, without_nul
from pypdf import PdfReader
from pypdf.errors import DependencyError

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "ma_text_fixes"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text())


def _pdf(name: str) -> tuple[str, bytes]:
    return MANIFEST[name]["url"], (FIXTURES / name).read_bytes()


def test_an_aes_pdf_reads_through_pdfium() -> None:
    url, body = _pdf("194_SD4293.pdf")
    with pytest.raises(DependencyError):  # the failure the dead jobs logged
        [p.extract_text() for p in PdfReader(io.BytesIO(body)).pages]
    text = read_text(url, body, "application/pdf")
    assert text.page_count == 3
    assert text.text.startswith("PIONEER VALLEY TRANSIT AUTHORITY")
    assert text.lines == ()


def test_nul_bytes_are_dropped() -> None:
    url, body = _pdf("194_HD4641.pdf")
    raw = "".join(p.extract_text() for p in PdfReader(io.BytesIO(body)).pages)
    assert "\x00" in raw
    text = read_text(url, body, "application/pdf")
    assert "\x00" not in text.text
    assert text.text.startswith("Commonwealth of Massachusetts")


def test_without_nul_moves_line_offsets() -> None:
    body = "a\x00b\n\x00cd"
    lines = (PrintedLine(1, 1, "a\x00b", 0, 3), PrintedLine(1, 2, "\x00cd", 4, 7))
    out = without_nul(BillText(body, lines, 1))
    assert out.text == "ab\ncd"
    got = [(ln.text, ln.char_start, ln.char_end) for ln in out.lines]
    assert got == [("ab", 0, 2), ("cd", 3, 5)]
    for ln in out.lines:
        assert out.text[ln.char_start : ln.char_end] == ln.text


def test_a_pdf_with_a_line_table_drops_nul_bytes_too(monkeypatch: Any) -> None:
    # A PDF with margin numbers returns before the plain-text paths; it is cleaned the same way.
    lines = (PrintedLine(1, 1, "a\x00b", 0, 3),)
    text = BillText("a\x00b", lines, 1)
    monkeypatch.setattr("kestrel_ingest.text.fetch.extract_text", lambda _b: text)
    out = read_text("https://example.test/x.pdf", b"%PDF-1.7", "application/pdf")
    assert out.text == "ab"
    assert [(ln.text, ln.char_start, ln.char_end) for ln in out.lines] == [("ab", 0, 2)]


def test_a_page_without_content_reads_as_empty(monkeypatch: Any) -> None:
    class Page:
        def __init__(self, text: str | None) -> None:
            self.text = text

        def extract_text(self, **_: Any) -> str:
            if self.text is None:
                raise KeyError("/Contents")
            return self.text

    class Reader:
        def __init__(self, _: Any) -> None:
            self.pages = [Page("one"), Page(None), Page("three")]

    monkeypatch.setattr(pdf_lines, "PdfReader", Reader)
    assert pdf_lines._page_texts(b"%PDF") == (["one", "", "three"], True)
