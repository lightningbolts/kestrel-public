"""The Utah Code from the Legislature's own code site (K-657).

`le.utah.gov/xcode/code.html` is a thin version wrapper; it names the current title-list file
(`C_1800010118000101.html`), which links every title as `Title34A/34A.html?v=C34A_...`. The
version token in that link is the title's own change marker, and the title's whole text is one
XML file beside the page (`Title34A/C34A_....xml`). A full read is therefore the index, the list,
and one XML per title: about 96 text files, not the 20,000 section pages decision 0661 expected.

The XML carries `<title>`, `<chapter>`, `<part>`, and `<section>` with catchlines, body
subsections, and `<histories>`. Only the catchline and body are kept; the history is dropped. The
cite is `Utah Code § 34A-5-106`; a chapter is `Utah Code ch. 34A-5` and a part is
`Utah Code pt. 34A-5-1`.

Robots.txt asks for `Crawl-delay: 10` and disallows templates, includes, and a few audio pages;
the code is allowed. The site's disclaimer says the legislative text is not copyrighted
(decision 0667).
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import urljoin

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://le.utah.gov"
INDEX = f"{ROOT}/xcode/code.html"
OFFICIAL = f"{ROOT}/xcode/code.html"
SHORT = "Utah Code"

_VERSION = re.compile(r'versionDefault="([^"]+)"')
_TITLE_LINK = re.compile(r'href="(Title[0-9A-Za-z]+/[0-9A-Za-z]+\.html)\?v=([^"]+)"')

_CITE = re.compile(
    r"\b(?:Utah\s+Code(?:\s+Ann\.)?)\s*,?\s*(?:§{1,2}\s*)?(?:Sections?\s+)?"
    r"(\d+[A-Za-z]?-\d+-\d+(?:\.\d+)?)\b",
    re.I,
)
# A Utah bill says "Section 47-1-2 is amended to read" and "Sections 47-1-2 and 47-1-3". The
# three-part number is distinctive: a bill-internal "Section 1." has one part.
_SECTION = r"\d+[A-Za-z]?-\d+-\d+(?:\.\d+)?"
_SEP = r"(?:\s*,\s*(?:and\s+)?|\s+and\s+)"
_BARE = re.compile(rf"\bSections?\s+{_SECTION}(?>(?:{_SEP}{_SECTION})*)\b")
_SUBSECTION = re.compile(rf"\bSubsections?\s+({_SECTION})\b")
_SECTION_RE = re.compile(_SECTION)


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
    return ".".join(_pad(part) for part in number.split("-"))


def _leading_int(number: str) -> int:
    match = re.match(r"\d+", number)
    return int(match.group(0)) if match else 0


def title_cite(number: str) -> str:
    return f"{SHORT} tit. {number}"


def chapter_cite(number: str) -> str:
    return f"{SHORT} ch. {number}"


def part_cite(number: str) -> str:
    return f"{SHORT} pt. {number}"


def cite_for(number: str) -> str:
    return f"{SHORT} § {number}"


def _heading(element: ET.Element | None) -> str | None:
    if element is None:
        return None
    catchline = element.find("catchline")
    if catchline is None:
        return None
    return _clean("".join(catchline.itertext())) or None


class _Body:
    """A section's text as the printed code lays it out (K-987): each subsection starts a line with
    its own mark, "(1)" or "(1)(a)" when the first opens with the second; a cross reference stays
    inside its sentence; a table row is one line with its cells apart by " | "."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.words: list[str] = []
        self.mark = ""  # a subsection's mark, waiting for its first words

    def read(self, section: ET.Element) -> str:
        self._walk(section, section.get("number") or "")
        self._end()
        return "\n".join(self.lines)

    def _end(self) -> None:
        text = _clean("".join(self.words))
        self.words = []
        self._line(text)

    def _line(self, text: str) -> None:
        if text:
            self.lines.append(f"{self.mark} {text}" if self.mark else text)
            self.mark = ""

    def _walk(self, element: ET.Element, number: str) -> None:
        self.words.append(element.text or "")
        for child in element:
            self._child(child, number)
            # The words after an element, such as an empty `<tab/>`, are its tail (K-984).
            self.words.append(child.tail or "")

    def _child(self, child: ET.Element, number: str) -> None:
        if child.tag in {"histories", "catchline", "enddate", "effdate"}:
            return
        if child.tag == "subsection":
            self._end()
            before = self.mark
            own = child.get("number") or number
            self.mark += own.removeprefix(number)
            self._walk(child, own)
            self._end()
            # A subsection with no words leaves no mark behind for the next one.
            self.mark = before if self.mark else ""
        elif child.tag == "tbl":
            self._end()
            for row in child.findall("row"):
                cells = [self._cell(cell, number) for cell in row.findall("cell")]
                if any(cells):
                    self._line(" | ".join(cells))
        elif child.tag in {"tab", "eol", "center", "format"}:
            self._end()
            self._walk(child, number)
            if child.tag in {"center", "format"}:
                self._end()
        else:
            self._walk(child, number)

    @staticmethod
    def _cell(cell: ET.Element, number: str) -> str:
        """A cell on one line, with the marks and any table inside it."""
        inner = _Body()
        inner._walk(cell, number)
        inner._end()
        return " ".join(inner.lines)


