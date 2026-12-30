"""The Arizona Revised Statutes from the Legislature's own site (K-655, decision 0665).

`azleg.gov/arstitle/` lists the titles and says which session the compilation includes; each title
page (`arsDetail?title=N`) lists its chapters, articles, and sections, and each section is one small
HTML file under `/ars/<title>/<section>.htm`. There is no bulk archive, so a full read is one
listing per title plus one request per section. robots.txt sets `Crawl-delay: 120` for every agent,
so a first full read is slow; the survey accepted the source because it is the official free
publication and allows the read. The site says the official version is published by Thomson
Reuters, so only the statute text is kept, never the publisher's annotations or notes.

The cite is `A.R.S. § 23-1501`; a chapter is `A.R.S. tit. 23, ch. 1`. Arizona bill text writes
`Section 16-411, Arizona Revised Statutes`, `A.R.S. § 16-411`, and `section 16-544`.
"""

from __future__ import annotations

import html
import re
from urllib.parse import parse_qs, urlsplit

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://www.azleg.gov"
LIST = f"{ROOT}/arstitle/"
OFFICIAL = ROOT

_TITLE_LINK = re.compile(r'href="(https://www\.azleg\.gov/arsDetail\?title=\d+)"', re.I)
_UPDATED = re.compile(r"updated to include the revised sections from the ([^.]+)\.", re.I)
_TITLE_HEAD = re.compile(r'<h1[^>]*class="topTitle"[^>]*>(.*?)</h1>', re.I | re.S)
_CHAPTER_BLOCK = re.compile(
    r'<div id="chapter([0-9A-Za-z]+)" class="accordion">(.*?)'
    r'(?=<div id="chapter[0-9A-Za-z]+" class="accordion">|<main |<div class="footer)',
    re.I | re.S,
)
_CHAPTER_HEAD = re.compile(r'<div class="two-thirds">(.*?)</div>', re.I | re.S)
_ARTICLE_BLOCK = re.compile(
    r'<div class="article">(.*?)(?=<div class="article">|<div class="clearfix"></div>|$)',
    re.I | re.S,
)
_ARTICLE_HEAD = re.compile(
    r"<a[^>]*>Article\s+(\d+[A-Za-z]?)</a><span[^>]*>(.*?)</span>", re.I | re.S
)
_SECTION_ITEM = re.compile(
    r'<li class="colleft"><a class="stat"[^>]*'
    r'href="[^"]*?docName=https://www\.azleg\.gov(/ars/[^"]+?\.htm)"[^>]*>([^<]+)</a></li>'
    r'<li class="colright">(.*?)</li>',
    re.I | re.S,
)
_TAG = re.compile(r"<[^>]+>")

_SECTION_TITLE = re.compile(r"<title[^>]*>\s*([0-9A-Za-z.-]+)\s*-\s*(.*?)</title>", re.I | re.S)
_SECTION_HEAD = re.compile(
    r"<p>\s*<font color=GREEN>\s*([0-9A-Za-z.-]+)\s*</font>\.\s*"
    r"<font color=PURPLE>\s*<u>(.*?)</u>\s*</font>\s*</p>",
    re.I | re.S,
)
_PARAGRAPH = re.compile(r"<p[^>]*>(.*?)</p>", re.I | re.S)
_CREATED = re.compile(r"<!Creation Date:\s*([0-9/]+)>", re.I)

_CITE = re.compile(r"\bA\.?\s*R\.?\s*S\.?\s*(?:§+|sections?|secs?\.?)\s*(\d+-\d+(?:\.\d+)?)", re.I)
_BEFORE = re.compile(
    r"\bsections?\s+(\d+-\d+(?:\.\d+)?)\s*,?\s+(?:of\s+the\s+)?Arizona\s+Revised\s+Statutes",
    re.I,
)
_AFTER = re.compile(
    r"\bArizona\s+Revised\s+Statutes\s*,?\s*(?:section|sections|§+)\s*(\d+-\d+(?:\.\d+)?)",
    re.I,
)
_BARE = re.compile(r"\bsections?\s+(\d+-\d+(?:\.\d+)?)", re.I)


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


def title_cite(number: str) -> str:
    return f"A.R.S. tit. {number}"


def chapter_cite(title: str, chapter: str) -> str:
    return f"A.R.S. tit. {title}, ch. {chapter}"


def article_cite(title: str, chapter: str, article: str) -> str:
    return f"A.R.S. tit. {title}, ch. {chapter}, art. {article}"


def section_cite(number: str) -> str:
    return f"A.R.S. § {number}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(*parts: str) -> str:
    return ".".join(_pad(p) for p in parts)


def _title_from_url(url: str) -> str | None:
    query = parse_qs(urlsplit(url).query)
    values = query.get("title")
    return values[0] if values else None


