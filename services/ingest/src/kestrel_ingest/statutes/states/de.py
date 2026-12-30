"""The Delaware Code from the Delaware Code Online site (K-655, decision 0665).

The landing page lists each title, a title page lists its chapters, and one chapter page carries
the whole chapter's sections, so a full read is about 100 requests, not 15,000 section pages. The
site says it includes all acts enacted as of a date; that date is the stamp that lets an unchanged
chapter be skipped. robots.txt answers 404 (no disallow), the text is the State's official code
(prepared with LexisNexis editorial staff), and only the statute text is kept, never the
publisher's annotations or notes.

The cite is `Del. Code Ann. tit. 19, § 711`; a chapter is `Del. Code Ann. tit. 19, ch. 7`.
Delaware bill text writes `Amend § 3314, Title 19 of the Delaware Code`, `§ 711 of Title 19 of the
Delaware Code`, and `19 Del. C. § 711`.
"""

from __future__ import annotations

import html
import re
from urllib.parse import urljoin, urlsplit

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://delcode.delaware.gov"
LIST = f"{ROOT}/"
OFFICIAL = ROOT

_TITLE_LINK = re.compile(r'href="(?:&#xA;|\s)*(title[0-9A-Za-z]+)/index\.html(?:&#xA;|\s)*"', re.I)
_CHAPTER_LINK = re.compile(
    r'href="(?:&#xA;|\s)*([^"]*?c[0-9A-Za-z]+)/index\.html(?:&#xA;|\s)*"', re.I
)
_AS_OF = re.compile(r"all acts enacted as of ([A-Z][a-z]+ \d{1,2}, \d{4})", re.I)

_H1 = re.compile(r"<h1[^>]*>(.*?)</h1>", re.I | re.S)
_H3 = re.compile(r"<h3[^>]*>(.*?)</h3>", re.I | re.S)
_H4 = re.compile(r"<h4[^>]*>(.*?)</h4>", re.I | re.S)
_SECTION_BLOCK = re.compile(r'<div class="Section">(.*?)(?=<div class="Section">|$)', re.I | re.S)
_SECTION_HEAD = re.compile(
    r'<div class="SectionHead"[^>]*>\s*§\s*([0-9A-Za-z.-]+)\.\s*(.*?)</div>', re.I | re.S
)
_PARAGRAPH = re.compile(r"<p[^>]*>(.*?)</p>", re.I | re.S)
_TAG = re.compile(r"<[^>]+>")

_CITE = re.compile(
    r"\bDel\.?\s*Code\s*Ann\.?\s*tit\.?\s*(\d+[A-Za-z]?)\s*,?\s*§+\s*"
    r"(\d+[A-Za-z]?(?:-\d+[A-Za-z]?)*)",
    re.I,
)
_OF_TITLE = re.compile(
    r"§+\s*(\d+[A-Za-z]?(?:-\d+[A-Za-z]?)*)\s+of\s+Title\s+(\d+[A-Za-z]?)\s+of\s+the\s+"
    r"Delaware\s+Code",
    re.I,
)
_TITLE_OF = re.compile(
    r"\bTitle\s+(\d+[A-Za-z]?)\s+of\s+the\s+Delaware\s+Code\s*,?\s*§+\s*"
    r"(\d+[A-Za-z]?(?:-\d+[A-Za-z]?)*)",
    re.I,
)
_SECTION_TITLE_OF = re.compile(
    r"§+\s*(\d+[A-Za-z]?(?:-\d+[A-Za-z]?)*)\s*,?\s+Title\s+(\d+[A-Za-z]?)\s+of\s+the\s+"
    r"Delaware\s+Code",
    re.I,
)
_DEL_C = re.compile(
    r"\b(\d+[A-Za-z]?)\s+Del\.?\s*C\.?\s*§+\s*(\d+[A-Za-z]?(?:-\d+[A-Za-z]?)*)",
    re.I,
)


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


def title_cite(number: str) -> str:
    return f"Del. Code Ann. tit. {number}"


def chapter_cite(title: str, chapter: str) -> str:
    return f"Del. Code Ann. tit. {title}, ch. {chapter}"


def section_cite(title: str, section: str) -> str:
    return f"Del. Code Ann. tit. {title}, § {section}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(*parts: str) -> str:
    return ".".join(_pad(p) for p in parts)


def _title_number(path: str) -> str:
    return path[5:] if path[:5].lower() == "title" else path


def _chapter_number(path: str) -> str:
    match = re.search(r"/c([0-9A-Za-z]+)/index\.html$", path, re.I)
    if match is None:
        return path
    value = match.group(1)
    return str(int(value)) if value.isdigit() else value