class UtahCode:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:ut/government"
    abbr = "ut"
    name = "Utah Code"
    short = SHORT
    prefixes = ("Utah Code", "Utah Code Ann.")
    time_zone = "America/Denver"
    home_url = OFFICIAL
    source = "ut-code"
    hosts = ("le.utah.gov",)

    def plan(self, client: Any) -> list[FetchUnit]:
        """The title XML files the list names, each stamped with its own version token."""
        index = _payload(client.get(INDEX)).decode("utf-8", "replace")
        version = _VERSION.search(index)
        if version is None:
            raise RuntimeError(f"no version on {INDEX}")
        listing = _payload(client.get(f"{ROOT}/xcode/{version.group(1)}.html")).decode(
            "utf-8", "replace"
        )

        units: list[FetchUnit] = []
        seen: set[str] = set()
        for match in _TITLE_LINK.finditer(listing):
            path, token = match.group(1), match.group(2)
            name = re.search(r"/([0-9A-Za-z]+)\.html$", path)
            if name is None or name.group(1) in seen:
                continue
            number = name.group(1)
            seen.add(number)
            units.append(
                FetchUnit(
                    url=urljoin(f"{ROOT}/xcode/{path}", f"{token}.xml"),
                    kind="title",
                    stamp=token,
                    group=title_cite(number),
                    sort=_leading_int(number),
                )
            )
        if not units:
            raise RuntimeError("no titles in the Utah Code listing")
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind != "title":
            raise ValueError(f"{unit.kind}: unknown unit")
        root = ET.fromstring(payload)
        number = root.get("number") or ""
        if not number:
            return Parsed()
        title = title_cite(number)
        nodes: list[StateNode] = [
            StateNode(
                "title",
                title,
                None,
                _sort_key(number),
                _heading(root),
                unit.url,
                0,
            )
        ]
        sections: list[Section] = []
        wanted: dict[str, tuple[str, list[str]]] = {}

        def add_section(section: ET.Element, parent: str, depth: int) -> None:
            section_number = section.get("number") or ""
            if not section_number:
                return
            cite = cite_for(section_number)
            heading = _heading(section) or ""
            nodes.append(
                StateNode(
                    "section",
                    cite,
                    parent,
                    _sort_key(section_number),
                    heading or None,
                    unit.url,
                    depth,
                )
            )
            body = self._body(section)
            if body:
                wanted.setdefault(cite, (heading, []))[1].append(body)

        for chapter in root.findall("chapter"):
            chapter_number = chapter.get("number") or ""
            if not chapter_number:
                continue
            chapter_code = chapter_cite(chapter_number)
            nodes.append(
                StateNode(
                    "chapter",
                    chapter_code,
                    title,
                    _sort_key(chapter_number),
                    _heading(chapter),
                    unit.url,
                    1,
                )
            )
            for part in chapter.findall("part"):
                part_number = part.get("number") or ""
                if not part_number:
                    continue
                part_code = part_cite(part_number)
                nodes.append(
                    StateNode(
                        "part",
                        part_code,
                        chapter_code,
                        _sort_key(part_number),
                        _heading(part),
                        unit.url,
                        2,
                    )
                )
                for section in part.findall("section"):
                    add_section(section, part_code, 3)
            for section in chapter.findall("section"):
                add_section(section, chapter_code, 2)

        # A later version of the same section (an effective-date pair) joins the first body.
        sections = [
            Section(
                cite=cite,
                title=heading,
                body="\n\n".join(bodies),
                history=None,
                notes=None,
            )
            for cite, (heading, bodies) in wanted.items()
        ]
        return Parsed(nodes=nodes, sections=sections)

    @staticmethod
    def _body(section: ET.Element) -> str:
        return _Body().read(section)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for match in _CITE.finditer(text):
            found.add(cite_for(match.group(1)))
        for match in _BARE.finditer(text):
            found.update(cite_for(number) for number in _SECTION_RE.findall(match.group(0)))
        for match in _SUBSECTION.finditer(text):
            found.add(cite_for(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        for prefix in (f"{SHORT} § ", f"{SHORT} ch. ", f"{SHORT} pt. ", f"{SHORT} tit. ", SHORT):
            if cite.startswith(prefix):
                return cite[len(prefix) :].strip()
        return cite


CODE = UtahCode()
