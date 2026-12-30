"""The Maine Revised Statutes from the Revisor of Statutes (K-655, decision 0665).

The Revisor publishes one PDF per title at
`legislature.maine.gov/statutes/<title>/title<title>.pdf`;
the title list page names every title and the date its data was extracted. One PDF carries the
whole title (title, chapters, and sections), so a full read is about 70 requests, not the 12,000
section pages the site also offers. robots.txt allows `/statutes/` (it disallows only LawMakerWeb
and two old search pages), and the text is public law with no key.

The cite is `Me. Rev. Stat. tit. 5, § 4572`; a chapter is `Me. Rev. Stat. tit. 5, ch. 1`. Maine
bill text writes `3 MRSA §994` and `Title 1, chapter 13`; both resolve to the canonical cite.
Only the statute text is kept (section history is stored apart from the body), never annotations.
"""

from __future__ import annotations

import html
import io
import re
from urllib.parse import urlsplit

from pypdf import PdfReader

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://legislature.maine.gov"
LIST = f"{ROOT}/statutes/"
OFFICIAL = ROOT

_TITLE_LINK = re.compile(r'href="([^"]*?/title[^"]*?ch0sec0\.html)"', re.I)
_EXTRACTED = re.compile(r"extracted on (\d{2}/\d{2}/\d{4})", re.I)

_TITLE_LINE = re.compile(r"^TITLE\s+(\S+)$")
_CHAPTER_LINE = re.compile(r"^CHAPTER\s+(\S+)$")
_SECTION_LINE = re.compile(r"^§\s*(\d+[A-Za-z]?(?:-[A-Za-z0-9]+)*)\.\s*(.*)$")
_HISTORY = "SECTION HISTORY"

_TAG = re.compile(r"<[^>]+>")

_CODE = r"(?:Me\.\s*Rev\.\s*Stat\.|Maine\s+Revised\s+Statutes)"
# Titles carry a letter suffix: "17-A MRSA §1805", "9-B MRSA §145", "20-A MRSA §4801".
_TITLE_NUM = r"\d+[A-Za-z]?(?:-[A-Za-z0-9]+)?"
_SECTION_NUM = r"\d+[A-Za-z]?(?:-[A-Za-z0-9]+)*"
_MRSA = re.compile(
    rf"\b({_TITLE_NUM})\s+M\.?\s*R\.?\s*S\.?\s*A?\.?\s*§+\s*({_SECTION_NUM})",
    re.I,
)
_TITLE_SECTION = re.compile(
    rf"\bTitle\s+({_TITLE_NUM})\s*,\s*(?:sections?|secs?\.?|§+)\s*({_SECTION_NUM})",
    re.I,
)
_TITLE_CHAPTER = re.compile(
    rf"\bTitle\s+({_TITLE_NUM})\s*,\s*chapters?\s+({_SECTION_NUM})",
    re.I,
)
_REV_STAT = re.compile(
    rf"\b{_CODE}\s*,?\s*(?:tit\.|title)\s*({_TITLE_NUM})\s*,?\s*§+\s*({_SECTION_NUM})",
    re.I,
)


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


def title_cite(number: str) -> str:
    return f"Me. Rev. Stat. tit. {number}"


def chapter_cite(title: str, chapter: str) -> str:
    return f"Me. Rev. Stat. tit. {title}, ch. {chapter}"


def section_cite(title: str, section: str) -> str:
    return f"Me. Rev. Stat. tit. {title}, § {section}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(*parts: str) -> str:
    return ".".join(_pad(p) for p in parts)


def _text(payload: bytes) -> str:
    reader = PdfReader(io.BytesIO(payload))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def _lines(payload: bytes) -> list[str]:
    """The PDF's lines without the running title, generation date, or page number."""
    out: list[str] = []
    for line in _text(payload).splitlines():
        value = line.strip()
        if not value:
            continue
        if value.startswith("MRS Title "):
            continue
        if "Generated" in value:
            continue
        if re.match(r"^\d{2}\.\d{2}\.\d{4}\b", value):
            continue
        if re.match(r"^\d+\s*\|", value) or re.search(r"\|\s*\d+$", value):
            continue
        out.append(value)
    return out


def _title_from_url(url: str) -> str | None:
    match = re.search(r"/statutes/([^/]+)/title[^/]+\.pdf$", urlsplit(url).path, re.I)
    return match.group(1) if match else None


