"""The Montana Code Annotated from the Legislature's own site (K-656, decision 0666).

`mca.legmt.gov` publishes the MCA as one page per title, chapter, part, and section. Its
`robots.txt` answers 404 (so everything is allowed), its help page says each section is its own
page, and the section text is public law. There is no bulk archive and no listing stamp, so a
read walks the small index pages to find each section and fetches every section page.

The cite is `Mont. Code Ann. § 39-51-101`; a chapter is `Mont. Code Ann. ch. 39-51` and a part is
`Mont. Code Ann. ch. 39-51, part 1`. Only the statute text is kept; the page's History line is an
editorial note and is dropped.
"""

from __future__ import annotations

import html
import re
from typing import Any
from urllib.parse import urljoin, urlsplit

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://mca.legmt.gov/bills/mca/index.html"
BASE = "https://mca.legmt.gov/bills/mca/"

_ANCHOR = re.compile(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.I | re.S)
_TITLE_HREF = re.compile(r"title_\d+/chapters_index\.html$")
_CHAPTER_HREF = re.compile(r"chapter_\d+/parts_index\.html$")
_PART_HREF = re.compile(r"part_\d+/sections_index\.html$")
_SECTION_HREF = re.compile(r"section_\d+/[0-9]+-[0-9]+-[0-9]+-[0-9]+\.html$")

_TITLE_HEAD = re.compile(r"<h4 class=\"section-title-title\">(.*?)</h4>", re.I | re.S)
_CHAPTER_HEAD = re.compile(r"<h3 class=\"section-chapter-title\">(.*?)</h3>", re.I | re.S)
_PART_HEAD = re.compile(r"<h2 class=\"section-part-title\">(.*?)</h2>", re.I | re.S)
_SECTION_HEAD = re.compile(r"<h1 class=\"section-section-title\">(.*?)</h1>", re.I | re.S)
_CITATION = re.compile(r'<span class="citation">\s*([0-9A-Za-z.-]+)\s*</span>', re.I)
_CONTENT = re.compile(r'<div class="section-content">(.*?)</div>', re.I | re.S)
_CATCHLINE = re.compile(
    r'<span class="catchline">(?:<span class="citation">[^<]*</span>)?[^<]*</span>',
    re.I | re.S,
)
_TAG = re.compile(r"<[^>]+>")

_TITLE_NUMBER = re.compile(r"^TITLE\s+([0-9A-Z]+)\.?\s*(.*)$", re.I)
_CHAPTER_NUMBER = re.compile(r"^CHAPTER\s+([0-9A-Z]+)\.?\s*(.*)$", re.I)
_PART_NUMBER = re.compile(r"^PART\s+([0-9A-Z]+)\.?\s*(.*)$", re.I)

_MT_SECTION = r"\d+[A-Za-z]?-\d+[A-Za-z]?-\d+[A-Za-z]?"
_MT_CODE = r"(?:Mont\.\s*Code\s*Ann\.|Montana\s+Code\s+Annotated)"
_CITES = (
    re.compile(rf"\b{_MT_CODE}\s*,?\s*(?:§{{1,2}}\s*|sections?\s+)?({_MT_SECTION})\b", re.I),
    re.compile(rf"\b(?:sections?|secs?\.?)\s+({_MT_SECTION})\s+of\s+(?:the\s+)?{_MT_CODE}\b", re.I),
    re.compile(rf"\b({_MT_SECTION})\s*,?\s*MCA\b", re.I),
    re.compile(rf"\bMCA\s*(?:§{{1,2}}\s*)?({_MT_SECTION})\b", re.I),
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


def _links(page: str, pattern: re.Pattern[str], base: str) -> list[str]:
    out: list[str] = []
    for href, _ in _ANCHOR.findall(page):
        url = urljoin(base, href)
        if pattern.search(urlsplit(url).path):
            out.append(url)
    return out


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(p) for p in number.split("-"))


def cite_for(number: str) -> str:
    return f"Mont. Code Ann. § {number}"


