"""The Rhode Island General Laws from the General Assembly's web server (K-655, decision 0665).

`webserver.rilegislature.gov/Statutes/` lists each title; a title's `INDEX.HTM` lists its chapters,
a chapter's `INDEX.htm` lists its sections, and each section is one small HTML page. There is no
bulk file or whole-title page, so a full read is about 12,000 section pages. robots.txt answers 404
(no disallow), the host serves the legislature's publication of the General Laws with no terms page,
and the text is public law. The pages are produced with LexisNexis markup; only the statute text is
kept, never the annotations.

The cite is `R.I. Gen. Laws § 28-5-7`; a chapter is `R.I. Gen. Laws tit. 28, ch. 5`. Rhode Island
bill text writes `R.I. Gen. Laws § 28-5-7`, `§ 28-5-7`, and `section 28-5-7 of the general laws`.
"""

from __future__ import annotations

import html
import re
from urllib.parse import urljoin, urlsplit

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://webserver.rilegislature.gov"
LIST = f"{ROOT}/Statutes/"
OFFICIAL = ROOT

_TITLE_LINK = re.compile(r'href="\s*(TITLE[0-9A-Za-z]+)/INDEX\.HTM\s*"', re.I)
_CHAPTER_LINK = re.compile(r'href="\s*([0-9A-Za-z.-]+)/INDEX\.HTM\s*"', re.I)
_SECTION_LINK = re.compile(r'href="\s*([0-9A-Za-z._-]+\.HTM)\s*"', re.I)

_H1 = re.compile(r"<h1[^>]*>(.*?)</h1>", re.I | re.S)
_H2 = re.compile(r"<h2[^>]*>(.*?)</h2>", re.I | re.S)
_H3 = re.compile(r"<h3[^>]*>(.*?)</h3>", re.I | re.S)
_SECTION_HEAD = re.compile(
    r"<b>\s*§(?:&nbsp;|\s)*([0-9A-Za-z.-]+)\.(?:&nbsp;|\s)*([^<]+?)</b>",
    re.I | re.S,
)
_PARAGRAPH = re.compile(r"<p[^>]*>(.*?)</p>", re.I | re.S)
_TAG = re.compile(r"<[^>]+>")

_CITE = re.compile(
    r"\bR\.?\s*I\.?\s*Gen\.?\s*Laws\s*,?\s*(?:§+|sections?|secs?\.?)\s*"
    r"(\d+[A-Za-z]?-\d+[A-Za-z]?-\d+[A-Za-z]?(?:\.\d+)?)",
    re.I,
)
_OF_GENERAL_LAWS = re.compile(
    r"\b(?:section|sections|secs?\.?)\s+"
    r"(\d+[A-Za-z]?-\d+[A-Za-z]?-\d+[A-Za-z]?(?:\.\d+)?)\s+of\s+the\s+"
    r"(?:general\s+laws|G\.?\s*L\.?)",
    re.I,
)
_SECTION_MARK = re.compile(
    r"§+\s*(\d+[A-Za-z]?-\d+[A-Za-z]?-\d+[A-Za-z]?(?:\.\d+)?)",
    re.I,
)


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


def title_cite(number: str) -> str:
    return f"R.I. Gen. Laws tit. {number}"


def chapter_cite(title: str, chapter: str) -> str:
    return f"R.I. Gen. Laws tit. {title}, ch. {chapter}"


def section_cite(number: str) -> str:
    return f"R.I. Gen. Laws § {number}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(*parts: str) -> str:
    return ".".join(_pad(p) for p in parts)


def _title_number(path: str) -> str:
    return path[5:] if path[:5].upper() == "TITLE" else path


def _decode(payload: bytes) -> str:
    return payload.decode("utf-8", "replace")


