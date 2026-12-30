"""The Massachusetts General Laws from the General Court (K-656, decision 0666).

`malegislature.gov/Laws/GeneralLaws` lists the parts; a part page lists its titles, a title's
chapter list is a small AJAX answer, and a chapter page lists its sections. One page per section
carries the text. Its robots.txt allows every path, and the terms page reserves only images. The
statute text is public law. There is no bulk archive.

The cite is `Mass. Gen. Laws ch. 151B, § 4`; a chapter is `Mass. Gen. Laws ch. 151B`, a title is
`Mass. Gen. Laws tit. XXI`, and a part is `Mass. Gen. Laws pt. I`. Only the statute text is kept.
"""

from __future__ import annotations

import html
import re
from typing import Any
from urllib.parse import urljoin, urlsplit

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://malegislature.gov/Laws/GeneralLaws"
OFFICIAL = "https://malegislature.gov"
CHAPTERS_API = f"{ROOT}/GetChaptersForTitle"

_PART = re.compile(
    r'<a href="/Laws/GeneralLaws/Part([IVX]+)">.*?'
    r'<span class="part">Part\s+[IVX]+</span>.*?'
    r'<span class="partTitle">(.*?)</span>',
    re.I | re.S,
)
_TITLE_PANEL = re.compile(
    r"accordionAjaxLoad\('(\d+)',\s*'(\d+)',\s*'([^']+)'\)\">\s*Title\s+([IVX]+)\s*</a>"
    r".*?accordionAjaxLoad\('\1',\s*'\2',\s*'\3'\)\">\s*(.*?)\s*</a>",
    re.S,
)
_CHAPTER = re.compile(
    r'<a href="(/Laws/GeneralLaws/Part[IVX]+/Title[IVX]+/Chapter([0-9A-Za-z~]+))">\s*'
    r'<span class="chapter">Chapter\s+([0-9A-Za-z/]+)</span>\s*'
    r'<span class="chapterTitle">(.*?)</span>',
    re.I | re.S,
)
_SECTION_LINK = re.compile(
    r'href="(/Laws/GeneralLaws/Part[IVX]+/Title[IVX]+/Chapter[0-9A-Za-z~]+/'
    r"Section[0-9A-Za-z]+)\"",
    re.I,
)
_SECTION_HEAD = re.compile(
    r'<h2 id="skipTo"[^>]*>\s*Section\s+([0-9A-Za-z]+):\s*(?:<small>(.*?)</small>)?',
    re.I | re.S,
)
# Where the page starts a new line: a paragraph, a line break, a table row or a list item.
_BREAK = re.compile(r"</?(?:p|br|div|tr|li|h\d)\b[^>]*>", re.I)
_TAG = re.compile(r"<[^>]+>")

_MA_CHAPTER = r"\d+[A-Za-z]?"
_MA_SECTION = r"\d+[A-Za-z]?"
_CITES = (
    (
        re.compile(
            rf"\bsections?\s+({_MA_SECTION})\s+of\s+(?:said\s+)?chapter\s+({_MA_CHAPTER})\b",
            re.I,
        ),
        "section_of_chapter",
    ),
    (
        re.compile(rf"\bchapter\s+({_MA_CHAPTER})\s+of\s+the\s+General\s+Laws\b", re.I),
        "chapter",
    ),
    (
        re.compile(rf"\bMGL\s+c\.?\s*({_MA_CHAPTER})\s*,\s*(?:§\s*)?({_MA_SECTION})\b", re.I),
        "section",
    ),
    (
        re.compile(
            rf"\bMass\.\s*Gen\.\s*Laws\s+ch\.?\s*({_MA_CHAPTER})\s*,\s*§\s*({_MA_SECTION})\b",
            re.I,
        ),
        "section",
    ),
)


