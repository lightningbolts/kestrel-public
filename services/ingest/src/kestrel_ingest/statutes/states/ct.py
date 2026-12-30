"""The Connecticut General Statutes from the General Assembly (K-656, decision 0666).

`cga.ct.gov/current/pub/` lists the titles, each title page lists its chapters, and one chapter
page carries the whole chapter. Its robots.txt allows the statutes (it disallows `/html/`,
`/asp/`, images, and a few other folders), and the text is public law. There is no bulk archive,
so a read is one request per chapter.

The cite is `Conn. Gen. Stat. § 31-12`; a chapter is `Conn. Gen. Stat. ch. 557` and a title is
`Conn. Gen. Stat. tit. 31`. Only the statute text is kept; the source, history, cross-reference,
and annotation paragraphs are dropped.
"""

from __future__ import annotations

import html
import re
from typing import Any
from urllib.parse import urljoin, urlsplit

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://www.cga.ct.gov/current/pub/titles.htm"
OFFICIAL = "https://www.cga.ct.gov/current/pub/"

_TITLE_ROW = re.compile(
    r'<a href="(title_[0-9a-z]+\.htm)"><span class="toc_ttl_desig">\s*Title\s+([0-9a-z]+)'
    r'\s*</span></a>.*?<a href="\1"><span class="toc_ttl_name">\s*(.*?)\s*</span></a>',
    re.I | re.S,
)
_CHAPTER_ROW = re.compile(
    r'<a class="toc_ch_link" href="(chap_[0-9a-z]+\.htm)">\s*Chapter\s+([0-9a-z]+)\s*</a>'
    r'.*?<a class="toc_ch_link" href="\1">\s*(.*?)\s*</a>',
    re.I | re.S,
)
_TITLE_NO = re.compile(r'<h1 class="title-no">\s*TITLE\s+([0-9A-Z]+)\s*</h1>', re.I)
_CHAPTER_NAME = re.compile(r'<h2 class="chap-name">\s*(.*?)\s*</h2>', re.I | re.S)
_CATCHLINE = re.compile(r'<span class="catchln" id="sec_([0-9a-z-]+)">(.*?)</span>', re.I | re.S)
_ANNOTATION = re.compile(
    r'<p class="(?:source|history|cross-ref|annotation|front-note)[^"]*">.*?</p>', re.I | re.S
)
_TAG = re.compile(r"<[^>]+>")
# "14-296aa" has two letters and "42a-9-101", as all of the commercial code, three parts (K-1215).
_CT_SECTION = r"\d+[a-z]*-\d+[a-z]*(?:-\d+[a-z]*)*"
_SECTION_NUMBER = re.compile(rf"^{_CT_SECTION}$")