class MaineCode:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:me/government"
    abbr = "me"
    name = "Maine Revised Statutes"
    short = "Me. Rev. Stat."
    prefixes = ("Me. Rev. Stat.", "MRSA", "M.R.S.A.")
    time_zone = "America/New_York"
    home_url = LIST
    source = "me-statutes"
    hosts = ("legislature.maine.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        raw = client.get(LIST)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no title list at {LIST}")
        payload = getattr(raw, "payload", raw)
        text = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)

        stamp = None
        if match := _EXTRACTED.search(text):
            stamp = f"{match.group(1)}"
        titles: dict[str, None] = {}
        for href in _TITLE_LINK.findall(text):
            match = re.search(r"(?:^|/)([^/]+)/title[^/]+ch0sec0\.html$", href, re.I)
            if match:
                titles.setdefault(match.group(1), None)
        if not titles:
            raise RuntimeError(f"no titles on {LIST}")

        units: list[FetchUnit] = []
        for number in sorted(titles, key=_sort_key):
            units.append(
                FetchUnit(
                    url=f"{ROOT}/statutes/{number}/title{number}.pdf",
                    kind="title",
                    stamp=stamp,
                    group=title_cite(number),
                    sort=int(re.match(r"\d+", number).group(0)),  # type: ignore[union-attr]
                )
            )
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind != "title":
            raise ValueError(f"{unit.kind}: unknown unit")
        title = _title_from_url(unit.url)
        if title is None:
            return Parsed()
        lines = _lines(payload)

        title_heading: str | None = None
        chapters: dict[str, str | None] = {}
        chunks: list[tuple[str, str, str, str, str]] = []
        chapter: str | None = None
        index = 0
        while index < len(lines):
            line = lines[index]
            if match := _TITLE_LINE.match(line):
                if title_heading is None and index + 1 < len(lines):
                    title_heading = lines[index + 1]
                index += 2
                continue
            if match := _CHAPTER_LINE.match(line):
                chapter = match.group(1)
                heading = None
                if index + 1 < len(lines) and not (
                    _SECTION_LINE.match(lines[index + 1])
                    or _TITLE_LINE.match(lines[index + 1])
                    or _CHAPTER_LINE.match(lines[index + 1])
                ):
                    heading = lines[index + 1]
                    index += 2
                else:
                    index += 1
                chapters.setdefault(chapter, heading)
                continue
            if match := _SECTION_LINE.match(line):
                number = match.group(1)
                heading = match.group(2).strip()
                body: list[str] = []
                history: list[str] = []
                cursor = index + 1
                while cursor < len(lines):
                    following = lines[cursor]
                    if (
                        _SECTION_LINE.match(following)
                        or _TITLE_LINE.match(following)
                        or _CHAPTER_LINE.match(following)
                    ):
                        break
                    if following.upper() == _HISTORY:
                        cursor += 1
                        while cursor < len(lines) and not (
                            _SECTION_LINE.match(lines[cursor])
                            or _TITLE_LINE.match(lines[cursor])
                            or _CHAPTER_LINE.match(lines[cursor])
                        ):
                            history.append(lines[cursor])
                            cursor += 1
                        break
                    body.append(following)
                    cursor += 1
                chunks.append((chapter or "", number, heading, " ".join(body), " ".join(history)))
                index = cursor
                continue
            index += 1

        nodes: list[StateNode] = [
            StateNode(
                level="title",
                cite=title_cite(title),
                parent_cite=None,
                sort_key=_sort_key(title),
                heading=title_heading,
                official_url=f"{ROOT}/statutes/{title}/title{title}ch0sec0.html",
                depth=0,
            )
        ]
        for number, heading in sorted(chapters.items(), key=lambda item: _sort_key(item[0])):
            nodes.append(
                StateNode(
                    level="chapter",
                    cite=chapter_cite(title, number),
                    parent_cite=title_cite(title),
                    sort_key=_sort_key(title, number),
                    heading=heading,
                    official_url=f"{ROOT}/statutes/{title}/title{title}ch{number}sec0.html",
                    depth=1,
                )
            )

        sections: list[Section] = []
        for chapter_number, number, heading, body_text, history_text in chunks:
            cite = section_cite(title, number)
            nodes.append(
                StateNode(
                    level="section",
                    cite=cite,
                    parent_cite=chapter_cite(title, chapter_number) if chapter_number else None,
                    sort_key=_sort_key(title, chapter_number or "0", number),
                    heading=heading,
                    official_url=f"{ROOT}/statutes/{title}/title{title}sec{number}.html",
                    depth=2,
                )
            )
            sections.append(
                Section(
                    cite=cite,
                    title=heading,
                    body=body_text,
                    history=history_text or None,
                    notes=None,
                )
            )
        return Parsed(nodes=nodes, sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for match in _MRSA.finditer(text):
            found.add(section_cite(match.group(1), match.group(2)))
        for match in _REV_STAT.finditer(text):
            found.add(section_cite(match.group(1), match.group(2)))
        for match in _TITLE_SECTION.finditer(text):
            found.add(section_cite(match.group(1), match.group(2)))
        for match in _TITLE_CHAPTER.finditer(text):
            found.add(chapter_cite(match.group(1), match.group(2)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        suffix = cite.removeprefix("Me. Rev. Stat. tit. ")
        if ", § " in suffix:
            title, section = suffix.split(", § ", 1)
            return f"{title}-{section}"
        if ", ch. " in suffix:
            title, chapter = suffix.split(", ch. ", 1)
            return f"{title}-ch{chapter}"
        return suffix


CODE = MaineCode()