def _clean(fragment: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", fragment)).split())


def _payload(client: object, url: str) -> bytes | None:
    get = getattr(client, "get", None)
    if get is None:
        return None
    try:
        raw: Any = get(url)
    except Exception:
        return None
    if raw is None:
        return None
    body = getattr(raw, "payload", raw)
    if isinstance(body, bytes):
        return body
    if isinstance(body, (bytearray, memoryview)):
        return bytes(body)
    if isinstance(body, str):
        return body.encode()
    return None


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(p) for p in re.split(r"[.\-]", number))


_ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}


def _roman_value(number: str) -> int:
    total = 0
    for index, letter in enumerate(number):
        value = _ROMAN.get(letter, 0)
        later = _ROMAN.get(number[index + 1], 0) if index + 1 < len(number) else 0
        total += -value if value < later else value
    return total


def _roman_key(number: str) -> str:
    return f"{_roman_value(number):04d}"


def _chapter_cite(number: str) -> str:
    return f"Mass. Gen. Laws ch. {number}"


def _section_cite(chapter: str, section: str) -> str:
    return f"Mass. Gen. Laws ch. {chapter}, § {section}"


def _titles(page: str) -> list[tuple[str, str, str, str, str]]:
    """(part id, title id, code, roman numeral, name) for each title panel."""
    found: list[tuple[str, str, str, str, str]] = []
    for part_id, title_id, code, roman, name in _TITLE_PANEL.findall(page):
        found.append((part_id, title_id, code, roman, _clean(name)))
    return found


def _chapter_number(url: str) -> str | None:
    match = re.search(r"/Chapter([^/]+)/Section", url)
    return match.group(1).replace("~", "/") if match else None


