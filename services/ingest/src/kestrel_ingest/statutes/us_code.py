"""The United States Code from the Office of the Law Revision Counsel (K-561, decision 0602).

`download.html` lists the current release point and, per title, the release point that title is
current through, with one USLM XML zip per title. A title is read only when its own release point
changed; the release point is the title node's source_stamp. Every zip goes to R2 and
`ingest.raw_objects` before it is read (rule 3).

USLM nests the code as title > subtitle > part > subpart > chapter > subchapter > section, with
division and article where a title uses them. Every structural element becomes a node; every
`section` element with a `/us/usc/t<N>/s<number>` identifier becomes a section whose cite is
`<N> U.S.C. <number>`, the form the web pages and cross-references use. The site's robots.txt
disallows only the Slurp crawler; the Kestrel User-Agent is allowed (decision 0602).
"""

from __future__ import annotations

import html
import io
import re
import zipfile
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urljoin
from xml.etree import ElementTree

from kestrel_ingest.statutes.wa_rcw import Section

ADAPTER = "us-code"
JURISDICTION = "ocd-jurisdiction/country:us/government"
ROOT = "https://uscode.house.gov/download.html"
OFFICIAL = "https://uscode.house.gov"

Level = Literal[
    "title",
    "subtitle",
    "division",
    "part",
    "subpart",
    "chapter",
    "subchapter",
    "article",
    "subdivision",
    "section",
]

STRUCTURAL: frozenset[str] = frozenset(
    {
        "title",
        "subtitle",
        "division",
        "part",
        "subpart",
        "chapter",
        "subchapter",
        "article",
        "subdivision",
        "section",
    }
)
# The prefix a cite uses for each level above a section.
PREFIX = {
    "subtitle": "subtitle",
    "division": "div.",
    "part": "pt.",
    "subpart": "subpt.",
    "chapter": "ch.",
    "subchapter": "subch.",
    "article": "art.",
    "subdivision": "subdiv.",
}
NS = "{http://xml.house.gov/schemas/uslm/1.0}"

_XML_LINK = re.compile(r'href="([^"]*xml_usc([0-9]+[A-Za-z]?)@[^"]*\.zip)"', re.I)
_ITEM_TITLE = re.compile(r'<div class="usctitle(?:changed)?">(.*?)</div>', re.S)
_ITEM_CURRENCY = re.compile(r'<div class="itemcurrency">(.*?)</div>', re.S)
_RELEASE = re.compile(r'<h3 class="releasepointinformation">\s*(.*?)\s*</h3>', re.S)
_TAG = re.compile(r"<[^>]+>")


class UsCodeParseError(ValueError):
    """A page or zip that does not read as the Office of the Law Revision Counsel publishes it."""


@dataclass(frozen=True)
class Title:
    """One title on the download page."""

    number: str  # '1', '42', '5A'
    name: str
    currency: str  # the release point this title is current through, '119-149'
    url: str

    @property
    def cite(self) -> str:
        return f"{self.number} U.S.C."


@dataclass(frozen=True)
class Node:
    level: Level
    cite: str
    parent_cite: str | None
    sort_key: str
    depth: int
    heading: str | None
    official_url: str