class ArizonaCode:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:az/government"
    abbr = "az"
    name = "Arizona Revised Statutes"
    short = "A.R.S."
    prefixes = ("A.R.S.", "Arizona Revised Statutes")
    time_zone = "America/Phoenix"
    home_url = LIST
    source = "az-revised-statutes"
    hosts = ("www.azleg.gov", "azleg.gov")

    def _get(self, client: object, url: str) -> str:
        raw = client.get(url)  # type: ignore[attr-defined]
        if raw is None:
            return ""
        payload = getattr(raw, "payload", raw)
        return payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)

    def plan(self, client: object) -> list[FetchUnit]:
        landing = self._get(client, LIST)
        titles = sorted(
            set(_TITLE_LINK.findall(landing)), key=lambda item: _title_from_url(item) or ""
        )
        if not titles:
            raise RuntimeError(f"no titles on {LIST}")
        marker = None
        if match := _UPDATED.search(landing):
            marker = " ".join(match.group(1).split())
        units: list[FetchUnit] = []
        for url in titles:
            title = _title_from_url(url)
            if title is None:
                continue
            listing = self._get(client, url)
            if not _CHAPTER_BLOCK.search(listing) and not _SECTION_ITEM.search(listing):
                continue
            units.append(
                FetchUnit(
                    url=url,
                    kind="index",
                    stamp=marker,
                    group=title_cite(title),
                    sort=int(title),
                )
            )
            for chapter, block in _CHAPTER_BLOCK.findall(listing):
                group = chapter_cite(title, chapter)
                for path, _number, _heading in _section_items(block):
                    units.append(
                        FetchUnit(
                            url=f"{ROOT}{path}",
                            kind="section",
                            stamp=marker,
                            group=group,
                            sort=int(title),
                        )
                    )
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind == "index":
            return self._parse_index(unit, payload)
        if unit.kind == "section":
            return self._parse_section(unit, payload)
        raise ValueError(f"{unit.kind}: unknown unit")

    def _parse_index(self, unit: FetchUnit, payload: bytes) -> Parsed:
        title = _title_from_url(unit.url)
        if title is None:
            return Parsed()
        page = payload.decode("utf-8", "replace")
        head = _TITLE_HEAD.search(page)
        title_heading = _clean(head.group(1)) if head else ""
        title_heading = re.sub(rf"^Title\s+{re.escape(title)}\s*-\s*", "", title_heading).strip()
        nodes = [
            StateNode(
                level="title",
                cite=title_cite(title),
                parent_cite=None,
                sort_key=_sort_key(title),
                heading=title_heading or None,
                official_url=unit.url,
                depth=0,
            )
        ]
        sections: list[tuple[str, str, str, str, str]] = []
        for chapter, block in _CHAPTER_BLOCK.findall(page):
            chapter_heading_match = _CHAPTER_HEAD.search(block)
            chapter_heading = (
                _clean(chapter_heading_match.group(1)) if chapter_heading_match else None
            )
            parent = chapter_cite(title, chapter)
            nodes.append(
                StateNode(
                    level="chapter",
                    cite=parent,
                    parent_cite=title_cite(title),
                    sort_key=_sort_key(title, chapter),
                    heading=chapter_heading,
                    official_url=f"{unit.url}#chapter{chapter}",
                    depth=1,
                )
            )
            article_blocks = _ARTICLE_BLOCK.findall(block) or [block]
            for article_block in article_blocks:
                article_match = _ARTICLE_HEAD.search(article_block)
                article = article_match.group(1) if article_match else "1"
                article_heading = _clean(article_match.group(2)) if article_match else None
                article_parent = article_cite(title, chapter, article)
                nodes.append(
                    StateNode(
                        level="article",
                        cite=article_parent,
                        parent_cite=parent,
                        sort_key=_sort_key(title, chapter, article),
                        heading=article_heading,
                        official_url=f"{unit.url}#chapter{chapter}",
                        depth=2,
                    )
                )
                for path, number, heading in _section_items(article_block):
                    sections.append((path, number, heading, chapter, article))
        for path, number, heading, chapter, article in sections:
            nodes.append(
                StateNode(
                    level="section",
                    cite=section_cite(number),
                    parent_cite=article_cite(title, chapter, article),
                    sort_key=_sort_key(*number.split("-")),
                    heading=heading,
                    official_url=f"{ROOT}{path}",
                    depth=3,
                )
            )
        return Parsed(nodes=nodes)

    def _parse_section(self, unit: FetchUnit, payload: bytes) -> Parsed:
        page = payload.decode("utf-8", "replace")
        title_match = _SECTION_TITLE.search(page)
        head_match = _SECTION_HEAD.search(page)
        number = head_match.group(1) if head_match else None
        heading = _clean(head_match.group(2)) if head_match else None
        if number is None and title_match:
            number = title_match.group(1)
            heading = _clean(title_match.group(2))
        if number is None:
            return Parsed()
        paragraphs: list[str] = []
        start = head_match.end() if head_match else 0
        for part in _PARAGRAPH.findall(page[start:]):
            value = _clean(part)
            if value:
                paragraphs.append(value)
        body = "\n".join(paragraphs)
        section = Section(
            cite=section_cite(number),
            title=heading or "",
            body=body,
            history=None,
            notes=None,
        )
        return Parsed(sections=[section])

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_CITE, _BEFORE, _AFTER):
            for match in pattern.finditer(text):
                found.add(section_cite(match.group(1)))
        for match in _BARE.finditer(text):
            found.add(section_cite(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        suffix = cite.removeprefix("A.R.S. ")
        if suffix.startswith("tit. "):
            rest = suffix.removeprefix("tit. ")
            if ", ch. " in rest:
                return rest.replace(", ch. ", "-ch").replace(", art. ", "-art")
            return rest
        return suffix.removeprefix("§ ")


def _section_items(block: str) -> list[tuple[str, str, str]]:
    return [
        (match.group(1), _clean(match.group(2)), _clean(match.group(3)))
        for match in _SECTION_ITEM.finditer(block)
    ]


CODE = ArizonaCode()