class MontanaCode:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:mt/government"
    abbr = "mt"
    name = "Montana Code Annotated"
    short = "Mont. Code Ann."
    prefixes = ("Mont. Code Ann.", "Montana Code Annotated", "MCA")
    time_zone = "America/Denver"
    home_url = ROOT
    source = "mt-code"
    hosts = ("mca.legmt.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        """Every section page, found by walking the title, chapter, and part indexes."""
        index = _payload(client, ROOT)
        if index is None:
            raise RuntimeError(f"no MCA index at {ROOT}")
        units: list[FetchUnit] = []
        sort = 0
        for title_url in _links(index.decode("utf-8", "replace"), _TITLE_HREF, ROOT):
            chapters = _payload(client, title_url)
            if chapters is None:
                raise RuntimeError(f"no MCA title index at {title_url}")
            for chapter_url in _links(
                chapters.decode("utf-8", "replace"), _CHAPTER_HREF, title_url
            ):
                parts = _payload(client, chapter_url)
                if parts is None:
                    raise RuntimeError(f"no MCA chapter index at {chapter_url}")
                page = parts.decode("utf-8", "replace")
                for part_url in _links(page, _PART_HREF, chapter_url):
                    sections = _payload(client, part_url)
                    if sections is None:
                        raise RuntimeError(f"no MCA part index at {part_url}")
                    for section_url in _links(
                        sections.decode("utf-8", "replace"), _SECTION_HREF, part_url
                    ):
                        units.append(FetchUnit(url=section_url, kind="section", sort=sort))
                        sort += 1
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind != "section":
            raise ValueError(f"{unit.kind}: unknown unit")
        page = payload.decode("utf-8", "replace")
        citation = _CITATION.search(page)
        if citation is None:
            return Parsed()
        number = citation.group(1)
        title_head, title_num, title_name = _heading(_TITLE_HEAD, _TITLE_NUMBER, page)
        chapter_head, chapter_num, chapter_name = _heading(_CHAPTER_HEAD, _CHAPTER_NUMBER, page)
        part_head, part_num, part_name = _heading(_PART_HEAD, _PART_NUMBER, page)
        section = _SECTION_HEAD.search(page)
        heading = _clean(section.group(1)) if section else None
        content = _CONTENT.search(page)
        body = ""
        if content is not None:
            raw = _CATCHLINE.sub("", content.group(1))
            paragraphs = [_clean(part) for part in re.split(r"</p\s*>", raw, flags=re.I)]
            body = "\n".join(part for part in paragraphs if part)

        nodes: list[StateNode] = []
        parent: str | None = None
        if title_num:
            cite = f"Mont. Code Ann. tit. {title_num}"
            nodes.append(
                StateNode(
                    level="title",
                    cite=cite,
                    parent_cite=None,
                    sort_key=_sort_key(title_num),
                    heading=title_name or None,
                    official_url=_index_url(unit.url, "title"),
                    depth=0,
                )
            )
            parent = cite
        chapter_cite: str | None = None
        if chapter_num and title_num:
            chapter_cite = f"Mont. Code Ann. ch. {title_num}-{chapter_num}"
            nodes.append(
                StateNode(
                    level="chapter",
                    cite=chapter_cite,
                    parent_cite=parent,
                    sort_key=_sort_key(f"{title_num}-{chapter_num}"),
                    heading=chapter_name or None,
                    official_url=_index_url(unit.url, "chapter"),
                    depth=1,
                )
            )
            parent = chapter_cite
        if part_num and chapter_cite:
            cite = f"Mont. Code Ann. ch. {title_num}-{chapter_num}, part {part_num}"
            nodes.append(
                StateNode(
                    level="part",
                    cite=cite,
                    parent_cite=parent,
                    sort_key=f"{_sort_key(f'{title_num}-{chapter_num}')}.{_pad(part_num)}",
                    heading=part_name or None,
                    official_url=_index_url(unit.url, "part"),
                    depth=2,
                )
            )
            parent = cite
        cite = cite_for(number)
        nodes.append(
            StateNode(
                level="section",
                cite=cite,
                parent_cite=parent,
                sort_key=_sort_key(number),
                heading=heading,
                official_url=unit.url,
                depth=3 if part_num and chapter_cite else 2,
            )
        )
        section_text = Section(cite=cite, title=heading or "", body=body, history=None, notes=None)
        return Parsed(nodes=nodes, sections=[section_text])

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in _CITES:
            for match in pattern.finditer(text):
                found.add(cite_for(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        rest = cite.removeprefix("Mont. Code Ann. ")
        if rest.startswith("§ "):
            return rest[2:]
        if rest.startswith("tit. "):
            return rest[len("tit. ") :]
        if rest.startswith("ch. "):
            return rest[len("ch. ") :].replace(", part ", "-")
        return rest


def _heading(
    pattern: re.Pattern[str], number: re.Pattern[str], page: str
) -> tuple[str | None, str | None, str]:
    match = pattern.search(page)
    if match is None:
        return None, None, ""
    text = _clean(match.group(1))
    found = number.match(text)
    if found is None:
        return text, None, ""
    return text, found.group(1), found.group(2).strip()


def _index_url(section_url: str, level: str) -> str:
    parts = urlsplit(section_url)
    pieces = parts.path.split("/")
    try:
        title = next(p for p in pieces if p.startswith("title_"))
        chapter = next(p for p in pieces if p.startswith("chapter_"))
        part = next(p for p in pieces if p.startswith("part_"))
    except StopIteration:
        return section_url
    root = "/".join(pieces[: pieces.index(title)])
    if level == "title":
        return f"{parts.scheme}://{parts.netloc}{root}/{title}/chapters_index.html"
    if level == "chapter":
        return f"{parts.scheme}://{parts.netloc}{root}/{title}/{chapter}/parts_index.html"
    return f"{parts.scheme}://{parts.netloc}{root}/{title}/{chapter}/{part}/sections_index.html"


CODE = MontanaCode()
