"""The Iowa Code from the Legislature's own site (K-657).

`legis.iowa.gov/law/iowaCode` lists the Code's roman-numbered titles. Each title page
(`/law/iowaCode/chapters?title=I&year=2026`) lists its chapters and links a per-chapter XML
file at `/docs/publications/ICC/2026/attachments/<chapter>_slim.xml`. That is one XML per
chapter, about a thousand whole-chapter files for a full read, not the 25,000 section pages
decision 0661 expected. The only listing-level date is the Code year in the URL, so the units
carry that year as their stamp; a new year reads the code again.

The XML is the Legislature's `slim` format: a chapter heading with an identifier and headnote,
then `Section` elements with a caption and body subsections. The chapter's footnotes and each
section's `history`, `references`, and `footnotes` blocks are dropped; only the text is kept. The
cite is `Iowa Code § 216.6` and a chapter is `Iowa Code ch. 216`.

Robots.txt disallows `/chambers/` only; the Code is allowed. The disclaimer restricts AP images,
not the statute text (decision 0667).
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import urljoin

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://www.legis.iowa.gov"
INDEX = f"{ROOT}/law/iowaCode"
OFFICIAL = f"{ROOT}/law/iowaCode"
SHORT = "Iowa Code"

_SLIM = "{urn:legix:slim}"
_XHTML = "{http://www.w3.org/1999/xhtml}"
_TITLE_ROW = re.compile(
    r"<td>\s*Title\s+([IVX]+)\s*-\s*(.*?)\s*\(Ch\.\s*([^)]*)\)\s*</td>\s*"
    r'<td>\s*<a href="(/law/iowaCode/chapters\?title=\1(?:&amp;|&)year=(\d{4}))">',
    re.I | re.S,
)
_ROW = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.S | re.I)
_CHAPTER_HEAD = re.compile(r"<td>\s*Chapter\s+([0-9A-Za-z]+)\s*-\s*([^<]*)</td>", re.I)
_CHAPTER_XML = re.compile(
    r'href="(/docs/publications/ICC/\d{4}/attachments/[0-9A-Za-z]+_slim\.xml)"', re.I
)

_IOWA = re.compile(
    r"\bIowa\s+Code\s*,?\s*(?:§{1,2}\s*)?(?:sections?\s+)?"
    r"(\d+[A-Z]?\.\d+[A-Z]?)\b",
    re.I,
)
_BARE = re.compile(r"\bSections?\s+(\d+[A-Z]?\.\d+[A-Z]?)\b")
_BARE_AND = re.compile(
    r"\bSections?\s+\d+[A-Z]?\.\d+[A-Z]?\s+(?:and|or)\s+(\d+[A-Z]?\.\d+[A-Z]?)\b"
)

_BREAK = "\u2028"  # a line break of the Code's own, kept apart from the file's line wraps
# The empty spans the Code prints as a dash, a space, a new line, a column or a blank to fill in.
_SPACERS = {
    "em-dash": "—",
    "en-dash": "–",
    "em-space": " ",
    "en-space": " ",
    "thin-space": " ",
    "new-line": _BREAK,
    "blank-line": _BREAK,
    "tabLeader": " | ",
    "dotLeader": " ____ ",
}
_DROPPED = {"heading", "history", "references", "footnotes"}
# How the Code prints the number of each kind of block.
_MARKS = {
    "subsection": "{}.",
    "letteredPara": "{}.",
    "subpara": "({})",
    "subparaDiv": "({})",
    "subparaSubdiv": "({})",
    "subparaPart": "({})",
}


def _text(element: ET.Element) -> str:
    """An element's text, with its spacers spelled out and each paragraph on its own line."""
    parts = [element.text or _SPACERS.get(element.get("class") or "", "")]
    for child in element:
        block = child.tag in {f"{_XHTML}div", f"{_XHTML}p"}
        if (child.get("class") or "") not in _DROPPED:
            parts.append(f"{_BREAK}{_text(child)}{_BREAK}" if block else _text(child))
        parts.append(child.tail or "")
    return "".join(parts)


def _clean(text: str) -> str:
    return " ".join(html.unescape(text).split())


def _payload(response: object) -> bytes:
    payload = getattr(response, "payload", None)
    if isinstance(payload, (bytes, bytearray)):
        return bytes(payload)
    body = getattr(response, "body", None)
    if isinstance(body, (bytes, bytearray)):
        return bytes(body)
    raise RuntimeError("the source returned no payload")


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(part) for part in number.split("."))


def _leading_int(number: str) -> int:
    match = re.match(r"\d+", number)
    return int(match.group(0)) if match else 0


_ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def _roman_value(value: str) -> int:
    total = 0
    previous = 0
    for letter in reversed(value.upper()):
        amount = _ROMAN.get(letter, 0)
        total += -amount if amount < previous else amount
        previous = max(previous, amount)
    return total


def title_cite(roman: str) -> str:
    return f"{SHORT} tit. {roman}"


def _title_node(roman: str, heading: str | None, url: str) -> StateNode:
    return StateNode(
        "title",
        title_cite(roman),
        None,
        f"{_roman_value(roman):04d}",
        heading,
        url,
        0,
    )


def chapter_cite(number: str) -> str:
    return f"{SHORT} ch. {number}"


def cite_for(number: str) -> str:
    return f"{SHORT} § {number}"


