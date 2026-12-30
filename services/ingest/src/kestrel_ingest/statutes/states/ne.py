"""The Nebraska Revised Statutes from the Legislature's own site (K-657).

`nebraskalegislature.gov/laws/` is the Revisor of Statutes' public site. Its
`browse-statutes.php` lists every chapter; `browse-chapters.php?chapter=48` lists a chapter's
sections and captions, and `display-chapters.php?chapter=48` carries the whole chapter's text in
one page. A chapter is therefore two requests, not one request per section. The page also prints
the site's own `Last updated May 27, 2026`, which stamps every unit so an unchanged chapter is
skipped on the next run.

The pages carry the Revisor's annotations and source notes next to the statute text. Only the
text between a section's caption and its `Source:`/`Annotations` block is kept. The cite is
`Neb. Rev. Stat. § 48-1104`; a chapter is `Neb. Rev. Stat. ch. 48`.

Robots.txt asks for `Crawl-delay: 3` and disallows only the search pages; the statutes are public
law and the site's disclaimer raises no bar (decision 0667).
"""

from __future__ import annotations

import html
import re
from typing import Any

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://nebraskalegislature.gov"
STATUTES = f"{ROOT}/laws/statutes.php"
BROWSE = f"{ROOT}/laws/browse-statutes.php"
OFFICIAL = f"{ROOT}/laws/statutes.php"
SHORT = "Neb. Rev. Stat."

_LAST_UPDATED = re.compile(r"Last updated\s+([A-Z][a-z]+\s+\d{1,2},\s+\d{4})")
_CHAPTER_ROW = re.compile(
    r'<a href="/laws/browse-chapters\.php\?chapter=(\d+[A-Za-z]?)"[^>]*>.*?</a></span>'
    r"\s*<span[^>]*>([^<]*)</span>",
    re.S | re.I,
)
_CHAPTER_HEAD = re.compile(r"Revised Statutes Chapter\s+(\d+[A-Za-z]?)\s*-\s*([^<]+)")
_SECTION_ROW = re.compile(
    r'<a href="/laws/statutes\.php\?statute=([0-9A-Za-z.-]+)">'
    r'<span class="sr-only">View Statute </span>[^<]*</a></span>'
    r"\s*<span[^>]*>([^<]*)</span>",
    re.S | re.I,
)
_PRINT = re.compile(r'<div class="printwidth">(.*?)(?=<div class="printwidth">|</body>)', re.S)
_SECTION_HEAD = re.compile(
    r"<strong>\s*(\d+[A-Za-z]?-\d+[A-Za-z0-9.]*)\.\s*(.*?)</strong>", re.S | re.I
)

_CODE = r"(?:Neb\.?\s*Rev\.?\s*Stat\.?|Nebraska\s+Revised\s+Statutes?)"
_CITE = re.compile(
    rf"\b{_CODE}\s*,?\s*(?:§{{1,2}}\s*)?(\d+[A-Za-z]?-\d+(?:\.\d+)?[A-Za-z]?)(?![\w-])",
    re.I,
)
_OF = re.compile(
    r"\bsections?\s+(\d+[A-Za-z]?-\d+(?:\.\d+)?[A-Za-z]?)(?![\w-])"
    r"(?:\s*(?:,|or|and)\s*(\d+[A-Za-z]?-\d+(?:\.\d+)?[A-Za-z]?)(?![\w-]))?"
    r"\s*,?\s*(?:of\s+the\s+)?"
    r"(?:Reissue\s+Revised\s+Statutes\s+of\s+Nebraska|Nebraska\s+Revised\s+Statutes?)\b",
    re.I,
)
_BARE = re.compile(r"\bsections?\s+(\d+[A-Za-z]?-\d+(?:\.\d+)?[A-Za-z]?)(?![\w-])", re.I)
_BARE_OR = re.compile(
    r"\bsections?\s+\d+[A-Za-z]?-\d+[A-Za-z0-9.]*\s+(?:or|and)\s+"
    r"(\d+[A-Za-z]?-\d+(?:\.\d+)?[A-Za-z]?)(?![\w-])",
    re.I,
)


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


def cite_for_chapter(number: str) -> str:
    return f"{SHORT} ch. {number}"


def cite_for_section(number: str) -> str:
    return f"{SHORT} § {number}"


class NebraskaStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:ne/government"
    abbr = "ne"
    name = "Nebraska Revised Statutes"
    short = SHORT
    prefixes = ("Neb. Rev. Stat.", "Nebraska Revised Statutes")
    time_zone = "America/Chicago"
    home_url = OFFICIAL
    source = "ne-statutes"
    hosts = ("nebraskalegislature.gov",)

    def plan(self, client: Any) -> list[FetchUnit]:
        """The chapters the index lists, each with its section list and its full text."""
        stamp: str | None = None
        updated = _LAST_UPDATED.search(_payload(client.get(STATUTES)).decode("utf-8", "replace"))
        if updated is not None:
            stamp = updated.group(1)

        page = _payload(client.get(BROWSE)).decode("utf-8", "replace")
        chapters: dict[str, str] = {}
        for match in _CHAPTER_ROW.finditer(page):
            chapters.setdefault(match.group(1), _clean(match.group(2)))
        if not chapters:
            raise RuntimeError(f"no chapters on {BROWSE}")

        units: list[FetchUnit] = []
        for number in sorted(chapters, key=_leading_int):
            group = cite_for_chapter(number)
            sort = _leading_int(number)
            units.extend(
                [
                    FetchUnit(
                        url=f"{ROOT}/laws/browse-chapters.php?chapter={number}",
                        kind="chapter",
                        stamp=stamp,
                        group=group,
                        sort=sort,
                    ),
                    FetchUnit(
                        url=f"{ROOT}/laws/display-chapters.php?chapter={number}",
                        kind="text",
                        stamp=stamp,
                        group=group,
                        sort=sort,
                    ),
                ]
            )
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind == "chapter":
            return self._parse_chapter(payload)
        if unit.kind == "text":
            return self._parse_text(payload)
        raise ValueError(f"{unit.kind}: unknown unit")

    def _parse_chapter(self, payload: bytes) -> Parsed:
        page = payload.decode("utf-8", "replace")
        head = _CHAPTER_HEAD.search(page)
        if head is None:
            return Parsed()
        number = head.group(1)
        chapter = cite_for_chapter(number)
        nodes: list[StateNode] = [
            StateNode(
                "chapter",
                chapter,
                None,
                _sort_key(number),
                _clean(head.group(2)) or None,
                f"{ROOT}/laws/browse-chapters.php?chapter={number}",
                0,
            )
        ]
        seen: set[str] = set()
        for match in _SECTION_ROW.finditer(page):
            section_number = _clean(match.group(1))
            cite = cite_for_section(section_number)
            if cite in seen:
                continue
            seen.add(cite)
            nodes.append(
                StateNode(
                    "section",
                    cite,
                    chapter,
                    _sort_key(section_number),
                    _clean(match.group(2)) or None,
                    f"{ROOT}/laws/statutes.php?statute={section_number}",
                    1,
                )
            )
        return Parsed(nodes=nodes)

    def _parse_text(self, payload: bytes) -> Parsed:
        page = payload.decode("utf-8", "replace")
        sections: list[Section] = []
        seen: set[str] = set()
        for block in _PRINT.findall(page):
            head = _SECTION_HEAD.search(block)
            if head is None:
                continue
            number = head.group(1)
            cite = cite_for_section(number)
            if cite in seen:
                continue
            heading = _clean(head.group(2)).rstrip(".")
            end = len(block)
            for marker in ('<div class="source">', '<div class="anno">', '<div class="cross">'):
                found = block.find(marker, head.end())
                if found != -1:
                    end = min(end, found)
            body = self._paragraphs(block[head.end() : end])
            if not body:
                continue
            seen.add(cite)
            sections.append(Section(cite=cite, title=heading, body=body, history=None, notes=None))
        return Parsed(sections=sections)

    @staticmethod
    def _paragraphs(fragment: str) -> str:
        text = re.sub(r"</p\s*>|<br\s*/?>", "\n", fragment, flags=re.I)
        text = re.sub(r"<[^>]+>", " ", text)
        text = html.unescape(text)
        lines = [_clean(line) for line in text.splitlines()]
        return "\n".join(line for line in lines if line)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_CITE, _OF, _BARE, _BARE_OR):
            for match in pattern.finditer(text):
                for number in match.groups():
                    if number:
                        found.add(cite_for_section(number))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        for prefix in (f"{SHORT} § ", f"{SHORT} ch. ", SHORT):
            if cite.startswith(prefix):
                return cite[len(prefix) :].strip()
        return cite


CODE = NebraskaStatutes()