def _clean(fragment: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", fragment)).split())


def parse_index(payload: bytes, url: str = ROOT) -> tuple[str, list[Title]]:
    """The current release point, and every title with its own release point and XML zip."""
    text = payload.decode("utf-8", "replace")
    release = _RELEASE.search(text)
    release_point = _clean(release.group(1)).removeprefix("Public Law ").strip() if release else ""
    titles: list[Title] = []
    for segment in text.split('<div class="uscitem">')[1:]:
        link = _XML_LINK.search(segment)
        heading = _ITEM_TITLE.search(segment)
        currency = _ITEM_CURRENCY.search(segment)
        if link is None or heading is None:
            continue
        name = _clean(heading.group(1))
        number = re.match(r"^(\d+[A-Za-z]?)\s*-\s*", name)
        if number is None:
            continue
        token = re.sub(r"^0+(?=\d)", "", link.group(2)) or "0"
        title_number = token[:-1] + token[-1].upper() if token[-1].isalpha() else token
        stamp = _clean(currency.group(1)) if currency else release_point
        titles.append(
            Title(
                number=title_number,
                name=re.sub(r"^\d+[A-Za-z]?\s*-\s*", "", name),
                currency=stamp or release_point,
                url=urljoin(url, html.unescape(link.group(1))),
            )
        )
    if not titles:
        raise UsCodeParseError(f"no titles on {url}")
    return release_point, titles


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _text(element: ElementTree.Element | None) -> str:
    if element is None:
        return ""
    parts: list[str] = []
    for part in element.itertext():
        if not part:
            continue
        # Adjacent elements ("Amendments" then "2012—...") need a space; text nodes already
        # carry theirs, so do not add one beside punctuation.
        if parts and parts[-1][-1].isalnum() and part[0].isalnum():
            parts.append(" ")
        parts.append(part)
    return " ".join("".join(parts).split())


def _label(level: str, element: ElementTree.Element, identifier: str) -> str:
    num = element.find(f"{NS}num")
    value = (num.get("value") if num is not None else "") or (_text(num) if num is not None else "")
    value = re.sub(r"^[^0-9A-Za-z]*", "", value).strip()
    if value:
        return value
    segment = identifier.rstrip("/").rsplit("/", 1)[-1]
    return re.sub(r"^(subdiv|subch|subpt|ch|pt|st|art|d|s)", "", segment)


def _pad(label: str) -> str:
    """'106a' -> '0000000106a', so sections sort by number, then letter."""
    match = re.match(r"(\d+)(.*)", label)
    return f"{int(match.group(1)):010d}{match.group(2)}" if match else label


def _cite(title: Title, level: str, label: str) -> str:
    if level == "title":
        return title.cite
    if level == "section":
        return f"{title.cite} {label}"
    return f"{title.cite} {PREFIX.get(level, level)} {label}"


def _section_body(section: ElementTree.Element) -> str:
    """The section's text, one line per content paragraph or subsection, without its source
    credit and notes (stored apart as history and notes)."""
    lines: list[str] = []
    for child in section:
        tag = _local(child.tag)
        if tag in ("num", "heading", "sourceCredit", "notes"):
            continue
        if tag == "content" and len(child):
            for paragraph in child:
                line = _text(paragraph)
                if line:
                    lines.append(line)
        else:
            line = _text(child)
            if line:
                lines.append(line)
    return "\n".join(lines).strip()


def _history(section: ElementTree.Element) -> str | None:
    credits = [_text(c) for c in section.findall(f"{NS}sourceCredit")]
    joined = "\n".join(c for c in credits if c)
    return joined or None


def _notes(section: ElementTree.Element) -> str | None:
    notes = section.find(f"{NS}notes")
    if notes is None:
        return None
    lines = [_text(note) for note in notes.findall(f"{NS}note")]
    joined = "\n".join(line for line in dict.fromkeys(lines) if line)
    return joined or None


def _parse_section(section: ElementTree.Element, cite: str) -> Section:
    heading = _text(section.find(f"{NS}heading"))
    body = _section_body(section)
    if not body and not heading:
        raise UsCodeParseError(f"{cite}: no section text")
    return Section(
        cite=cite,
        title=heading,
        body=body or heading,
        history=_history(section),
        notes=_notes(section),
    )


def parse_zip(payload: bytes, title: Title) -> tuple[list[Node], list[Section]]:
    """Every structural node and every section in one title's USLM zip."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(payload))
    except zipfile.BadZipFile as err:
        raise UsCodeParseError(f"{title.cite}: {err}") from err
    names = [n for n in archive.namelist() if n.lower().endswith(".xml")]
    if len(names) != 1:
        raise UsCodeParseError(f"{title.cite}: expected one XML file, found {names}")
    try:
        root = ElementTree.fromstring(archive.read(names[0]))
    except ElementTree.ParseError as err:
        raise UsCodeParseError(f"{title.cite}: {err}") from err
    main = root.find(f"{NS}main")
    if main is None:
        raise UsCodeParseError(f"{title.cite}: no main element")

    nodes: list[Node] = []
    sections: list[Section] = []

    def walk(element: ElementTree.Element, parent: str | None, depth: int) -> None:
        level = _local(element.tag)
        if level not in STRUCTURAL:
            return
        identifier = element.get("identifier") or ""
        if level != "title" and not identifier.startswith("/us/usc/"):
            return
        label = title.number if level == "title" else _label(level, element, identifier)
        cite = _cite(title, level, label)
        nodes.append(
            Node(
                level=level,  # type: ignore[arg-type]
                cite=cite,
                parent_cite=parent,
                sort_key=_pad(label),
                depth=depth,
                heading=_text(element.find(f"{NS}heading")) or None,
                official_url=f"{OFFICIAL}{identifier.rstrip('/')}/",
            )
        )
        if level == "section":
            sections.append(_parse_section(element, cite))
        for child in element:
            walk(child, cite, depth + 1)

    for element in main:
        walk(element, None, 0)
    if not nodes:
        raise UsCodeParseError(f"{title.cite}: no structural nodes")
    return nodes, sections