class IowaCode:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:ia/government"
    abbr = "ia"
    name = "Iowa Code"
    short = SHORT
    prefixes = ("Iowa Code",)
    time_zone = "America/Chicago"
    home_url = OFFICIAL
    source = "ia-code"
    hosts = ("www.legis.iowa.gov",)

    def plan(self, client: Any) -> list[FetchUnit]:
        """Every chapter's XML file, in title and chapter order."""
        index = _payload(client.get(INDEX)).decode("utf-8", "replace")
        titles: list[tuple[str, str, str, str]] = []
        seen_titles: set[str] = set()
        for match in _TITLE_ROW.finditer(index):
            roman = match.group(1).upper()
            if roman in seen_titles:
                continue
            seen_titles.add(roman)
            titles.append((roman, _clean(match.group(2)), match.group(4), match.group(5)))
        titles.sort(key=lambda item: _roman_value(item[0]))
        if not titles:
            raise RuntimeError(f"no titles on {INDEX}")

        units: list[FetchUnit] = []
        seen: set[str] = set()
        for roman, heading, url, year in titles:
            title_url = urljoin(ROOT, url)
            page = _payload(client.get(title_url)).decode("utf-8", "replace")
            ancestor = _title_node(roman, heading or None, title_url)
            for row in _ROW.findall(page):
                head = _CHAPTER_HEAD.search(row)
                xml = _CHAPTER_XML.search(row)
                if head is None or xml is None:
                    continue
                number = head.group(1)
                if number in seen:
                    continue
                seen.add(number)
                units.append(
                    FetchUnit(
                        url=urljoin(ROOT, xml.group(1)),
                        kind="chapter",
                        stamp=year,
                        group=chapter_cite(number),
                        sort=_leading_int(number),
                        ancestors=(ancestor,),
                    )
                )
        if not units:
            raise RuntimeError("no chapter XML files in the Iowa Code listing")
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind != "chapter":
            raise ValueError(f"{unit.kind}: unknown unit")
        root = ET.fromstring(payload)
        level = next(
            (
                element
                for element in root.iter(f"{_SLIM}Level")
                if element.get("class") == "codeChapter"
            ),
            None,
        )
        if level is None:
            return Parsed()
        number, heading = self._heading(level.find(f"{_SLIM}Heading"))
        if not number:
            return Parsed()
        chapter = chapter_cite(number)
        ancestors = list(unit.ancestors)
        parent = ancestors[-1] if ancestors else None
        chapter_depth = parent.depth + 1 if parent is not None else 0
        nodes: list[StateNode] = [
            *ancestors,
            StateNode(
                "chapter",
                chapter,
                parent.cite if parent is not None else None,
                _sort_key(number),
                heading,
                unit.url,
                chapter_depth,
            ),
        ]
        sections: list[Section] = []
        for element in level.iter(f"{_SLIM}Section"):
            section_number, section_heading = self._heading(element.find(f"{_XHTML}div"))
            if not section_number:
                continue
            cite = cite_for(section_number)
            body = self._body(element)
            nodes.append(
                StateNode(
                    "section",
                    cite,
                    chapter,
                    _sort_key(section_number),
                    section_heading,
                    unit.url,
                    chapter_depth + 1,
                )
            )
            if body:
                sections.append(
                    Section(
                        cite=cite,
                        title=section_heading or "",
                        body=body,
                        history=None,
                        notes=None,
                    )
                )
        return Parsed(nodes=nodes, sections=sections)

    @staticmethod
    def _heading(element: ET.Element | None) -> tuple[str, str | None]:
        if element is None:
            return "", None
        identifier = None
        heading = None
        for span in element.findall(f"{_XHTML}span"):
            if span.get("class") == "identifier":
                identifier = _clean(_text(span))
            elif span.get("class") == "headnote":
                heading = _clean(_text(span)) or None
        return identifier or "", heading

    def _body(self, section: ET.Element) -> str:
        """One line for each paragraph, opened by its numbers as the Code prints them: "1.", "a.",
        "(1)", "(a)", "(i)", "(A)", and "2. a." where the second opens with the first letter."""
        pieces: list[str] = []
        opening: list[str] = []  # the numbers and headlines the next line starts with

        def add(text: str) -> None:
            for line in text.split(_BREAK):
                line = _clean(line).removeprefix("| ").removesuffix(" |").strip("| ")
                if line:
                    pieces.append(" ".join([*opening, line]))
                    opening.clear()

        def walk(element: ET.Element) -> None:
            run = element.text or ""  # the text since the last paragraph or block
            for child in element:
                kind = child.get("class") or ""
                block = child.tag in {f"{_XHTML}div", f"{_XHTML}p"} or kind in _MARKS
                if block:
                    add(run)
                    run = ""
                if not block:
                    run += _text(child)
                elif kind in _DROPPED:
                    pass
                elif kind in _MARKS:
                    number, headline = self._heading(child.find(f"{_XHTML}div[@class='heading']"))
                    if number:
                        opening.append(_MARKS[kind].format(number))
                    if headline:
                        opening.append(headline)
                    walk(child)
                    if opening:  # a number with no text of its own
                        pieces.append(" ".join(opening))
                        opening.clear()
                elif any(inner.get("class") in _MARKS for inner in child.iter()):
                    walk(child)
                else:
                    add(_text(child))
                run += child.tail or ""
            add(run)

        walk(section)
        return "\n".join(pieces)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_IOWA, _BARE, _BARE_AND):
            for match in pattern.finditer(text):
                found.add(cite_for(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        for prefix in (f"{SHORT} § ", f"{SHORT} ch. ", SHORT):
            if cite.startswith(prefix):
                return cite[len(prefix) :].strip()
        return cite


CODE = IowaCode()
