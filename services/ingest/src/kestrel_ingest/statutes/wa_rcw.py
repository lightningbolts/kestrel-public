"""The Revised Code of Washington from the Code Reviser's file server (K-168, decision 0599).

`lawfilesext.leg.wa.gov/law/RCW/` is a plain IIS directory tree, one folder per title and one per
chapter, with one HTML file per title, chapter, and section:

    RCW/RCW  49  TITLE/RCW  49   TITLE/RCW  49   TITLE.htm      the title: its heading
    RCW/RCW  49  TITLE/RCW  49 . 46  CHAPTER/RCW  49 . 46  CHAPTER.htm   the chapter: its heading
    RCW/RCW  49  TITLE/RCW  49 . 46  CHAPTER/RCW  49 . 46 .020.htm  one section

Every listing line prints the file's date and size, which is the `stamp`: a weekly read fetches a
file only when its stamp changed. A section file marks its parts with comments (`<!-- field:
Citations -->`, `CaptionsTitles`, `Text`, `History`, `Notes`). A section that the legislature
changed with a later effective date holds one set of those parts per version, each caption ending
"(Effective until January 1, 2027.)" or "(Effective January 1, 2027.)"; Kestrel keeps every
version, in the file's order.

app.leg.wa.gov, the official reading site, disallows every robot in its robots.txt, so Kestrel
never reads it; it is only the official copy a page links to.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser
from typing import Literal
from urllib.parse import unquote, urljoin

ADAPTER = "wa-rcw"
ROOT = "https://lawfilesext.leg.wa.gov/law/RCW/"
# The Code Reviser's currency date for the online RCW, which changes only when a new edition is
# published (about twice a year): an unchanged date lets the weekly walk stop after one request.
PUBLISH_INFO = "https://lawfilesext.leg.wa.gov/law/LawPublishInfo/RcwPublishInfo.xml"
OFFICIAL = "https://app.leg.wa.gov/RCW/default.aspx?cite="

Level = Literal["title", "chapter", "section"]

# One listing line: '10/22/2026  6:29 AM        28996 <A HREF="...">name</A>' or '<dir>'.
_LINE = re.compile(
    r"(?P<date>\d{1,2}/\d{1,2}/\d{4})\s+(?P<time>\d{1,2}:\d{2}\s*[AP]M)\s+"
    r"(?P<size>\d+|&lt;dir&gt;|<dir>)\s+<A HREF=\"(?P<href>[^\"]+)\">",
    re.I,
)
_PART = r"\d+[A-Z]?"
# Names, with the source's runs of spaces collapsed: 'RCW 49 TITLE', 'RCW 49 . 46 CHAPTER',
# 'RCW 49 . 46 .020'.
_TITLE_NAME = re.compile(rf"^RCW ({_PART}) TITLE$")
# The Code Reviser names folders and files in fixed-width columns, so the spaces around the dots
# come and go: "RCW 49 . 46 CHAPTER", but "RCW 9A. 04 CHAPTER" (a title letter fills the space
# before the dot) and "RCW 10 .101 CHAPTER" (a three-digit chapter fills the space after it).
# Requiring both spaces skipped every lettered title and every three-digit chapter (K-593).
_CHAPTER_NAME = re.compile(rf"^RCW ({_PART}) ?\. ?({_PART}) CHAPTER$")
_SECTION_NAME = re.compile(rf"^RCW ({_PART}) ?\. ?({_PART}) ?\.(\d+[0-9A-Za-z]*)$")
# "RCW 7 . 16 .029999": a subchapter heading ("CERTIORARI") the Reviser files among the sections.
# It has no section text, so it is not a node.
_HEADING_FILE = re.compile(r"^\d{3}999$")
_EFFECTIVE = re.compile(r"\s*\((?:Effective|Expires)\b[^)]*\)\.?\s*$")


class RcwParseError(ValueError):
    """A file that does not read as the Code Reviser's layout."""


@dataclass(frozen=True)
class Entry:
    """One line of a directory listing."""

    url: str
    name: str  # the last path part, '%20' decoded, spaces collapsed, '.htm' dropped
    is_dir: bool
    stamp: str  # '10/22/2026 6:29 AM 28996': changes when the file is replaced


@dataclass(frozen=True)
class Node:
    level: Level
    cite: str  # 'RCW 49', 'RCW 49.46', 'RCW 49.46.020'
    parent_cite: str | None
    sort_key: str

    @property
    def number(self) -> str:
        return self.cite.removeprefix("RCW ")

    @property
    def depth(self) -> int:
        """0 for a title, then one per level; WA uses only title > chapter > section."""
        return {"title": 0, "chapter": 1, "section": 2}[self.level]

    @property
    def official_url(self) -> str:
        return OFFICIAL + self.number


@dataclass(frozen=True)
class Section:
    cite: str
    title: str  # the caption of the first version, without its "(Effective ...)" note
    body: str  # paragraphs, one per line; versions apart by a blank line, each led by its caption
    history: str | None
    notes: str | None


def parse_listing(payload: bytes, url: str) -> list[Entry]:
    """Every file and folder an IIS listing names, skipping the parent link."""
    text = payload.decode("utf-8", "replace")
    out: list[Entry] = []
    for m in _LINE.finditer(text):
        href = html.unescape(m.group("href"))
        full = urljoin(url, href)
        size = m.group("size")
        is_dir = not size.isdigit()
        raw = unquote(full.rstrip("/").rsplit("/", 1)[-1])
        name = " ".join(raw.split())
        if not is_dir and name.lower().endswith(".htm"):
            name = name[:-4].rstrip()
        kind = size if size.isdigit() else "dir"
        stamp = " ".join(f"{m.group('date')} {m.group('time')} {kind}".split())
        out.append(Entry(url=full, name=name, is_dir=is_dir, stamp=stamp))
    if not out and "<pre>" not in text.lower():
        raise RcwParseError(f"not a directory listing: {url}")
    return out