class DelawareCode:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:de/government"
    abbr = "de"
    name = "Delaware Code"
    short = "Del. Code Ann."
    prefixes = ("Del. Code Ann.", "Del. C.", "Delaware Code")
    time_zone = "America/New_York"
    home_url = LIST
    source = "de-code"
    hosts = ("delcode.delaware.gov",)

    def _get(self, client: object, url: str) -> str:
        raw = client.get(url)  # type: ignore[attr-defined]
        if raw is None:
            return ""
        payload = getattr(raw, "payload", raw)
        return payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)

    def plan(self, client: object) -> list[FetchUnit]:
        landing = self._get(client, LIST)
        titles = sorted(
            {_title_number(path) for path in _TITLE_LINK.findall(landing)}, key=_sort_key
        )
        if not titles:
            raise RuntimeError(f"no titles on {LIST}")
        stamp = None
        if match := _AS_OF.search(landing):
            stamp = match.group(1)
        units: list[FetchUnit] = []
        for title in titles:
            title_url = f"{ROOT}/title{title}/index.html"
            title_text = self._get(client, title_url)
            for path in _CHAPTER_LINK.findall(title_text):
                chapter_url = urljoin(title_url, f"{path}/index.html")
                chapter = _chapter_number(chapter_url)
                units.append(
                    FetchUnit(
                        url=chapter_url,
                        kind="chapter",
                        stamp=stamp,
                        group=chapter_cite(title, chapter),
                        sort=int(re.match(r"\d+", title).group(0)),  # type: ignore[union-attr]
                    )
                )
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind != "chapter":
            raise ValueError(f"{unit.kind}: unknown unit")
        path = urlsplit(unit.url).path
        title = re.search(r"/title([0-9A-Za-z]+)/", path, re.I)
        chapter = re.search(r"/c([0-9A-Za-z]+)/", path, re.I)
        if title is None or chapter is None:
            return Parsed()
        title_number = title.group(1)
        chapter_number = _chapter_number(unit.url)
        page = payload.decode("utf-8", "replace")

        title_heading = None
        for match in _H4.finditer(page):
            value = _clean(match.group(1))
            if value:
                title_heading = value
                break
        chapter_heading = None
        for match in _H3.finditer(page):
            value = _clean(match.group(1))
            if value.upper().startswith("CHAPTER"):
                value = re.sub(r"^CHAPTER\s+[0-9A-Za-z.-]+\.?\s*", "", value, flags=re.I)
                chapter_heading = value or None
                break
        if chapter_heading is None:
            for match in _H1.finditer(page):
                value = _clean(match.group(1))
                if value.upper().startswith("CHAPTER"):
                    chapter_heading = value
                    break

        nodes: list[StateNode] = [
            StateNode(
                level="title",
                cite=title_cite(title_number),
                parent_cite=None,
                sort_key=_sort_key(title_number),
                heading=title_heading,
                official_url=f"{ROOT}/title{title_number}/index.html",
                depth=0,
            ),
            StateNode(
                level="chapter",
                cite=chapter_cite(title_number, chapter_number),
                parent_cite=title_cite(title_number),
                sort_key=_sort_key(title_number, chapter_number),
                heading=chapter_heading,
                official_url=unit.url,
                depth=1,
            ),
        ]
        sections: list[Section] = []
        for block in _SECTION_BLOCK.findall(page):
            head = _SECTION_HEAD.search(block)
            if head is None:
                continue
            number = head.group(1)
            heading = _clean(head.group(2)).rstrip(". ") or None
            body = "\n".join(value for part in _PARAGRAPH.findall(block) if (value := _clean(part)))
            cite = section_cite(title_number, number)
            nodes.append(
                StateNode(
                    level="section",
                    cite=cite,
                    parent_cite=chapter_cite(title_number, chapter_number),
                    sort_key=_sort_key(*number.split("-")),
                    heading=heading,
                    official_url=f"{unit.url}#{head.group(1)}",
                    depth=2,
                )
            )
            sections.append(
                Section(
                    cite=cite,
                    title=heading or "",
                    body=body,
                    history=None,
                    notes=None,
                )
            )
        return Parsed(nodes=nodes, sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for match in _CITE.finditer(text):
            found.add(section_cite(match.group(1), match.group(2)))
        for match in _OF_TITLE.finditer(text):
            found.add(section_cite(match.group(2), match.group(1)))
        for match in _TITLE_OF.finditer(text):
            found.add(section_cite(match.group(1), match.group(2)))
        for match in _SECTION_TITLE_OF.finditer(text):
            found.add(section_cite(match.group(2), match.group(1)))
        for match in _DEL_C.finditer(text):
            found.add(section_cite(match.group(1), match.group(2)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        suffix = cite.removeprefix("Del. Code Ann. tit. ")
        if ", § " in suffix:
            title, section = suffix.split(", § ", 1)
            return f"{title}-{section}"
        if ", ch. " in suffix:
            title, chapter = suffix.split(", ch. ", 1)
            return f"{title}-ch{chapter}"
        return suffix


CODE = DelawareCode()
