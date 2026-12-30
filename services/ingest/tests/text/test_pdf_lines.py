"""The printed line table (spec section 16; K-12 Done when, part 2).

The 21 sampled lines below were read off the printed PDFs of HB 1128 (Original, Substitute, and
Second Substitute): pages 4 and 7 of the original, 8 and 10 of the substitute, and 3 of the
second substitute were checked against the rendered page images, and every sample is also
checked here against pypdf's plain text mode, an independent reading of the same page that
prints the margin number at the end of each line.
"""

from __future__ import annotations

import io
import re

import pytest
from kestrel_ingest.text.pdf_lines import extract
from pypdf import PdfReader

from .conftest import pdf

# (version, page, printed line number, text on that line)
SAMPLES = [
    ("1128", 1, 1, "AN ACT Relating to establishing a child care workforce standards"),
    ("1128", 1, 20, "their own families;"),
    ("1128", 4, 12, "its chairperson and shall determine the term to be served by the"),
    ("1128", 7, 25, "(b) Diminish the obligation of a child care employer to comply"),
    ("1128", 11, 3, "(b) Participating in any process or proceeding under this act"),
    ("1128", 12, 35, "NEW SECTION. Sec. 10. Sections 1 through 9 of this act"),
    ("1128", 12, 36, "constitute a new chapter in Title 49 RCW."),
    ("1128-S", 1, 3, "BE IT ENACTED BY THE LEGISLATURE OF THE STATE OF WASHINGTON:"),
    ("1128-S", 2, 19, "NEW SECTION. Sec. 2. The definitions in this section apply"),
    ("1128-S", 5, 1, "NEW SECTION. Sec. 4. (1)(a) The board must adopt rules"),
    ("1128-S", 8, 40, "organization may provide instruction on each topic listed in"),
    ("1128-S", 10, 22, "(i) Posting a copy of the notice at each work site where child"),
    ("1128-S", 13, 5, "NEW SECTION. Sec. 11. Sections 1 through 10 of this act"),
    ("1128-S", 13, 6, "constitute a new chapter in Title 49 RCW."),
    ("1128-S2", 1, 21, "their own families;"),
    ("1128-S2", 3, 1, "(b) An entity that employers, who together employ the largest"),
    ("1128-S2", 3, 4, "NEW SECTION. Sec. 3. (1) The Washington state child care"),
    ("1128-S2", 3, 16, "(iii) One member must represent workers in school-age programs."),
    ("1128-S2", 3, 24, "and"),
    ("1128-S2", 3, 38, "determined by lot as follows:"),
    ("1128-S2", 6, 16, "constitute a new chapter in Title 49 RCW."),
]

# Lines per page, read off each PDF's margin.
PAGE_LINES = {
    "1128": [20, 38, 39, 39, 40, 40, 39, 40, 39, 37, 38, 36],
    "1128-S": [20, 37, 39, 40, 40, 40, 39, 40, 39, 39, 39, 38, 6],
    "1128-S2": [21, 38, 38, 39, 40, 16],
}


def _plain_has(page_text: str, text: str, number: int) -> bool:
    """The plain-mode page holds the line's words, then its margin number at the line end."""
    words = r"\s+".join(re.escape(w) for w in text.split())
    return re.search(rf"(?m)^{words}\s*{number}\s*$", page_text) is not None


@pytest.mark.parametrize(("version", "page", "line", "expected"), SAMPLES)
def test_sampled_line_matches_printed_pdf(
    version: str, page: int, line: int, expected: str
) -> None:
    data = pdf(version)
    text = extract(data)
    found = {(ln.page, ln.line): ln for ln in text.lines}[(page, line)]
    assert text.text[found.char_start : found.char_end] == expected
    plain = PdfReader(io.BytesIO(data)).pages[page - 1].extract_text()
    assert _plain_has(plain, expected, line)


@pytest.mark.parametrize("version", sorted(PAGE_LINES))
def test_every_printed_line_is_in_the_table(version: str) -> None:
    text = extract(pdf(version))
    assert text.page_count == len(PAGE_LINES[version])
    for page, count in enumerate(PAGE_LINES[version], start=1):
        numbers = [ln.line for ln in text.lines if ln.page == page]
        assert numbers == list(range(1, count + 1)), page
    # Offsets are increasing and each slice of the clean text is the line itself.
    ends = 0
    for ln in text.lines:
        assert ln.char_start >= ends and text.text[ln.char_start : ln.char_end] == ln.text
        ends = ln.char_end


def test_headers_and_cover_are_not_bill_text() -> None:
    text = extract(pdf("1128-S")).text
    assert text.startswith("AN ACT Relating to establishing")
    assert "SHB 1128" not in text and "H-1193.1" not in text and "READ FIRST TIME" not in text
    # A new paragraph starts a new line; a wrapped line joins the one before with a space.
    assert "\nNEW SECTION. Sec. 1. (1) The legislature finds and declares the following:\n" in text


def test_locate_maps_offsets_to_page_and_line() -> None:
    text = extract(pdf("1128-S2"))
    i = text.text.index("school-age programs.")
    assert text.locate(i) == (3, 16)
    assert text.locate(0) == (1, 1)