class RhodeIslandCode:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:ri/government"
    abbr = "ri"
    name = "Rhode Island General Laws"
    short = "R.I. Gen. Laws"
    prefixes = ("R.I. Gen. Laws", "R.I.G.L.")
    time_zone = "America/New_York"
    home_url = LIST
    source = "ri-general-laws"
    hosts = ("webserver.rilegislature.gov",)

    def _get(self, client: object, url: str) -> str:
        raw = client.get(url)  # type: ignore[attr-defined]
        if raw is None:
            return ""
        payload = getattr(raw, "payload", raw)
        return payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)

    def plan(self, client: object) -> list[FetchUnit]:
        landing = self._get(client, LIST)
        titles = sorted(
            {_title_number(path) for path in _TITLE_LINK.findall(landing)},
            key=_sort_key,
        )
        if not titles:
            raise RuntimeError(f"no titles on {LIST}")

        units: list[FetchUnit] = []
        for title in titles:
            title_url = f"{ROOT}/Statutes/TITLE{title}/INDEX.HTM"
            title_text = self._get(client, title_url)
            for chapter in _CHAPTER_LINK.findall(title_text):
                chapter_url = urljoin(title_url, f"{chapter}/INDEX.htm")
                chapter_text = self._get(client, chapter_url)
                group = chapter_cite(title, _chapter_number(chapter, title))
                sort = int(re.match(r"\d+", title).group(0))  # type: ignore[union-attr]
                for href in _SECTION_LINK.findall(chapter_text):
                    name = href.rsplit(".", 1)[0]
                    if name.upper() == "INDEX" or not re.match(r"\d", name):
                        continue
                    units.append(
                        FetchUnit(
                            url=urljoin(chapter_url, href),
                            kind="section",
                            group=group,
                            sort=sort,
                        )
                    )
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind != "section":
            raise ValueError(f"{unit.kind}: unknown unit")
        page = _decode(payload)
        title_match = _H1.search(page)
        chapter_match = _H2.search(page)
        cite_match = _H3.search(page)
        if title_match is None or chapter_match is None or cite_match is None:
            return Parsed()

        title_heading = _clean(title_match.group(1))
        title_number, title_name = _heading_parts(title_heading, "Title")
        chapter_heading = _clean(chapter_match.group(1))
        chapter_number, chapter_name = _heading_parts(chapter_heading, "Chapter")
        if title_number is None or chapter_number is None:
            return Parsed()

        cite_text = _clean(cite_match.group(1))
        number_match = _SECTION_MARK.search(cite_text)
        section_number = number_match.group(1) if number_match else _number_from_url(unit.url)
        if section_number is None:
            return Parsed()

        heading_match = _SECTION_HEAD.search(page)
        heading = _clean(heading_match.group(2)).rstrip(". ") if heading_match else None

        # Everything after the bold section heading until "History of Section." is the law.
        body = ""
        history = None
        start = heading_match.end() if heading_match else 0
        tail = page[start:]
        history_at = re.search(r"History of Section\.", tail, re.I)
        if history_at:
            body = _paragraphs(tail[: history_at.start()])
            history = _clean(tail[history_at.end() :]) or None
        else:
            body = _paragraphs(tail)

        cite = section_cite(section_number)
        parent = chapter_cite(title_number, chapter_number)
        nodes = [
            StateNode(
                level="title",
                cite=title_cite(title_number),
                parent_cite=None,
                sort_key=_sort_key(title_number),
                heading=title_name or None,
                official_url=f"{ROOT}/Statutes/TITLE{title_number}/INDEX.HTM",
                depth=0,
            ),
            StateNode(
                level="chapter",
                cite=parent,
                parent_cite=title_cite(title_number),
                sort_key=_sort_key(title_number, chapter_number),
                heading=chapter_name or None,
                official_url=f"{ROOT}/Statutes/TITLE{title_number}/{title_number}-{chapter_number}/INDEX.htm",
                depth=1,
            ),
            StateNode(
                level="section",
                cite=cite,
                parent_cite=parent,
                sort_key=_sort_key(*section_number.split("-")),
                heading=heading,
                official_url=unit.url,
                depth=2,
            ),
        ]
        section = Section(
            cite=cite,
            title=heading or "",
            body=body,
            history=history,
            notes=None,
        )
        return Parsed(nodes=nodes, sections=[section])

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_CITE, _OF_GENERAL_LAWS):
            for match in pattern.finditer(text):
                found.add(section_cite(match.group(1)))
        for match in _SECTION_MARK.finditer(text):
            found.add(section_cite(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        suffix = cite.removeprefix("R.I. Gen. Laws ")
        if suffix.startswith("tit. "):
            rest = suffix.removeprefix("tit. ")
            if ", ch. " in rest:
                title, chapter = rest.split(", ch. ", 1)
                return f"{title}-ch{chapter}"
            return rest
        return suffix.removeprefix("§ ")


def _chapter_number(path: str, title: str) -> str:
    prefix = f"{title}-"
    return path[len(prefix) :] if path.startswith(prefix) else path


def _heading_parts(text: str, label: str) -> tuple[str | None, str]:
    match = re.match(rf"{label}\s+(\S+)\s*(.*)$", text, re.I)
    if match is None:
        return None, text
    return match.group(1), match.group(2).strip()


def _number_from_url(url: str) -> str | None:
    name = urlsplit(url).path.rsplit("/", 1)[-1]
    match = re.match(r"(\d+[A-Za-z]?-\d+[A-Za-z]?-\d+[A-Za-z]?(?:\.\d+)?)\.htm$", name, re.I)
    return match.group(1) if match else None


def _paragraphs(text: str) -> str:
    parts = [_clean(part) for part in _PARAGRAPH.findall(text)]
    return "\n".join(part for part in parts if part)


CODE = RhodeIslandCode()