class MassachusettsLaws:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:ma/government"
    abbr = "ma"
    name = "Massachusetts General Laws"
    short = "Mass. Gen. Laws"
    prefixes = ("Mass. Gen. Laws", "MGL")
    time_zone = "America/New_York"
    home_url = ROOT
    source = "ma-mgl"
    hosts = ("malegislature.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        """The parts, their titles, each title's chapter list, and one page per section."""
        raw = _payload(client, ROOT)
        if raw is None:
            raise RuntimeError(f"no General Laws index at {ROOT}")
        page = raw.decode("utf-8", "replace")
        units: list[FetchUnit] = [FetchUnit(url=ROOT, kind="index", sort=0)]
        sort = 0
        for part, _name in _PART.findall(page):
            part_url = f"{ROOT}/Part{part}"
            part_page = _payload(client, part_url)
            if part_page is None:
                raise RuntimeError(f"no General Laws part page at {part_url}")
            units.append(FetchUnit(url=part_url, kind="part", sort=sort))
            for part_id, title_id, code, _roman, _ in _titles(part_page.decode("utf-8", "replace")):
                chapters_url = f"{CHAPTERS_API}?partId={part_id}&titleId={title_id}&code={code}"
                chapters_page = _payload(client, chapters_url)
                if chapters_page is None:
                    raise RuntimeError(f"no General Laws chapter list at {chapters_url}")
                units.append(FetchUnit(url=chapters_url, kind="chapters", sort=sort))
                for href, _url_number, chapter, _ in _CHAPTER.findall(
                    chapters_page.decode("utf-8", "replace")
                ):
                    chapter_url = urljoin(OFFICIAL, href)
                    chapter_page = _payload(client, chapter_url)
                    if chapter_page is None:
                        raise RuntimeError(f"no General Laws chapter page at {chapter_url}")
                    for section_href in _SECTION_LINK.findall(
                        chapter_page.decode("utf-8", "replace")
                    ):
                        units.append(
                            FetchUnit(
                                url=urljoin(OFFICIAL, section_href),
                                kind="section",
                                group=_chapter_cite(chapter),
                                sort=sort,
                            )
                        )
                        sort += 1
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind == "index":
            return self._parse_index(payload)
        if unit.kind == "part":
            return self._parse_part(unit, payload)
        if unit.kind == "chapters":
            return self._parse_chapters(unit, payload)
        if unit.kind == "section":
            return self._parse_section(unit, payload)
        raise ValueError(f"{unit.kind}: unknown unit")

    def _parse_index(self, payload: bytes) -> Parsed:
        page = payload.decode("utf-8", "replace")
        nodes: list[StateNode] = []
        for part, name in _PART.findall(page):
            nodes.append(
                StateNode(
                    level="part",
                    cite=f"Mass. Gen. Laws pt. {part}",
                    parent_cite=None,
                    sort_key=_roman_key(part),
                    heading=_clean(name) or None,
                    official_url=f"{ROOT}/Part{part}",
                    depth=0,
                )
            )
        return Parsed(nodes=nodes)

    def _parse_part(self, unit: FetchUnit, payload: bytes) -> Parsed:
        part = re.search(r"/Part([IVX]+)$", urlsplit(unit.url).path)
        if part is None:
            return Parsed()
        part_cite = f"Mass. Gen. Laws pt. {part.group(1)}"
        page = payload.decode("utf-8", "replace")
        nodes: list[StateNode] = []
        for _, _, _, roman, name in _titles(page):
            nodes.append(
                StateNode(
                    level="title",
                    cite=f"Mass. Gen. Laws tit. {roman}",
                    parent_cite=part_cite,
                    sort_key=_roman_key(roman),
                    heading=name or None,
                    official_url=f"{ROOT}/Part{part.group(1)}/Title{roman}",
                    depth=1,
                )
            )
        return Parsed(nodes=nodes)

    def _parse_chapters(self, unit: FetchUnit, payload: bytes) -> Parsed:
        code = re.search(r"(?:^|&)code=([^&]+)", urlsplit(unit.url).query)
        if code is None:
            return Parsed()
        title_cite = f"Mass. Gen. Laws tit. {code.group(1)}"
        page = payload.decode("utf-8", "replace")
        nodes: list[StateNode] = []
        for href, _url_number, chapter, name in _CHAPTER.findall(page):
            nodes.append(
                StateNode(
                    level="chapter",
                    cite=_chapter_cite(chapter),
                    parent_cite=title_cite,
                    sort_key=_sort_key(chapter),
                    heading=_clean(name) or None,
                    official_url=urljoin(OFFICIAL, href),
                    depth=2,
                )
            )
        return Parsed(nodes)

    def _parse_section(self, unit: FetchUnit, payload: bytes) -> Parsed:
        chapter = _chapter_number(unit.url)
        head = _SECTION_HEAD.search(payload.decode("utf-8", "replace"))
        if chapter is None or head is None:
            return Parsed()
        section = head.group(1)
        heading = _clean(head.group(2) or "")
        page = payload.decode("utf-8", "replace")
        end = page.find("<script", head.end())
        if end < 0:
            end = page.find("</main", head.end())
        region = page[head.end() : end if end > head.end() else len(page)]
        lines = (" ".join(html.unescape(_TAG.sub(" ", x)).split()) for x in _BREAK.split(region))
        body = "\n".join(line for line in lines if line)
        cite = _section_cite(chapter, section)
        node = StateNode(
            level="section",
            cite=cite,
            parent_cite=_chapter_cite(chapter),
            sort_key=f"{_sort_key(chapter)}.{_sort_key(section)}",
            heading=heading or None,
            official_url=unit.url,
            depth=3,
        )
        return Parsed(
            nodes=[node],
            sections=[Section(cite=cite, title=heading, body=body, history=None, notes=None)],
        )

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern, kind in _CITES:
            for match in pattern.finditer(text):
                if kind == "chapter":
                    found.add(_chapter_cite(match.group(1)))
                elif kind == "section_of_chapter":
                    found.add(_section_cite(match.group(2), match.group(1)))
                else:
                    found.add(_section_cite(match.group(1), match.group(2)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        rest = cite.removeprefix("Mass. Gen. Laws ")
        rest = rest.removeprefix("pt. ").removeprefix("tit. ")
        if rest.startswith("ch. "):
            rest = rest[len("ch. ") :]
            return rest.replace(", § ", "-").replace("/", "-")
        return rest


CODE = MassachusettsLaws()
