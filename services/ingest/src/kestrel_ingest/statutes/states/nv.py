"""The Nevada Revised Statutes from the Legislative Counsel Bureau (K-656, decision 0666).

`leg.state.nv.us/NRS/` lists every title and chapter, and one page carries a whole chapter's
sections with a revision stamp. Its robots.txt allows the NRS (it disallows only reports,
exhibits, and a few fiscal notes), and the text is public law. There is no bulk archive, so a
read is one request per chapter.

The cite is `Nev. Rev. Stat. § 613.330`; a chapter is `Nev. Rev. Stat. ch. 613` and a title is
`Nev. Rev. Stat. tit. 54`. Only the section text is kept; the page's source notes are dropped.
"""

from __future__ import annotations

import html
import re
from typing import Any
from urllib.parse import urljoin, urlsplit

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

HOME = "https://www.leg.state.nv.us/NRS/"

_ITEM = re.compile(
    r'<h3 class="card-title h5">\s*TITLE\s+([0-9A-Z]+)\s*[—–-]\s*([^<]+?)\s*</h3>'
    r'|<li[^>]*>\s*<a href="(NRS-[0-9A-Z]+\.html)">Chapter\s+([0-9A-Z]+)</a>'
    r"\s*[—–-]\s*([^<]+?)\s*</li>",
    re.I,
)
_TITLE_HEAD = re.compile(
    r'<h3 class="card-title h5">\s*TITLE\s+([0-9A-Z]+)\s*[—–-]\s*([^<]+?)\s*</h3>', re.I
)
_CHAPTER_TITLE = re.compile(r"<title>NRS:\s*CHAPTER\s+([0-9A-Z]+)\s*-\s*([^<\[]+)", re.I)
_BLOCK = re.compile(r'<p class="SectBody">(.*?)</p>', re.I | re.S)
_SECTION_HEAD = re.compile(
    r'<a name=["\']?NRS[0-9A-Z]+Sec[0-9A-Za-z]+["\']?\s*></a>.*?'
    r'<span\s+class="Section">([0-9A-Z.]+)</span>.*?'
    r'<span\s+class="Leadline">(.*?)</span>',
    re.I | re.S,
)
_CHARSET = re.compile(rb"charset=[\"']?([\w-]+)", re.I)
_TAG = re.compile(r"<[^>]+>")
_ARTIFACT = re.compile(r"[\uE000-\uF8FF\uFFFD\u25CF\u2022]+")

_NV_SECTION = r"\d+[A-Z]?\.\d+[A-Za-z0-9]*"
_NV_CHAPTER = r"\d+[A-Z]?"
_SECTION_CITES = (
    re.compile(rf"\bNRS\s*(?:§{{1,2}}\s*)?({_NV_SECTION})\b", re.I),
    re.compile(rf"\bNev\.\s*Rev\.\s*Stat\.\s*(?:§{{1,2}}\s*)?({_NV_SECTION})\b", re.I),
    re.compile(
        rf"\b(?:sections?|secs?\.?)\s+({_NV_SECTION})\s+of\s+(?:the\s+)?"
        r"(?:NRS|Nevada\s+Revised\s+Statutes)\b",
        re.I,
    ),
)
_CHAPTER_CITES = (
    re.compile(rf"\bNRS\s+(?:chapter|ch\.)\s*({_NV_CHAPTER})\b", re.I),
    re.compile(rf"\bNev\.\s*Rev\.\s*Stat\.\s+ch\.\s*({_NV_CHAPTER})\b", re.I),
)


def _clean(fragment: str) -> str:
    text = html.unescape(_TAG.sub(" ", fragment))
    return " ".join(_ARTIFACT.sub(" ", text).split())


def _text(payload: bytes) -> str:
    """The page in the character set it declares. The chapters are windows-1252, and reading them
    as UTF-8 lost every quotation mark (K-1191)."""
    declared = _CHARSET.search(payload[:4096])
    name = declared.group(1).decode("ascii").lower() if declared else "utf-8"
    if name in {"iso-8859-1", "latin-1"}:
        name = "windows-1252"  # what a browser reads for that name
    try:
        return payload.decode(name, "replace")
    except LookupError:
        return payload.decode("utf-8", "replace")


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
    return ".".join(_pad(p) for p in re.split(r"[.-]", number))


def _chapter_cite(number: str) -> str:
    return f"Nev. Rev. Stat. ch. {number}"


def _section_cite(number: str) -> str:
    return f"Nev. Rev. Stat. § {number}"


class NevadaStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:nv/government"
    abbr = "nv"
    name = "Nevada Revised Statutes"
    short = "Nev. Rev. Stat."
    prefixes = ("Nev. Rev. Stat.", "NRS")
    time_zone = "America/Los_Angeles"
    home_url = HOME
    source = "nv-nrs"
    hosts = ("www.leg.state.nv.us",)

    def plan(self, client: object) -> list[FetchUnit]:
        """The home page (for the titles) and one page per chapter."""
        raw = _payload(client, HOME)
        if raw is None:
            raise RuntimeError(f"no NRS index at {HOME}")
        page = _text(raw)
        units: list[FetchUnit] = [FetchUnit(url=HOME, kind="index", sort=0)]
        title: str | None = None
        sort = 0
        for match in _ITEM.finditer(page):
            if match.group(1) is not None:
                title = f"Nev. Rev. Stat. tit. {match.group(1)}"
                continue
            href = match.group(3)
            units.append(
                FetchUnit(
                    url=urljoin(HOME, href),
                    kind="chapter",
                    group=title,
                    sort=sort,
                )
            )
            sort += 1
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind == "index":
            return self._parse_index(payload)
        if unit.kind == "chapter":
            return self._parse_chapter(unit, payload)
        raise ValueError(f"{unit.kind}: unknown unit")

    def _parse_index(self, payload: bytes) -> Parsed:
        page = _text(payload)
        nodes: list[StateNode] = []
        for match in _TITLE_HEAD.finditer(page):
            number, heading = match.group(1), _clean(match.group(2))
            nodes.append(
                StateNode(
                    level="title",
                    cite=f"Nev. Rev. Stat. tit. {number}",
                    parent_cite=None,
                    sort_key=_sort_key(number),
                    heading=heading or None,
                    official_url=HOME,
                    depth=0,
                )
            )
        return Parsed(nodes=nodes)

    def _parse_chapter(self, unit: FetchUnit, payload: bytes) -> Parsed:
        path = urlsplit(unit.url).path
        number = re.search(r"NRS-([0-9A-Z]+)\.html$", path)
        if number is None:
            return Parsed()
        chapter = number.group(1)
        page = _text(payload)
        heading_match = _CHAPTER_TITLE.search(page)
        chapter_heading = _clean(heading_match.group(2)) if heading_match else None
        chapter_cite = _chapter_cite(chapter)
        parent = unit.group
        nodes: list[StateNode] = [
            StateNode(
                level="chapter",
                cite=chapter_cite,
                parent_cite=parent,
                sort_key=_sort_key(chapter),
                heading=chapter_heading,
                official_url=unit.url,
                depth=1 if parent else 0,
            )
        ]
        sections: list[Section] = []
        current: tuple[str, str] | None = None
        paragraphs: list[str] = []
        for block in _BLOCK.findall(page):
            head = _SECTION_HEAD.search(block)
            if head is not None:
                if current is not None:
                    _append(nodes, sections, chapter_cite, current, paragraphs, unit.url)
                current = (head.group(1), _clean(head.group(2)))
                # The section's text begins in the paragraph that names it (K-1191).
                opening = _clean(block[head.end() :])
                paragraphs = [opening] if opening else []
                continue
            if current is None:
                continue
            text = _clean(block)
            if text:
                paragraphs.append(text)
        if current is not None:
            _append(nodes, sections, chapter_cite, current, paragraphs, unit.url)
        return Parsed(nodes=nodes, sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in _SECTION_CITES:
            for match in pattern.finditer(text):
                found.add(_section_cite(match.group(1)))
        for pattern in _CHAPTER_CITES:
            for match in pattern.finditer(text):
                found.add(_chapter_cite(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        for prefix in ("Nev. Rev. Stat. § ", "Nev. Rev. Stat. ch. ", "Nev. Rev. Stat. tit. "):
            if cite.startswith(prefix):
                return cite[len(prefix) :]
        return cite


def _append(
    nodes: list[StateNode],
    sections: list[Section],
    chapter_cite: str,
    current: tuple[str, str],
    paragraphs: list[str],
    url: str,
) -> None:
    number, heading = current
    cite = _section_cite(number)
    body = "\n".join(paragraphs)
    chapter, _, section = number.partition(".")
    anchor = f"NRS{chapter}Sec{section}"
    nodes.append(
        StateNode(
            level="section",
            cite=cite,
            parent_cite=chapter_cite,
            sort_key=_sort_key(number),
            heading=heading or None,
            official_url=f"{url}#{anchor}",
            depth=2 if chapter_cite else 1,
        )
    )
    sections.append(Section(cite=cite, title=heading, body=body, history=None, notes=None))


CODE = NevadaStatutes()