def _pad(part: str) -> str:
    """'9A' -> '0009A': titles sort by number, then letter."""
    m = re.match(r"(\d+)(.*)", part)
    return f"{int(m.group(1)):04d}{m.group(2)}" if m else part


def node_for(name: str) -> Node | None:
    """The node a folder or file name stands for, or None for anything else ('Images')."""
    if m := _TITLE_NAME.match(name):
        t = m.group(1)
        return Node("title", f"RCW {t}", None, _pad(t))
    if m := _CHAPTER_NAME.match(name):
        t, c = m.groups()
        return Node("chapter", f"RCW {t}.{c}", f"RCW {t}", f"{_pad(t)}.{c}")
    if m := _SECTION_NAME.match(name):
        t, c, s = m.groups()
        if _HEADING_FILE.match(s):
            return None
        # Section numbers are decimal places (82.04.260, 82.04.2602, 82.04.261), so they sort
        # as text.
        return Node("section", f"RCW {t}.{c}.{s}", f"RCW {t}.{c}", f"{_pad(t)}.{c}.{s}")
    return None


class _Fields(HTMLParser):
    """Splits a file into (field, text) parts by its `<!-- field: X -->` comments. Block tags
    end a paragraph; the text of each part keeps one paragraph per line."""

    BLOCK = {"div", "p", "br", "tr", "h3", "table", "li"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[tuple[str, str]] = []
        self._field: str | None = None
        self._buf: list[str] = []

    def _close(self) -> None:
        if self._field:
            lines = [" ".join(line.split()) for line in "".join(self._buf).split("\n")]
            self.parts.append((self._field, "\n".join(x for x in lines if x)))
        self._buf = []

    def handle_comment(self, data: str) -> None:
        m = re.match(r"\s*field:\s*(\w*)\s*$", data)
        if not m:
            return
        self._close()
        self._field = m.group(1) or None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.BLOCK:
            self._buf.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.BLOCK:
            self._buf.append("\n")

    def handle_data(self, data: str) -> None:
        if self._field:
            self._buf.append(data)

    def close(self) -> None:
        super().close()
        self._close()


def _fields(payload: bytes) -> list[tuple[str, str]]:
    p = _Fields()
    p.feed(payload.decode("utf-8-sig", "replace"))
    p.close()
    return p.parts


_CENTERED = re.compile(r'<div style="text-align:center;[^"]*">([^<]*)</div>', re.I)


def is_heading_file(payload: bytes) -> bool:
    """An article or part heading the Reviser files among the sections (K-674): only centered
    heading lines, none of the section fields. Their numbers follow no rule (26.26A.00099,
    11.104B.5499999), so they are known by their content. A file in any other layout is not a
    heading, and parse_section still rejects it."""
    text = payload.decode("utf-8-sig", "replace")
    if "<!-- field:" in text:
        return False
    body = re.search(r"<body>(.*)</body>", text, re.S | re.I)
    if body is None:
        return False
    lines = _CENTERED.findall(body.group(1))
    return bool(lines) and _CENTERED.sub("", body.group(1)).strip() == ""


def parse_heading(payload: bytes) -> str | None:
    """A title or chapter file's heading: 'LABOR REGULATIONS'."""
    for field, text in _fields(payload):
        if field == "CaptionsTitles" and text:
            return " ".join(text.split())
    return None


def parse_section(payload: bytes, cite: str) -> Section:
    """One section file: every version's caption, text, history, and notes."""
    versions: list[dict[str, str]] = []
    for field, text in _fields(payload):
        if field == "Citations":
            versions.append({})
        elif versions and field in ("CaptionsTitles", "Text", "History", "Notes"):
            versions[-1][field] = text
    versions = [v for v in versions if v.get("Text") or v.get("CaptionsTitles")]
    if not versions:
        raise RcwParseError(f"{cite}: no section text")
    captions = [" ".join(v.get("CaptionsTitles", "").split()) for v in versions]
    title = _EFFECTIVE.sub("", captions[0]).strip()
    several = len(versions) > 1
    bodies = []
    for caption, v in zip(captions, versions, strict=True):
        text = v.get("Text", "")
        bodies.append(f"{caption}\n{text}" if several else text)
    history = [_history(v["History"]) for v in versions if v.get("History")]
    notes = [_notes(v["Notes"]) for v in versions if v.get("Notes")]
    return Section(
        cite=cite,
        title=title,
        body="\n\n".join(bodies).strip(),
        history="\n".join(h for h in history if h) or None,
        notes="\n".join(dict.fromkeys(n for n in notes if n)) or None,
    )


def _history(text: str) -> str:
    """'[2019 c 236 s 2; 2017 c 2 s 3 ...]' printed as one line, without the brackets."""
    one = " ".join(text.split())
    return one.strip("[]. ").strip()


def _notes(text: str) -> str:
    """The notes without the source's 'NOTES:' label line."""
    return re.sub(r"^NOTES:\s*", "", text.strip()).strip()


_CURRENCY = re.compile(rb"<CurrencyDate>\s*([A-Za-z]+ \d{1,2}, \d{4})\s*</CurrencyDate>")


def parse_publish_date(payload: bytes) -> int | None:
    """RcwPublishInfo.xml's CurrencyDate as yyyymmdd ('December 4, 2026' is 20261204), or None
    when the file has no date it can read."""
    m = _CURRENCY.search(payload)
    if m is None:
        return None
    try:
        day = datetime.strptime(m.group(1).decode(), "%B %d, %Y")
    except ValueError:
        return None
    return day.year * 10000 + day.month * 100 + day.day
