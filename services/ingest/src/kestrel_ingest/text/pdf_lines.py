"""Bill text and printed line numbers from a legislature's PDF (spec section 16).

Washington prints a line number in the left margin of every line of bill text. pypdf's layout
mode keeps that margin as a column, so each printed line reads as `NN   text`. The numbered
lines are the bill text. Everything else on the page (the cover block, the draft number, the
"p. 2 SHB 1128" footer) is not part of the text.

The clean text joins the numbered lines: a line that starts indented begins a new paragraph
(a newline), any other line continues the one before it (a space). Runs of spaces inside a
line, which justified text leaves behind, become one space. Each printed line maps to the
characters it contributed to the clean text, which is what `core.bill_version_lines` stores, so
an amendment can cite page and line for any character offset (K-17).

Some documents print no margin numbers: Oregon's enrolled bills, and Congress's enrolled bills
and engrossed House resolutions, for some. `extract_plain` reads their text with no printed
lines (decisions 0077 and 0100): every non-blank line of the page in layout mode, joined by the
same paragraph rule, without the running "Page N" footer, the page number Congress prints atop
each later page, or the print footer ('•HRES 1650 EH'). A version read this way has no line
table, so a diff or citation in it names no page and line. `extract_text` reads either kind from
one parse of the PDF (decision 0367).

pypdf is BSD-licensed and pure Python (decision 0010). The spec names pdfplumber, which pulls in
pypdfium2, a binary over 1 MB.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass

from pypdf import PdfReader
from pypdf.errors import DependencyError

# '  7   go to work, keeping ...' or ' 12        (b) Low compensation ...'. Congress prints the
# same margin numbers on a centered page, so the number may sit well in from the left edge.
_NUMBERED = re.compile(r"^ *(\d{1,3})( {2,})(\S.*)$")
# '   3': a margin number on a line with no text (Montana, K-358).
_BLANK_NUMBERED = re.compile(r"^ *(\d{1,3}) *$")
_SPACES = re.compile(r" {2,}")
# A line whose text starts this many columns right of the page's text column is indented.
_INDENT = 2
# A running footer that ends in the page number ('Enrolled House Bill 4022 (HB 4022-A)   Page 1').
_FOOTER = re.compile(r"\bPage \d+$")
# The Government Publishing Office's print footer on a Congress page ('•HRES 1650 EH').
_GPO_FOOTER = re.compile(r"^•[A-Z]+ ?\d+ [A-Z]+$")
# Dot leaders on signature lines ('......Approved:').
_LEADERS = re.compile(r"\.{4,}")
# A Congress section heading ('SEC. 2. DEFINITIONS.') starts a paragraph though it is not indented.
_HEADING = re.compile(r"^(SEC\.|SECTION) \d")


@dataclass(frozen=True)
class PrintedLine:
    page: int  # 1-based page in the PDF
    line: int  # the number printed in the margin
    text: str  # the line's text, spaces collapsed
    char_start: int  # offset of the line's first character in the clean text
    char_end: int  # offset just past its last character


@dataclass(frozen=True)
class BillText:
    text: str
    lines: tuple[PrintedLine, ...]
    page_count: int | None  # None for an HTML page or a Word file (decision 0091)
    ocr: bool = False  # read from page images by OCR, not from a text layer (decision 0103)

    def locate(self, offset: int) -> tuple[int, int] | None:
        """(page, line) of the printed line holding `offset`, or of the next line when the
        offset falls on the space or newline between two lines."""
        for ln in self.lines:
            if offset < ln.char_end:
                return (ln.page, ln.line)
        if self.lines:
            return (self.lines[-1].page, self.lines[-1].line)
        return None


def _numbered_lines(page_text: str) -> list[tuple[int, bool, str]]:
    """(number, indented, text) for each margin-numbered line, in order. A number is accepted
    only as the next one in sequence, so a stray number in a header is never a line.

    Indentation is measured from the column where the page's text starts, not from the number:
    a two-digit number, or a page laid out a little to the right, moves the number but not the
    text column."""
    found: list[tuple[int, int, bool, str]] = []  # number, text column, gap before, text
    expected = 1
    gap = False  # a blank or unnumbered line since the last numbered line on this page
    for raw in page_text.splitlines():
        blank = _BLANK_NUMBERED.match(raw)
        if blank and int(blank[1]) == expected:
            # A printed line left blank: Montana numbers its empty lines too (K-358). It holds
            # no text, so no printed line, but the count goes on and the next line starts a
            # paragraph.
            expected += 1
            gap = True
            continue
        m = _NUMBERED.match(raw.rstrip())
        if m and int(m[1]) == 1 and not found:
            # The lone '1' taken as a blank line 1 was a page number; this is line 1.
            expected = 1
        if not m or int(m[1]) != expected:
            gap = True
            continue
        found.append((expected, m.start(3), gap and expected > 1, m[3]))
        expected += 1
        gap = False
    if not found:
        return []
    column = min(col for _, col, _, _ in found)
    return [
        (
            number,
            col - column >= _INDENT or after_gap or bool(_HEADING.match(text)),
            _SPACES.sub(" ", text).strip(),
        )
        for number, col, after_gap, text in found
    ]


def without_nul(text: BillText) -> BillText:
    """The text with every NUL character dropped, and each printed line's offsets moved to
    match (decision 0221). Postgres text cannot hold a NUL."""
    if "\x00" not in text.text:
        return text
    # removed[i]: how many NULs come before offset i.
    removed: list[int] = []
    n = 0
    for ch in text.text:
        removed.append(n)
        if ch == "\x00":
            n += 1
    removed.append(n)
    lines = tuple(
        PrintedLine(
            ln.page,
            ln.line,
            ln.text.replace("\x00", ""),
            ln.char_start - removed[ln.char_start],
            ln.char_end - removed[ln.char_end],
        )
        for ln in text.lines
    )
    return BillText(text.text.replace("\x00", ""), lines, text.page_count, text.ocr)


def _pdfium_pages(pdf: bytes) -> list[str]:
    """Each page's text by pdfium, for a PDF that pypdf cannot decrypt without the
    `cryptography` package (AES, an empty user password, as some Massachusetts files are).
    pdfium decrypts it itself. pdfium keeps no layout columns, so such a file reads as plain
    text with no line table (decision 0221)."""
    import pypdfium2 as pdfium  # already a dependency, for OCR (decision 0103)

    doc = pdfium.PdfDocument(pdf)
    try:
        out = []
        for i in range(len(doc)):
            page = doc[i]
            textpage = page.get_textpage()
            out.append(textpage.get_text_range().replace("\r\n", "\n").replace("\r", "\n"))
            textpage.close()
            page.close()
        return out
    finally:
        doc.close()


def _page_texts(pdf: bytes) -> tuple[list[str], bool]:
    """(each page's text in layout mode, read by pypdf). A page with no content stream (pypdf's
    KeyError '/Contents') reads as an empty page instead of failing the version. An AES file
    pypdf cannot open reads through pdfium, and the flag is False (decision 0221)."""
    try:
        reader = PdfReader(io.BytesIO(pdf))
        pages: list[str] = []
        for page in reader.pages:
            try:
                pages.append(page.extract_text(extraction_mode="layout"))
            except KeyError:
                pages.append("")
        return pages, True
    except DependencyError:
        return _pdfium_pages(pdf), False


def extract(pdf: bytes) -> BillText:
    """The margin-numbered text of a PDF, with its printed lines. The text is empty when the
    PDF prints no margin numbers; `extract_text` reads such a PDF's plain text from the same
    parse."""
    texts, layout = _page_texts(pdf)
    return _numbered_text(texts, layout)


def _numbered_text(texts: list[str], layout: bool) -> BillText:
    parts: list[str] = []
    lines: list[PrintedLine] = []
    pos = 0
    if not layout:  # no layout columns, so no margin numbers to read
        return BillText("", (), len(texts))
    for page_no, page_text in enumerate(texts, start=1):
        for number, indented, text in _numbered_lines(page_text):
            if parts:
                # A word broken at the line end ('Representa-' / 'tives') joins with no space.
                # The hyphen stays: dropping it would turn 'self-' / 'employed' into one word.
                sep = "\n" if indented else ("" if parts[-1].endswith("-") else " ")
                parts.append(sep)
                pos += len(sep)
            parts.append(text)
            lines.append(PrintedLine(page_no, number, text, pos, pos + len(text)))
            pos += len(text)
    return BillText("".join(parts), tuple(lines), len(texts))


def _plain_lines(page_text: str, page_no: int) -> list[tuple[bool, str]]:
    """(starts a paragraph, text) for each line of text on a page with no margin numbers. A line
    starts a paragraph when it sits right of the page's text column or follows a blank line. The
    page's first line continues the last page's paragraph unless it is indented, as in the
    numbered reading."""
    found: list[tuple[int, bool, str]] = []  # column, after a blank line, text
    gap = False
    for raw in page_text.splitlines():
        line = _LEADERS.sub(" ", raw.rstrip())
        text = line.strip()
        if not text:
            gap = bool(found)
            continue
        found.append((len(line) - len(line.lstrip()), gap, text))
        gap = False
    if found and found[0][2] == str(page_no):
        found.pop(0)  # the page number Congress prints atop each page after the first
    if found and (_FOOTER.search(found[-1][2]) or _GPO_FOOTER.match(found[-1][2])):
        found.pop()  # the page's last line is its running footer
    if not found:
        return []
    column = min(col for col, _, _ in found)
    return [
        (col - column >= _INDENT or after_gap, _SPACES.sub(" ", text))
        for col, after_gap, text in found
    ]


def extract_plain(pdf: bytes) -> BillText:
    """The text of a PDF that prints no margin numbers, with no printed lines (decision 0077).
    The text is empty when the PDF has no text layer (a scanned page)."""
    texts, _ = _page_texts(pdf)
    return _plain_text(texts)


def _plain_text(texts: list[str]) -> BillText:
    parts: list[str] = []
    for page_no, page_text in enumerate(texts, start=1):
        for starts, text in _plain_lines(page_text, page_no):
            if parts:
                parts.append("\n" if starts else ("" if parts[-1].endswith("-") else " "))
            parts.append(text)
    return BillText("".join(parts), (), len(texts))


def extract_text(pdf: bytes) -> BillText:
    """`extract`, or `extract_plain` when the PDF prints no margin numbers, from one parse of
    the PDF (K-289, decision 0367). The pages are read once: reading them is nearly all the
    work, and a PDF without margin numbers used to be read twice."""
    texts, layout = _page_texts(pdf)
    numbered = _numbered_text(texts, layout)
    return numbered if numbered.lines else _plain_text(texts)
