"""Text of a scanned PDF by OCR (decision 0103).

Some versions are scans with no text layer: a letter or report filed as a bill in Massachusetts,
printed, signed, and scanned. pypdf finds no text in them. This module renders each page with
pypdfium2 (whatever the scan's image format: JPEG, CCITT fax, JBIG2, or a page cut into strips)
and reads the image with the Tesseract program.

OCR misreads characters (1 for l, a dropped comma), so the text it gives is marked as OCR text:
it has no line table, no diff is stored against it, and no "what changed" summary is written
from it, so a misread never shows as a change between versions.
"""

from __future__ import annotations

import io
import re
import shutil
import subprocess

import pypdfium2 as pdfium

from kestrel_ingest.jobs import PermanentJobError
from kestrel_ingest.text.pdf_lines import BillText

# Tesseract reads 300 dpi best. PDF user space is 72 units to the inch.
DPI = 300
# A scan longer than this is not read: about a second a page, so a job stays a few minutes.
MAX_PAGES = 200
# Seconds to read one page.
PAGE_TIMEOUT = 120
_SPACES = re.compile(r"[ \t]{2,}")


class OcrUnavailable(RuntimeError):
    """The Tesseract program is not installed on this host."""


def _page_text(png: bytes) -> str:
    exe = shutil.which("tesseract")
    if exe is None:
        raise OcrUnavailable("the tesseract program is not installed")
    out = subprocess.run(
        [exe, "stdin", "stdout", "-l", "eng"],
        input=png,
        capture_output=True,
        timeout=PAGE_TIMEOUT,
        check=True,
    )
    return out.stdout.decode("utf-8", "replace")


def paragraphs(page_text: str) -> list[str]:
    """Tesseract's blocks, each joined into one line: a line ending in a hyphen joins the next
    with no space, any other line with a space. Blank and stray one-character lines drop out."""
    out: list[str] = []
    for block in re.split(r"\n\s*\n", page_text):
        lines = [_SPACES.sub(" ", ln.strip()) for ln in block.splitlines()]
        lines = [ln for ln in lines if len(ln) > 1]
        if not lines:
            continue
        text = lines[0]
        for ln in lines[1:]:
            text += ln if text.endswith("-") else " " + ln
        out.append(text)
    return out


def extract_ocr(pdf: bytes) -> BillText:
    """The text of a scanned PDF, page by page, one paragraph a line. Empty when no page has
    any text Tesseract can read."""
    doc = pdfium.PdfDocument(pdf)
    try:
        pages = len(doc)
        if pages > MAX_PAGES:
            raise PermanentJobError(f"a {pages}-page scan, over the {MAX_PAGES}-page OCR limit")
        parts: list[str] = []
        for i in range(pages):
            image = doc[i].render(scale=DPI / 72, grayscale=True).to_pil()
            png = io.BytesIO()
            image.save(png, "PNG")
            parts.extend(paragraphs(_page_text(png.getvalue())))
    finally:
        doc.close()
    return BillText("\n".join(parts), (), pages, ocr=True)
