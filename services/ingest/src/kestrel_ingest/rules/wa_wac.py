"""The Washington Administrative Code from the Code Reviser's file server (K-938, decision 0839).

`lawfilesext.leg.wa.gov/law/WAC/` is a plain IIS directory tree laid out like the RCW's:

    WAC/WAC  16  TITLE/                                   a title
    WAC/WAC  16  TITLE/WAC  16   TITLE/WAC  16   TITLE.htm   the whole title (over 1 MB): its
                                                          heading is in the first few KB
    WAC/WAC  16  TITLE/WAC  16 -104  CHAPTER/             a chapter
        WAC  16 -104  CHAPTER.htm                         its heading, its sections, and the
                                                          sections it no longer has (repealed,
                                                          decodified), each with the source's words
        WAC  16 -104 -150.htm                             one section

Every listing line prints the file's date and size (the `stamp`); a weekly read fetches a file
only when its stamp changed. The title heading is read with a ranged request for the first
`TITLE_HEAD_BYTES` of the title file. A section file marks its parts with the same `<!-- field: -->`
comments as the RCW. A table in a section is kept, one row per line, cells apart by " | ".

app.leg.wa.gov, the official reading site, disallows every robot, so Kestrel never reads it; it
is only the official copy a page links to.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from kestrel_ingest.rules.text import FIELD, lines, rcw_cites
from kestrel_ingest.statutes.wa_rcw import Entry, parse_listing

ADAPTER = "wa-wac"
CODE = "wac"
ROOT = "https://lawfilesext.leg.wa.gov/law/WAC/"
# The Code Reviser's currency date for the online WAC: an unchanged date lets the weekly walk
# stop after one request, as the RCW's does (decision 0613).
PUBLISH_INFO = "https://lawfilesext.leg.wa.gov/law/LawPublishInfo/WacPublishInfo.xml"
OFFICIAL = "https://app.leg.wa.gov/WAC/default.aspx?cite="
HOME = "https://app.leg.wa.gov/wac/"
NAME = "Washington Administrative Code"
TITLE_HEAD_BYTES = 8192

Level = Literal["title", "chapter", "section"]

__all__ = ["Entry", "parse_listing"]

_PART = r"\d+[A-Z]?"
_TITLE_NAME = re.compile(rf"^WAC ({_PART}) TITLE$")
# Fixed-width names: "WAC 16 - 104 CHAPTER" and "WAC 173 -219 CHAPTER" (a three-digit title
# fills the space before the dash).
_CHAPTER_NAME = re.compile(rf"^WAC ({_PART}) ?- ?({_PART}) CHAPTER$")
_SECTION_NAME = re.compile(rf"^WAC ({_PART}) ?- ?({_PART}) ?-(\d+[0-9A-Za-z]*)$")
# "WAC 4 - 30 -009999" and its SUBCAPTION twin are a subchapter heading ("DEFINITIONS") the
# Reviser files among the sections, as in the RCW. It has no section text, so it is not a node.
_HEADING_FILE = re.compile(r"^\d{3}999$")
_DISPOSITION = re.compile(rf"^({_PART}-{_PART}-\d+[0-9A-Za-z]*)$")
_EFFECTIVE = re.compile(r"\s*\((?:Effective|Expires)\b[^)]*\)\.?\s*$")


class WacParseError(ValueError):
    """A file that does not read as the Code Reviser's layout."""


@dataclass(frozen=True)
class Node:
    level: Level
    cite: str  # 'WAC 16', 'WAC 16-104', 'WAC 16-104-150'
    parent_cite: str | None
    sort_key: str

    @property
    def number(self) -> str:
        return self.cite.removeprefix("WAC ")

    @property
    def depth(self) -> int:
        return {"title": 0, "chapter": 1, "section": 2}[self.level]

    @property
    def official_url(self) -> str:
        return OFFICIAL + self.number


@dataclass(frozen=True)
class Section:
    cite: str
    title: str
    body: str
    history: str | None


@dataclass(frozen=True)
class Disposition:
    """A section the chapter no longer has, with the source's words: 'Terms descriptive of the
    shell. [...] Repealed by WSR 26-24-033, filed 11/23/26, effective 12/24/26. ...'"""

    cite: str
    caption: str
    words: str


