"""The Wyoming Statutes from the Legislative Service Office (K-654, decision 0664).

`wyoleg.gov/statutes/` is an Angular app whose "Statutes Download" page links one PDF per title
under `/statutes/compress/TitleNN.pdf`. A whole title is one request and one PDF, the cheapest
official free form of the code; its text is extracted from the PDF (no annotations). Titles 1 to
42 and the noncodified statutes in title 99 are read; title 97 is the Wyoming Constitution, not a
statute, and is skipped. robots.txt answers 404, so the read is allowed; there is no terms page
and the compiled text is public law. The PDFs carry no change marker, so a plan has no stamp.

The code's cite is `Wyo. Stat. § 27-9-105`; a chapter is `Wyo. Stat. ch. 27-9` and a title is
`Wyo. Stat. tit. 27`.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

import pypdfium2 as pdfium

from kestrel_ingest.pdfium_lock import PDFIUM_LOCK
from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://wyoleg.gov"
OFFICIAL = f"{ROOT}/statutes/"
PDF = f"{ROOT}/statutes/compress/Title{{:02d}}.pdf"

# Titles 1 to 42 are the codified statutes; 99 is the noncodified statutes. Title 97 is the
# constitution and has no `Wyo. Stat.` sections.
TITLES: tuple[int, ...] = (*range(1, 43), 99)

_TITLE = re.compile(r"^TITLE\s+(\d+)\s*[-\u2013]\s*(.+)$", re.I)
_CHAPTER = re.compile(r"^CHAPTER\s+(\d+)\s*[-\u2013]\s*(.+)$", re.I)
_ARTICLE = re.compile(r"^ARTICLE\s+\d+\s*[-\u2013]\s*", re.I)
_SECTION = re.compile(r'^(\d+)-(\d+)-(\d+)\.\s+(?=[A-Z0-9"\u201c\'])(\S.*)$')

# The forms a Wyoming Statutes cite takes in bill text and in the code itself.
_WS = re.compile(r"\bW\.\s*S\.\s*(?:§{1,2}\s*)?(\d+-\d+-\d+)\b", re.I)
_WYO = re.compile(
    r"\bWyo\.\s*Stat(?:ute)?s?\.?\s*(?:Ann\.?\s*)?(?:§{1,2}\s*)?(\d+-\d+-\d+)\b", re.I
)
_WYOMING = re.compile(r"\bWyoming\s+Statutes\s*(?:Ann\.?\s*)?(?:§{1,2}\s*)?(\d+-\d+-\d+)\b", re.I)
_SECTION_OF = re.compile(
    r"\bsections?\s+(\d+-\d+-\d+),?\s+(?:of\s+the\s+)?Wyoming\s+Statutes\b", re.I
)


def title_cite(title: str) -> str:
    return f"Wyo. Stat. tit. {title}"


def chapter_cite(title: str, chapter: str) -> str:
    return f"Wyo. Stat. ch. {title}-{chapter}"


def cite_for(number: str) -> str:
    return f"Wyo. Stat. § {number}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(*parts: str) -> str:
    return ".".join(_pad(p) for p in parts)


class WyomingStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:wy/government"
    abbr = "wy"
    name = "Wyoming Statutes"
    short = "Wyo. Stat."
    prefixes = ("Wyo. Stat.", "W.S.", "Wyoming Statutes")
    time_zone = "America/Denver"
    home_url = OFFICIAL
    source = "wy-statutes"
    hosts = ("wyoleg.gov",)

    def plan(self, _client: object) -> list[FetchUnit]:
        """One PDF per title."""
        return [
            FetchUnit(
                url=PDF.format(title),
                kind="title",
                group=title_cite(str(title)),
                sort=title,
            )
            for title in TITLES
        ]

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind != "title":
            raise ValueError(f"{unit.kind}: unknown unit")
        number = re.search(r"Title(\d+)\.pdf", urlsplit(unit.url).path, re.I)
        if number is None:
            return Parsed()
        title = str(int(number.group(1)))
        try:
            text = self._text(payload)
        except Exception as err:  # noqa: BLE001 - a bad PDF is a parse error, not a crash
            raise ValueError(f"not a statute PDF: {err}") from err
        return self._parse_title(unit, title, text)

    @staticmethod
    def _text(payload: bytes) -> str:
        with PDFIUM_LOCK:  # PDFium is not thread-safe; the parse pool runs four (K-691)
            document = pdfium.PdfDocument(payload)
            try:
                pages = [page.get_textpage().get_text_range() for page in document]
            finally:
                document.close()
        return "\n".join(pages).replace("\r\n", "\n").replace("\r", "\n")

    def _parse_title(self, unit: FetchUnit, title: str, text: str) -> Parsed:
        lines = text.split("\n")
        title_heading: str | None = None
        chapters: list[StateNode] = []
        nodes: list[StateNode] = []
        sections: list[Section] = []
        chapter: str | None = None
        chapter_heading: str | None = None
        current: tuple[str, str] | None = None
        body: list[str] = []

        def flush() -> None:
            nonlocal current, body
            if current is None:
                return
            number, heading = current
            content = "\n".join(part for part in body if part).strip()
            if content:
                cite = cite_for(number)
                parent = chapter_cite(title, number.split("-")[1])
                nodes.append(
                    StateNode(
                        level="section",
                        cite=cite,
                        parent_cite=parent,
                        sort_key=_sort_key(*number.split("-")),
                        heading=heading,
                        official_url=unit.url,
                        depth=2,
                    )
                )
                sections.append(
                    Section(cite=cite, title=heading, body=content, history=None, notes=None)
                )
            current, body = None, []

        index = 0
        while index < len(lines):
            line = lines[index].strip()
            title_match = _TITLE.match(line)
            if title_match:
                flush()
                if title_heading is None:
                    title_heading = title_match.group(2).strip().rstrip(".") or None
                index += 1
                continue
            chapter_match = _CHAPTER.match(line)
            if chapter_match:
                flush()
                chapter = chapter_match.group(1)
                chapter_heading = chapter_match.group(2).strip().rstrip(".") or None
                chapters.append(
                    StateNode(
                        level="chapter",
                        cite=chapter_cite(title, chapter),
                        parent_cite=title_cite(title),
                        sort_key=_sort_key(title, chapter),
                        heading=chapter_heading,
                        official_url=unit.url,
                        depth=1,
                    )
                )
                index += 1
                continue
            if _ARTICLE.match(line):
                flush()
                index += 1
                continue
            section_match = _SECTION.match(line)
            if section_match:
                flush()
                number = (
                    f"{section_match.group(1)}-{section_match.group(2)}-{section_match.group(3)}"
                )
                heading = section_match.group(4).strip()
                index += 1
                while (
                    not heading.endswith((".", "?", "!"))
                    and index < len(lines)
                    and lines[index].strip()
                    and lines[index].strip()[:1].islower()
                    and not _SECTION.match(lines[index].strip())
                ):
                    heading = f"{heading} {lines[index].strip()}"
                    index += 1
                chapter = number.split("-")[1]
                current = (number, heading)
                continue
            if current is not None:
                body.append(line)
            index += 1
        flush()

        nodes = [
            StateNode(
                level="title",
                cite=title_cite(title),
                parent_cite=None,
                sort_key=_sort_key(title),
                heading=title_heading,
                official_url=unit.url,
                depth=0,
            ),
            *chapters,
            *nodes,
        ]
        return Parsed(nodes=nodes, sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_WS, _WYO, _WYOMING, _SECTION_OF):
            for match in pattern.finditer(text):
                found.add(cite_for(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        for prefix in ("Wyo. Stat. § ", "Wyo. Stat. ch. ", "Wyo. Stat. tit. "):
            if cite.startswith(prefix):
                return cite.removeprefix(prefix)
        return cite


CODE = WyomingStatutes()