_CT_CHAPTER = r"\d+[a-z]?"
_CITES = (
    (re.compile(rf"\bConn\.\s*Gen\.\s*Stat\.\s*(?:§{{1,2}}\s*)?({_CT_SECTION})\b", re.I), "§"),
    (re.compile(rf"\b(?:sections?|secs?\.?)\s+({_CT_SECTION})\b", re.I), "§"),
    (
        re.compile(
            rf"\b(?:section|sections?)\s+({_CT_SECTION})\s+of\s+the\s+"
            r"(?:general\s+statutes|Connecticut\s+General\s+Statutes)\b",
            re.I,
        ),
        "§",
    ),
    (re.compile(rf"\bchapter\s+({_CT_CHAPTER})\b", re.I), "ch."),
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
    return ".".join(_pad(p) for p in number.split("-"))


def _section_cite(number: str) -> str:
    return f"Conn. Gen. Stat. § {number}"


def _chapter_cite(number: str) -> str:
    return f"Conn. Gen. Stat. ch. {number}"


class ConnecticutStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:ct/government"
    abbr = "ct"
    name = "Connecticut General Statutes"
    short = "Conn. Gen. Stat."
    prefixes = ("Conn. Gen. Stat.", "Connecticut General Statutes")
    time_zone = "America/New_York"
    home_url = ROOT
    source = "ct-cgs"
    hosts = ("www.cga.ct.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        """The titles page, each title page (for its chapters), and one page per chapter."""
        raw = _payload(client, ROOT)
        if raw is None:
            raise RuntimeError(f"no statute titles at {ROOT}")
        page = raw.decode("utf-8", "replace")
        units: list[FetchUnit] = [FetchUnit(url=ROOT, kind="titles", sort=0)]
        sort = 0
        for href, _, _ in _TITLE_ROW.findall(page):
            title_url = urljoin(ROOT, href)
            title_page = _payload(client, title_url)
            if title_page is None:
                raise RuntimeError(f"no Connecticut title page at {title_url}")
            units.append(FetchUnit(url=title_url, kind="title", sort=sort))
            for chapter_href, _, _ in _CHAPTER_ROW.findall(title_page.decode("utf-8", "replace")):
                units.append(
                    FetchUnit(
                        url=urljoin(title_url, chapter_href),
                        kind="chapter",
                        sort=sort,
                    )
                )
                sort += 1
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind == "titles":
            return self._parse_titles(payload)
        if unit.kind == "title":
            return self._parse_title(unit, payload)
        if unit.kind == "chapter":
            return self._parse_chapter(unit, payload)
        raise ValueError(f"{unit.kind}: unknown unit")

    def _parse_titles(self, payload: bytes) -> Parsed:
        page = payload.decode("utf-8", "replace")
        nodes: list[StateNode] = []
        for _, number, name in _TITLE_ROW.findall(page):
            nodes.append(
                StateNode(
                    level="title",
                    cite=f"Conn. Gen. Stat. tit. {number}",
                    parent_cite=None,
                    sort_key=_sort_key(number),
                    heading=_clean(name) or None,
                    official_url=f"{OFFICIAL}title_{number.lower()}.htm",
                    depth=0,
                )
            )
        return Parsed(nodes=nodes)

    def _parse_title(self, unit: FetchUnit, payload: bytes) -> Parsed:
        page = payload.decode("utf-8", "replace")
        number = _TITLE_NO.search(page)
        if number is None:
            parsed = re.search(r"title_([0-9a-z]+)\.htm$", urlsplit(unit.url).path)
            if parsed is None:
                return Parsed()
            title_number = parsed.group(1)
        else:
            title_number = number.group(1).lower()
        title_cite = f"Conn. Gen. Stat. tit. {title_number}"
        nodes: list[StateNode] = []
        for href, chapter, name in _CHAPTER_ROW.findall(page):
            nodes.append(
                StateNode(
                    level="chapter",
                    cite=_chapter_cite(chapter),
                    parent_cite=title_cite,
                    sort_key=_sort_key(chapter),
                    heading=_clean(name) or None,
                    official_url=urljoin(unit.url, href),
                    depth=1,
                )
            )
        return Parsed(nodes=nodes)

    def _parse_chapter(self, unit: FetchUnit, payload: bytes) -> Parsed:
        parsed = re.search(r"chap_([0-9a-z]+)\.htm$", urlsplit(unit.url).path)
        if parsed is None:
            return Parsed()
        chapter = parsed.group(1)
        page = payload.decode("utf-8", "replace")
        chapter_cite = _chapter_cite(chapter)
        matches = list(_CATCHLINE.finditer(page))
        nodes: list[StateNode] = []
        sections: list[Section] = []
        for index, match in enumerate(matches):
            number = match.group(1)
            if not _SECTION_NUMBER.match(number):
                continue
            end = matches[index + 1].start() if index + 1 < len(matches) else len(page)
            heading = _clean(match.group(2))
            label = re.match(r"Secs?\.\s*[0-9a-z-]+\.?\s*", heading, re.I)
            if label is not None:
                heading = heading[label.end() :].strip()
            segment = _ANNOTATION.sub("", page[match.end() : end])
            paragraphs = []
            for part in segment.split("</p>"):
                text = _clean(part)
                if text:
                    paragraphs.append(text)
            cite = _section_cite(number)
            nodes.append(
                StateNode(
                    level="section",
                    cite=cite,
                    parent_cite=chapter_cite,
                    sort_key=_sort_key(number),
                    heading=heading or None,
                    official_url=f"{unit.url}#sec_{number}",
                    depth=2,
                )
            )
            sections.append(
                Section(
                    cite=cite,
                    title=heading,
                    body="\n".join(paragraphs),
                    history=None,
                    notes=None,
                )
            )
        return Parsed(nodes=nodes, sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern, kind in _CITES:
            for match in pattern.finditer(text):
                if kind == "ch.":
                    found.add(_chapter_cite(match.group(1)))
                else:
                    found.add(_section_cite(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        for prefix in ("Conn. Gen. Stat. § ", "Conn. Gen. Stat. ch. ", "Conn. Gen. Stat. tit. "):
            if cite.startswith(prefix):
                return cite[len(prefix) :]
        return cite


CODE = ConnecticutStatutes()