@dataclass(frozen=True)
class Chapter:
    cite: str
    heading: str | None
    sections: list[str]  # the cites its table of sections lists
    dispositions: list[Disposition]


def _pad(part: str) -> str:
    m = re.match(r"(\d+)(.*)", part)
    return f"{int(m.group(1)):04d}{m.group(2)}" if m else part


def node_for(name: str) -> Node | None:
    """The node a folder or file name stands for, or None ('Images', the title's heading folder
    is the title itself and is told apart by the caller)."""
    if m := _TITLE_NAME.match(name):
        t = m.group(1)
        return Node("title", f"WAC {t}", None, _pad(t))
    if m := _CHAPTER_NAME.match(name):
        t, c = m.groups()
        return Node("chapter", f"WAC {t}-{c}", f"WAC {t}", f"{_pad(t)}-{_pad(c)}")
    if m := _SECTION_NAME.match(name):
        t, c, s = m.groups()
        if _HEADING_FILE.match(s):
            return None
        return section_node(f"{t}-{c}-{s}")
    return None


def is_heading_name(name: str) -> bool:
    """Whether a file's name alone says it is a subchapter heading or its SUBCAPTION twin."""
    m = _SECTION_NAME.match(name.removesuffix(" SUBCAPTION"))
    return bool(m and (_HEADING_FILE.match(m.group(3)) or name.endswith(" SUBCAPTION")))


def section_node(number: str) -> Node:
    """'16-104-150' as a section node. Section numbers sort as text within a chapter
    (16-750-011, 16-750-0111, 16-750-015)."""
    t, c, s = number.split("-", 2)
    return Node("section", f"WAC {number}", f"WAC {t}-{c}", f"{_pad(t)}-{_pad(c)}-{s}")


def _fields(payload: bytes) -> list[tuple[str, str]]:
    """(field, text) parts; text keeps one paragraph per line."""
    parts: list[tuple[str, list[str]]] = []
    current: str | None = None
    for line in lines(payload):
        if line.startswith(FIELD):
            current = line[1:] or None
            if current:
                parts.append((current, []))
            continue
        if current and parts:
            parts[-1][1].append(line)
    return [(f, "\n".join(t)) for f, t in parts]


def _cite_matches(text: str, cite: str) -> bool:
    expected = cite.removeprefix("WAC ").strip()
    return bool(expected and re.search(rf"(?<![\w-]){re.escape(expected)}(?![\w-])", text))


def parse_title_heading(payload: bytes, cite: str | None = None) -> str | None:
    """The heading in the first bytes of a title file: 'AGRICULTURE, DEPARTMENT OF'."""
    heading: str | None = None
    citations: list[str] = []
    for field, text in _fields(payload):
        if field == "Citations":
            citations.append(" ".join(text.split()))
        elif field == "CaptionsTitles" and heading is None and text.strip():
            heading = " ".join(text.split())
    if heading is None:
        if cite is not None:
            raise WacParseError(f"{cite}: no title heading")
        return None
    if cite is not None and not _cite_matches(" ".join(citations), cite):
        raise WacParseError(f"{cite}: title file names {citations!r}")
    return heading


def parse_chapter(payload: bytes, cite: str) -> Chapter:
    """A chapter file: its heading, its section list, and its dispositions."""
    heading = None
    citations: list[str] = []
    sections: list[str] = []
    dispositions: list[Disposition] = []
    field: str | None = None
    dis: list[str] = []
    for line in lines(payload):
        if line.startswith(FIELD):
            field = line[1:] or (field if field == "DisSection" else None)
            continue
        if field == "Citations":
            citations.append(line)
        elif field == "CaptionsTitles" and heading is None:
            heading = line
        elif field == "DisSection":
            dis.append(line)
        elif m := _TOC_ROW.search(line):
            sections.append(f"WAC {m.group(1)}")
    dispositions = _dispositions("\n".join(dis))
    if not _cite_matches(" ".join(citations), cite):
        raise WacParseError(f"{cite}: chapter file names {citations!r}")
    if heading is None:
        raise WacParseError(f"{cite}: no chapter heading")
    if not sections and not dispositions:
        raise WacParseError(f"{cite}: no sections or dispositions")
    return Chapter(cite, heading, sections, dispositions)


