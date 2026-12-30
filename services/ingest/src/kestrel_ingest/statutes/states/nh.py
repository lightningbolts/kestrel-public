"""The New Hampshire Revised Statutes Annotated from the General Court (K-654, decision 0664).

`gc.nh.gov/rsa/html/NHTOC.htm` lists the titles; each title's table of contents lists its
chapters, and each chapter's table of contents lists its sections as one small page per section
under `/rsa/html/<title>/<chapter>/<chapter>-<section>.htm`. No free bulk file exists, so a full
read is one request per section. robots.txt asks for `Crawl-delay: 11`, which `PoliteClient`
obeys; there is no terms page, and the compiled text is public law.

The code's cite is `N.H. Rev. Stat. Ann. § 354-A:7`; a chapter is
`N.H. Rev. Stat. Ann. ch. 354-A` and a title is `N.H. Rev. Stat. Ann. tit. XXXI`. Only the
`<codesect>` text is kept; the source note is dropped.
"""

from __future__ import annotations

import html
import re
from urllib.parse import urljoin, urlsplit

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://gc.nh.gov"
TOP = f"{ROOT}/rsa/html/NHTOC.htm"
OFFICIAL = f"{ROOT}/rsa/html/NHTOC.htm"

_TITLE_LINK = re.compile(r'href="(NHTOC/[^"]+\.htm)"', re.I)
_CHAPTER_LINK = re.compile(r'href="(NHTOC-[^"]+\.htm)"', re.I)
_SECTION_LINK = re.compile(r'href="(\.\./[^"]+\.htm)"', re.I)
_TITLE_NAME = re.compile(
    r"<titlename>\s*TITLE\s+([IVXL]+(?:-[A-Z])?)\s+(.*?)</titlename>", re.I | re.S
)
_CHAPTER = re.compile(r"<chapter>\s*CHAPTER\s+([0-9A-Za-z-]+)\s+(.*?)</chapter>", re.I | re.S)
_SECTION_TITLE = re.compile(
    r"<sectiontitle>\s*Section\s+([0-9A-Za-z:-]+)\s*(.*?)</sectiontitle>", re.I | re.S
)
_CODESECT = re.compile(r"<codesect>(.*?)</codesect>", re.I | re.S)
_TAG = re.compile(r"<[^>]+>")
_BREAK = re.compile(r"</p\s*>|<br\s*/?>", re.I)

# The forms a New Hampshire cite takes in bill text and in the code itself.
_RSA = re.compile(r"\bRSA\s+(\d+-[A-Z0-9]+:\d+(?:-[a-z])?)\b", re.I)
_NAMED = re.compile(
    r"\bN\.\s*H\.\s*Rev\.\s*Stat\.\s*Ann\.\s*§{1,2}\s*(\d+-[A-Z0-9]+:\d+(?:-[a-z])?)\b", re.I
)
_SECTION = re.compile(r"\bsections?\s+(\d+-[A-Z0-9]+:\d+(?:-[a-z])?)\b", re.I)

_ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).replace("\xa0", " ").split())


def _lines(text: str) -> str:
    return "\n".join(
        part
        for part in (
            " ".join(html.unescape(_TAG.sub(" ", line)).replace("\xa0", " ").split())
            for line in _BREAK.split(text)
        )
        if part
    )


def title_cite(title: str) -> str:
    return f"N.H. Rev. Stat. Ann. tit. {title}"


def chapter_cite(chapter: str) -> str:
    return f"N.H. Rev. Stat. Ann. ch. {chapter}"


def cite_for(number: str) -> str:
    return f"N.H. Rev. Stat. Ann. § {number}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _roman_number(value: str) -> int:
    total = 0
    previous = 0
    for letter in reversed(value.upper()):
        current = _ROMAN.get(letter, 0)
        total += -current if current < previous else current
        previous = max(previous, current)
    return total


def _sort_key(title: str, chapter: str, section: str) -> str:
    return ".".join(
        (
            f"{_roman_number(title):04d}",
            _pad(chapter),
            _pad(section),
        )
    )


class NewHampshireStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:nh/government"
    abbr = "nh"
    name = "New Hampshire Revised Statutes Annotated"
    short = "N.H. Rev. Stat. Ann."
    prefixes = ("N.H. Rev. Stat. Ann.", "RSA")
    time_zone = "America/New_York"
    home_url = OFFICIAL
    source = "nh-rsa"
    hosts = ("gc.nh.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        """Every section the title and chapter tables of contents list."""
        raw = client.get(TOP)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no table of contents at {TOP}")
        titles = sorted(set(_TITLE_LINK.findall(self._text(raw))))
        if not titles:
            raise RuntimeError(f"no titles on {TOP}")
        found: dict[str, FetchUnit] = {}
        for title_link in titles:
            title_url = urljoin(TOP, title_link)
            title_raw = client.get(title_url)  # type: ignore[attr-defined]
            if title_raw is None:
                continue
            for chapter_link in sorted(set(_CHAPTER_LINK.findall(self._text(title_raw)))):
                chapter_url = urljoin(title_url, chapter_link)
                chapter = self._chapter_number(chapter_url)
                if chapter is None:
                    continue
                chapter_raw = client.get(chapter_url)  # type: ignore[attr-defined]
                if chapter_raw is None:
                    continue
                group = chapter_cite(chapter)
                for section_link in sorted(set(_SECTION_LINK.findall(self._text(chapter_raw)))):
                    section_url = urljoin(chapter_url, section_link)
                    found[section_url] = FetchUnit(
                        url=section_url,
                        kind="section",
                        group=group,
                        sort=_roman_number(self._title_of(chapter_url) or "I"),
                    )
        if not found:
            raise RuntimeError(f"no sections under {TOP}")
        return sorted(found.values(), key=lambda unit: unit.url)

    @staticmethod
    def _text(raw: object) -> str:
        payload = getattr(raw, "payload", raw)
        return payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)

    @staticmethod
    def _chapter_number(url: str) -> str | None:
        match = re.search(
            r"NHTOC-([IVXL]+(?:-[A-Z])?)-([0-9A-Za-z-]+)\.htm$", urlsplit(url).path, re.I
        )
        return match.group(2) if match else None

    @staticmethod
    def _title_of(url: str) -> str | None:
        match = re.search(
            r"NHTOC-([IVXL]+(?:-[A-Z])?)-[0-9A-Za-z-]+\.htm$", urlsplit(url).path, re.I
        )
        return match.group(1) if match else None

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind != "section":
            raise ValueError(f"{unit.kind}: unknown unit")
        page = payload.decode("utf-8", "replace")
        path = urlsplit(unit.url).path
        found = re.search(
            r"/([IVXL]+(?:-[A-Z])?)/([0-9A-Za-z-]+)/([0-9A-Za-z:-]+)\.htm$", path, re.I
        )
        if found is None:
            return Parsed()
        title, chapter, section = found.group(1), found.group(2), found.group(3)
        title_name = _TITLE_NAME.search(page)
        chapter_name = _CHAPTER.search(page)
        section_title = _SECTION_TITLE.search(page)
        title_heading = _clean(title_name.group(2)) if title_name else None
        chapter_heading = _clean(chapter_name.group(2)) if chapter_name else None
        if section_title is not None:
            number = section_title.group(1)
            heading = _clean(section_title.group(2)) or None
        else:
            number, heading = section, None
        codesect = _CODESECT.search(page)
        body = _lines(codesect.group(1)).strip() if codesect else ""
        if not body:
            return Parsed(
                nodes=[
                    StateNode(
                        level="title",
                        cite=title_cite(title),
                        parent_cite=None,
                        sort_key=_sort_key(title, "0", "0"),
                        heading=title_heading,
                        official_url=f"{ROOT}/rsa/html/NHTOC/NHTOC-{title}.htm",
                        depth=0,
                    ),
                    StateNode(
                        level="chapter",
                        cite=chapter_cite(chapter),
                        parent_cite=title_cite(title),
                        sort_key=_sort_key(title, chapter, "0"),
                        heading=chapter_heading,
                        official_url=f"{ROOT}/rsa/html/NHTOC/NHTOC-{title}-{chapter}.htm",
                        depth=1,
                    ),
                ]
            )
        cite = cite_for(number)
        nodes = [
            StateNode(
                level="title",
                cite=title_cite(title),
                parent_cite=None,
                sort_key=_sort_key(title, "0", "0"),
                heading=title_heading,
                official_url=f"{ROOT}/rsa/html/NHTOC/NHTOC-{title}.htm",
                depth=0,
            ),
            StateNode(
                level="chapter",
                cite=chapter_cite(chapter),
                parent_cite=title_cite(title),
                sort_key=_sort_key(title, chapter, "0"),
                heading=chapter_heading,
                official_url=f"{ROOT}/rsa/html/NHTOC/NHTOC-{title}-{chapter}.htm",
                depth=1,
            ),
            StateNode(
                level="section",
                cite=cite,
                parent_cite=chapter_cite(chapter),
                sort_key=_sort_key(title, chapter, number),
                heading=heading,
                official_url=unit.url,
                depth=2,
            ),
        ]
        return Parsed(
            nodes=nodes,
            sections=[Section(cite=cite, title=heading or "", body=body, history=None, notes=None)],
        )

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_RSA, _NAMED, _SECTION):
            for match in pattern.finditer(text):
                found.add(cite_for(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        for prefix in (
            "N.H. Rev. Stat. Ann. § ",
            "N.H. Rev. Stat. Ann. ch. ",
            "N.H. Rev. Stat. Ann. tit. ",
        ):
            if cite.startswith(prefix):
                return cite.removeprefix(prefix)
        return cite


CODE = NewHampshireStatutes()
