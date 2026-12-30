"""Split a bill version's clean text into sections, the base text of amendment drafts (spec
section 16; K-17).

The clean text comes from `pdf_lines.extract`: one paragraph per line, so a section heading
always starts a line. Washington prints two kinds of heading:

- `NEW SECTION. Sec. 4.` for a section the bill adds (or one that repeals or recodifies), and
- `Sec. 3. RCW 49.46.020 and 2019 c 1 s 2 are each amended to read as follows:` for a section
  that amends a statute.

The text before the first section is the title ("AN ACT Relating to ...") and the enacting
clause. The title is section 0, headed "Title", because Washington amendments cite it as
"page 1, line 2 of the title". The enacting clause is not amendable and belongs to no section.

Minnesota heads a bill's first section `Section 1.` and the rest `Sec. 2.` (decision 0091);
`Section 33-31-1709.`, a code section South Carolina quotes, is not a heading.

A Congress print (decision 0046) heads its sections `SECTION 1.` or `SEC. 2.`, in capitals. Its
title is on the cover page, which has no margin numbers, so the clean text starts at the
enacting clause and there is no section 0. A heading inside quoted text that a bill inserts
starts with a quotation mark, so it is not a section of the bill.

Each section keeps its character range in the clean text, so an offset inside a section maps to
a printed page and line through `core.bill_version_lines`. The body is exactly
`text[char_start:char_end]`, heading included, with no trailing newline.

A version with no numbered section, such as a joint resolution, gets one section headed "Text"
holding everything after the title, so the public page can print it (decision 0056). It has
change kind "none" and amends nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

SECTION_VERSION = "k17-v1"

_HEADING = re.compile(r"(?m)^(?:(?:NEW SECTION\. )?Sec\. \d+\.|(?:SECTION|SEC\.|Section) \d+\.)")
_TITLE = re.compile(r"(?m)^AN ACT\b.*$")
_AMENDS = re.compile(
    r"^Sec\. \d+\.\s+(RCW\s+[\d.A-Za-z]+)"
    r".*?(?:are|is) each amended to read as follows:",
    re.S,
)
_REPEAL = re.compile(r"\b(?:are|is) (?:each )?(?:hereby )?repealed\b")
_RECODIFY = re.compile(r"\b(?:are|is) (?:each )?recodified\b")


@dataclass(frozen=True)
class Section:
    ordinal: int  # 0 for the title, then in print order
    heading: str  # 'Title', 'Sec. 3.', 'NEW SECTION. Sec. 4.'
    amends_cite: str | None  # 'RCW 49.46.020' for an amendatory section
    change_kind: str  # amend, new, repeal, recodify, none (the schema's CHECK values)
    body: str
    char_start: int
    char_end: int


def _kind(heading: str, body: str) -> tuple[str, str | None]:
    first = body.split("\n", 1)[0]
    if heading.startswith("NEW SECTION."):
        if _REPEAL.search(first):
            return "repeal", None
        if _RECODIFY.search(first):
            return "recodify", None
        return "new", None
    m = _AMENDS.match(first)
    if m:
        return "amend", re.sub(r"\s+", " ", m.group(1))
    if _REPEAL.search(first):
        return "repeal", None
    return "none", None


def split(text: str) -> list[Section]:
    """The title and every section of a version's clean text, in order."""
    out: list[Section] = []
    starts = [m.start() for m in _HEADING.finditer(text)]
    title = _TITLE.search(text, 0, starts[0] if starts else len(text))
    if title:
        out.append(Section(0, "Title", None, "none", title.group(0), title.start(), title.end()))
    if not starts:
        start = title.end() if title else 0
        end = len(text)
        while start < end and text[start] in "\n ":
            start += 1
        while end > start and text[end - 1] in "\n ":
            end -= 1
        if end > start:
            out.append(Section(1, "Text", None, "none", text[start:end], start, end))
        return out
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else len(text)
        while end > start and text[end - 1] in "\n ":
            end -= 1
        body = text[start:end]
        m = _HEADING.match(body)
        assert m is not None
        heading = m.group(0)
        kind, cite = _kind(heading, body)
        out.append(Section(i + 1, heading, cite, kind, body, start, end))
    return out