_TOC_ROW = re.compile(rf"(?:^|\| )({_PART}-{_PART}-\d+[0-9A-Za-z]*) \|")


def _dispositions(text: str) -> list[Disposition]:
    """Rows of 'number | caption [history] Repealed by ...' (a table) or, in older files, the
    number on one line and its words on the next."""
    out: list[Disposition] = []
    rows = [r for r in text.split("\n") if r and not r.startswith("DISPOSITION OF SECTIONS")]
    i = 0
    while i < len(rows):
        row = rows[i]
        if " | " in row:
            number, _, words = row.partition(" | ")
        else:
            number, words = row, ""
            # The words run on over the following lines until the next number.
            while i + 1 < len(rows) and not _DISPOSITION.match(rows[i + 1]):
                i += 1
                words = f"{words} {rows[i]}".strip()
        i += 1
        if not _DISPOSITION.match(number.strip()):
            continue
        words = " ".join(words.split())
        caption = re.split(r"\s*\[", words, maxsplit=1)[0].strip()
        out.append(Disposition(f"WAC {number.strip()}", caption, words))
    return out


_GROUP_HEADING = re.compile(
    rb"\s*<!DOCTYPE html ><html><body><div style=\"text-align:center;.*</div></body></html>\s*",
    re.S,
)


def is_group_heading(payload: bytes) -> bool:
    """Whether a file listed like a section only prints a centered heading between sections
    ('WAC 110-145-183499', 'MEDICAL SAFETY'), with none of a section's `<!-- field: -->` marks. The
    caller also checks that the chapter's own table does not name it (K-985)."""
    page = payload.removeprefix(b"\xef\xbb\xbf")
    return bool(_GROUP_HEADING.fullmatch(page)) and not _fields(payload) and bool(lines(payload))


def parse_section(payload: bytes, cite: str) -> Section:
    """One section file: every version's caption and text, and its history. A file that prints
    another section's number, or is cut off, is refused (K-985)."""
    if not payload.rstrip().lower().endswith(b"</html>"):
        raise WacParseError(f"{cite}: section file cut off")
    versions: list[dict[str, str]] = []
    for field, text in _fields(payload):
        if field == "Citations":
            if " ".join(text.split()) != cite:
                raise WacParseError(f"{cite}: section file names {text!r}")
            versions.append({})
        elif versions and field in ("CaptionsTitles", "Text", "History"):
            add = versions[-1].get(field)
            versions[-1][field] = text if add is None else f"{add}\n{text}"
    versions = [v for v in versions if v.get("Text") or v.get("CaptionsTitles")]
    if not versions:
        raise WacParseError(f"{cite}: no section text")
    captions = [" ".join(v.get("CaptionsTitles", "").split()) for v in versions]
    several = len(versions) > 1
    bodies = []
    for caption, v in zip(captions, versions, strict=True):
        text = v.get("Text", "")
        bodies.append(f"{caption}\n{text}" if several else text)
    history = [
        " ".join(v["History"].split()).strip("[]. ").strip() for v in versions if v.get("History")
    ]
    return Section(
        cite=cite,
        title=_EFFECTIVE.sub("", captions[0]).strip(),
        body="\n\n".join(bodies).strip(),
        history="\n".join(h for h in history if h) or None,
    )


_AUTHORITY = re.compile(r"Statutory Authority:\s*(.*?)(?=\bWSR\b|\[|$)", re.S)


def statute_refs(section: Section) -> set[tuple[str, str]]:
    """(statute cite, kind): 'authority' from the history's 'Statutory Authority:' parts, and
    'cites' for every RCW the text names."""
    found: set[tuple[str, str]] = set()
    for m in _AUTHORITY.finditer(section.history or ""):
        for cite in rcw_cites(m.group(1)):
            found.add((cite, "authority"))
    for cite in rcw_cites(section.body):
        found.add((cite, "cites"))
    return found
