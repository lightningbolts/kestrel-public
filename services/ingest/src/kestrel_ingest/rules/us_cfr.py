"""The Code of Federal Regulations from govinfo's eCFR bulk XML (K-942, decision 0843).

`https://www.govinfo.gov/bulkdata/json/ECFR` lists one folder per CFR title with its last
modified time (sent `Accept: application/json`). Only a title whose folder stamp changed is read:
its folder JSON names the title's XML file, which is fetched whole and parsed as a stream with
`ElementTree.iterparse` so a large title (Title 40 is about 154 MB) stays well under 1 GB of
memory. The bulk XML splits a long title into volumes, each wrapped in its own DIV1 TITLE; all
volumes of one file become the one title node, and a repeated part or section keeps its first
appearance.

Each DIV3 CHAPTER, DIV4 SUBCHAP, DIV5 PART, DIV6 SUBPART, and DIV7 SUBJGRP becomes a node at
level `chapter` (the schema has title, chapter, and section); a part's citation is
`<title> CFR part <number>`, the form a Federal Register cfr_reference uses, and a section's is
`<title> CFR <section number>`. Authority citations in each part's `<AUTH>` become
`core.rule_statute_refs` for its sections. ecfr.gov's full-text API is not used: its robots.txt
disallows it.
"""

from __future__ import annotations

import io
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from xml.etree import ElementTree

from kestrel_ingest.rules.us_fr import Authority, PublicLaw, authority_cites
from kestrel_ingest.statutes.store import US

ADAPTER = "us-cfr"
CODE = "cfr"
NAME = "Code of Federal Regulations"
SHORT = "CFR"
ZONE = "America/New_York"
ROOT = "https://www.govinfo.gov/bulkdata/json/ECFR"
OFFICIAL = "https://www.ecfr.gov/current"
HOME = "https://www.ecfr.gov/"
JURISDICTION = US


class CfrParseError(ValueError):
    """A listing or title XML that does not read as govinfo's eCFR bulk files."""


@dataclass(frozen=True)
class TitleFolder:
    title: int
    name: str
    last_modified: str
    link: str


@dataclass(frozen=True)
class FolderFile:
    name: str
    link: str
    last_modified: str
    size: int | None


@dataclass(frozen=True)
class Node:
    level: str  # 'title', 'chapter', 'section'
    cite: str
    parent_cite: str | None
    sort_key: str
    depth: int
    heading: str | None
    official_url: str
    statute_refs: tuple[str, ...] = ()


@dataclass(frozen=True)
class Section:
    node: Node
    title: str
    body: str
    history: str | None

    @property
    def cite(self) -> str:
        return self.node.cite


@dataclass(frozen=True)
class TitleSummary:
    title: int
    heading: str
    sections: frozenset[str]
    nodes: frozenset[str]


@dataclass
class _Frame:
    elem: Any
    tag: str
    type: str | None
    number: str | None
    label: str | None
    level: str
    cite: str
    parent_cite: str | None
    sort_key: str
    depth: int
    path: str
    heading: str | None = None
    auth_texts: list[str] = field(default_factory=list)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _text(element: Any) -> str:
    return " ".join("".join(element.itertext()).split())


def _sort_key(label: str) -> str:
    return re.sub(r"\d+", lambda m: f"{int(m.group()):08d}", label.lower())


def parse_root(payload: bytes) -> list[TitleFolder]:
    try:
        data = json.loads(payload)
    except (ValueError, UnicodeDecodeError) as err:
        raise CfrParseError(f"not JSON: {err}") from err
    if not isinstance(data, dict) or not isinstance(data.get("files"), list):
        raise CfrParseError("no files in the ECFR root listing")
    out: list[TitleFolder] = []
    for item in data["files"]:
        if not isinstance(item, dict):
            continue
        title = item.get("cfrTitle")
        if not isinstance(title, int) or title <= 0:
            continue
        stamp = item.get("formattedLastModifiedTime")
        link = item.get("link")
        if not isinstance(stamp, str) or not isinstance(link, str):
            continue
        out.append(
            TitleFolder(
                title=title,
                name=str(item.get("name") or f"title-{title}"),
                last_modified=stamp,
                link=link,
            )
        )
    if not out:
        raise CfrParseError("no CFR titles in the ECFR root listing")
    return sorted(out, key=lambda t: t.title)


def parse_folder(payload: bytes) -> FolderFile:
    try:
        data = json.loads(payload)
    except (ValueError, UnicodeDecodeError) as err:
        raise CfrParseError(f"not JSON: {err}") from err
    if not isinstance(data, dict) or not isinstance(data.get("files"), list):
        raise CfrParseError("no files in the ECFR title folder")
    for item in data["files"]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("justFileName") or "")
        if not (name.lower().endswith(".xml") or item.get("fileExtension") == "xml"):
            continue
        link = item.get("link")
        if not isinstance(link, str):
            continue
        size = item.get("size")
        return FolderFile(
            name=name,
            link=link,
            last_modified=str(item.get("formattedLastModifiedTime") or ""),
            size=int(size) if isinstance(size, int) else None,
        )
    raise CfrParseError("no XML file in the ECFR title folder")


_MONTHS = {
    m: i + 1
    for i, m in enumerate(
        (
            "Jan",
            "Feb",
            "Mar",
            "Apr",
            "May",
            "Jun",
            "Jul",
            "Aug",
            "Sep",
            "Oct",
            "Nov",
            "Dec",
        )
    )
}


def stamp_date(stamp: str) -> date | None:
    """'15-Dec-2026 22:58' as a date."""
    m = re.match(r"^\s*(\d{1,2})-([A-Za-z]{3})-(\d{4})\b", stamp)
    if not m or m.group(2).title() not in _MONTHS:
        return None
    try:
        return date(int(m.group(3)), _MONTHS[m.group(2).title()], int(m.group(1)))
    except ValueError:
        return None


def _strip_prefix(heading: str | None, pattern: str) -> str | None:
    if heading is None:
        return None
    text = " ".join(heading.split())
    text = re.sub(pattern, "", text, count=1, flags=re.I).strip()
    return text or None


def _title_heading(header_title: str | None, volume_heading: str | None, title: int) -> str:
    for candidate in (header_title, volume_heading):
        if not candidate:
            continue
        text = " ".join(candidate.split())
        text = re.sub(r"^Title\s+\d+[A-Za-z]?\s*[:—–-]\s*", "", text, flags=re.I)
        text = re.sub(r"\s*--\s*Volume\s+\d+\s*$", "", text, flags=re.I)
        text = text.strip()
        if text:
            return text
    return f"Title {title}"


def _section_label(number: str | None) -> str | None:
    if not number:
        return None
    label = re.sub(r"^\s*§+\s*", "", number).strip()
    return " ".join(label.split()) or None


def _section_heading(heading: str | None, label: str) -> str | None:
    if heading is None:
        return None
    text = " ".join(heading.split())
    text = re.sub(r"^\s*§+\s*", "", text).strip()
    if text.startswith(label):
        text = text[len(label) :].lstrip(" .—–-:")
    else:
        m = re.match(r"^[\w.\-–]+", text)
        if m:
            text = text[m.end() :].lstrip(" .—–-:")
    return text.strip() or None


def _structural(
    frame: _Frame,
    title: int,
    parent: _Frame | None,
    title_cite: str,
) -> tuple[str, str, str, int, str] | None:
    """(level, cite, parent_cite, depth, official path) for a structural frame."""
    tag, typ, n = frame.tag, frame.type or "", frame.number
    if not n:
        return None
    base = parent.cite if parent is not None else title_cite
    depth = (parent.depth + 1) if parent is not None else 1
    parent_path = parent.path if parent is not None else f"title-{title}"
    if tag == "DIV1" and typ == "TITLE":
        return None
    if tag == "DIV2" and typ == "SUBTITLE":
        cite = f"{title} CFR subtitle {n}"
        path = f"{parent_path}/subtitle-{n}"
        return "chapter", cite, base, depth, path
    if tag == "DIV3" and typ == "CHAPTER":
        cite = f"{title} CFR ch. {n}"
        path = f"{parent_path}/chapter-{n}"
        return "chapter", cite, title_cite if parent is None else base, depth, path
    if tag == "DIV4" and typ == "SUBCHAP":
        cite = f"{base} subch. {n}"
        path = f"{parent_path}/subchapter-{n}"
        return "chapter", cite, base, depth, path
    if tag == "DIV5" and typ == "PART":
        cite = f"{title} CFR part {n}"
        path = f"{parent_path}/part-{n}"
        return "chapter", cite, base, depth, path
    if tag == "DIV6" and typ == "SUBPART":
        cite = f"{base} subpt. {n}"
        path = f"{parent_path}/subpart-{n}"
        return "chapter", cite, base, depth, path
    if tag == "DIV7" and typ == "SUBJGRP":
        cite = f"{base} subjgrp. {n}"
        path = f"{parent_path}/subject-group-{n}"
        return "chapter", cite, base, depth, path
    if tag == "DIV8" and typ == "SECTION":
        label = _section_label(frame.number)
        if label is None:
            return None
        cite = f"{title} CFR {label}"
        path = f"{parent_path}/section-{label.replace(' ', '-')}"
        return "section", cite, base, depth, path
    if typ == "APPENDIX":
        cite = f"{base} appendix {n}"
        path = f"{parent_path}/appendix-{n.replace(' ', '-')}"
        return "appendix", cite, base, depth, path
    # An unexpected structural element is kept under its source label rather than dropped.
    slug = re.sub(r"[^A-Za-z0-9]+", "-", f"{typ or tag}-{n}").strip("-")
    cite = f"{base} {typ.lower() or tag.lower()} {n}"
    return "chapter", cite, base, depth, f"{parent_path}/{slug}"


def _frame_heading(frame: _Frame) -> str | None:
    heading = frame.heading
    if frame.level == "volume":
        return None
    typ = frame.type or ""
    n = frame.number or ""
    if typ == "TITLE":
        return _strip_prefix(heading, r"^Title\s+\d+[A-Za-z]?[—–:\-]\s*")
    if typ == "CHAPTER":
        return _strip_prefix(heading, rf"^CHAPTER\s+{re.escape(n)}\s*[—–\-]\s*")
    if typ == "SUBCHAP":
        return _strip_prefix(heading, rf"^SUBCHAPTER\s+{re.escape(n)}\s*[—–\-]\s*")
    if typ == "SUBTITLE":
        return _strip_prefix(heading, rf"^Subtitle\s+{re.escape(n)}\s*[—–\-]\s*")
    if typ == "PART":
        return _strip_prefix(heading, rf"^PART\s+{re.escape(n)}\s*[—–\-]\s*")
    if typ == "SUBPART":
        return _strip_prefix(heading, rf"^Subpart\s+{re.escape(n)}\s*[—–\-]\s*")
    if typ == "SECTION":
        label = _section_label(n) or ""
        return _section_heading(heading, label)
    return _strip_prefix(heading, r"^[^A-Za-z0-9(\[]+") if heading else None


def _section_text(elem: Any, frame: _Frame) -> tuple[str, str, str | None]:
    title = _frame_heading(frame)
    body: list[str] = []
    history: list[str] = []
    for child in elem:
        tag = _local(child.tag)
        if tag == "HEAD":
            continue
        text = _text(child)
        if not text:
            continue
        if tag in ("CITA", "NOTE"):
            history.append(text)
        else:
            body.append(text)
    return (
        " ".join((title or "").split()),
        "\n".join(body).strip(),
        "\n".join(history).strip() or None,
    )


def _merge_authority(texts: list[str]) -> tuple[str, ...]:
    us_codes: list[str] = []
    public_laws: list[PublicLaw] = []
    seen_us: set[str] = set()
    seen_laws: set[tuple[int, int]] = set()
    for text in texts:
        authority: Authority = authority_cites(text)
        for cite in authority.us_codes:
            if cite not in seen_us:
                seen_us.add(cite)
                us_codes.append(cite)
        for law in authority.public_laws:
            key = (law.congress, law.number)
            if key not in seen_laws:
                seen_laws.add(key)
                public_laws.append(law)
    return (*us_codes, *(law.cite for law in public_laws))


_STRUCTURAL = {"DIV1", "DIV2", "DIV3", "DIV4", "DIV5", "DIV6", "DIV7", "DIV8", "DIV9"}


def _walk_title(payload: bytes, title_number: int) -> Iterator[Node | Section]:
    """Stream one title's nodes and sections, clearing elements as they end. Validates the
    whole document's structure, title identity, and non-empty section inventory before yielding
    the closing title node."""
    title_cite = f"{title_number} CFR"
    title_official = f"{OFFICIAL}/title-{title_number}"
    stack: list[_Frame] = []
    seen_nodes: set[str] = set()
    seen_sections: set[str] = set()
    header_title: str | None = None
    volume_heading: str | None = None
    root_tag: str | None = None
    identity: str | None = None
    ecfrbrws = False
    volumes = 0
    bad_node: str | None = None
    try:
        for event, elem in ElementTree.iterparse(io.BytesIO(payload), events=("start", "end")):
            tag = _local(elem.tag)
            if event == "start":
                if root_tag is None:
                    root_tag = tag
                    if root_tag != "DLPSTEXTCLASS":
                        raise CfrParseError(f"{title_cite}: unexpected XML root {tag!r}")
                if tag == "ECFRBRWS":
                    ecfrbrws = True
                    continue
                if tag == "IDNO":
                    continue
                if tag not in _STRUCTURAL:
                    continue
                typ = elem.get("TYPE")
                number = elem.get("N")
                label = number
                if tag == "DIV1" and typ == "TITLE":
                    volumes += 1
                    node_id = elem.get("NODE")
                    if node_id and not node_id.startswith(f"{title_number}:"):
                        bad_node = node_id
                if tag == "DIV8" and typ == "SECTION":
                    label = _section_label(number)
                parent = stack[-1] if stack else None
                if tag == "DIV1" and typ == "TITLE":
                    frame = _Frame(
                        elem=elem,
                        tag=tag,
                        type=typ,
                        number=number,
                        label=label,
                        level="volume",
                        cite=title_cite,
                        parent_cite=None,
                        sort_key=_sort_key(str(title_number)),
                        depth=0,
                        path=f"title-{title_number}",
                    )
                else:
                    if parent is None:
                        # A file without a DIV1 wrapper still names its title.
                        base_parent_cite: str | None = title_cite
                        base_depth = 0
                        base_path = f"title-{title_number}"
                    else:
                        base_parent_cite = parent.cite
                        base_depth = parent.depth
                        base_path = parent.path
                    light = _Frame(
                        elem=elem,
                        tag=tag,
                        type=typ,
                        number=number,
                        label=label,
                        level="chapter",
                        cite=title_cite,
                        parent_cite=base_parent_cite,
                        sort_key=_sort_key(str(number or "")),
                        depth=base_depth + 1,
                        path=base_path,
                    )
                    structural = _structural(light, title_number, parent, title_cite)
                    if structural is None:
                        continue
                    level, cite, parent_cite, depth, path = structural
                    frame = _Frame(
                        elem=elem,
                        tag=tag,
                        type=typ,
                        number=number,
                        label=label,
                        level=level,
                        cite=cite,
                        parent_cite=parent_cite,
                        sort_key=_sort_key(str(label or number or "")),
                        depth=depth,
                        path=path,
                    )
                stack.append(frame)
                continue
            # end event
            if tag == "IDNO":
                if (elem.get("TYPE") or "").strip().lower() == "title":
                    identity = _text(elem)
                elem.clear()
                continue
            if tag == "TITLE" and not stack:
                if not header_title:
                    text = _text(elem)
                    if text:
                        header_title = text
                elem.clear()
                continue
            if tag == "HEAD":
                if stack and stack[-1].heading is None:
                    stack[-1].heading = _text(elem)
                elem.clear()
                continue
            if tag == "AUTH":
                if stack:
                    stack[-1].auth_texts.append(_text(elem))
                elem.clear()
                continue
            if tag in _STRUCTURAL and stack and stack[-1].elem is elem:
                frame = stack.pop()
                if frame.level == "section":
                    title, body, history = _section_text(elem, frame)
                    node = Node(
                        level="section",
                        cite=frame.cite,
                        parent_cite=frame.parent_cite,
                        sort_key=frame.sort_key,
                        depth=frame.depth,
                        heading=title or None,
                        official_url=f"{OFFICIAL}/{frame.path}",
                    )
                    if frame.cite not in seen_sections:
                        seen_sections.add(frame.cite)
                        yield Section(
                            node=node,
                            title=title,
                            body=body,
                            history=history,
                        )
                elif frame.level == "volume":
                    if volume_heading is None:
                        volume_heading = frame.heading
                elif frame.level != "appendix" and frame.cite not in seen_nodes:
                    seen_nodes.add(frame.cite)
                    node = Node(
                        level=frame.level,
                        cite=frame.cite,
                        parent_cite=frame.parent_cite,
                        sort_key=frame.sort_key,
                        depth=frame.depth,
                        heading=_frame_heading(frame),
                        official_url=f"{OFFICIAL}/{frame.path}",
                        statute_refs=_merge_authority(frame.auth_texts),
                    )
                    yield node
                elem.clear()
    except ElementTree.ParseError as err:
        raise CfrParseError(f"{title_cite}: {err}") from err
    if root_tag != "DLPSTEXTCLASS":
        raise CfrParseError(f"{title_cite}: not an eCFR title XML document")
    if identity is None or identity.strip() != str(title_number):
        raise CfrParseError(f"{title_cite}: title identity {identity!r} does not match")
    if not ecfrbrws or volumes == 0:
        raise CfrParseError(f"{title_cite}: no eCFR title body")
    if bad_node is not None:
        raise CfrParseError(f"{title_cite}: volume node {bad_node!r} names another title")
    if not seen_sections:
        raise CfrParseError(f"{title_cite}: no sections in title")
    heading = _title_heading(header_title, volume_heading, title_number)
    yield Node(
        level="title",
        cite=title_cite,
        parent_cite=None,
        sort_key=_sort_key(str(title_number)),
        depth=0,
        heading=heading,
        official_url=title_official,
    )


def validate_title(payload: bytes, title_number: int) -> TitleSummary:
    """Parse the whole title once and reject an unexpected, empty, or wrong-title document."""
    heading = f"Title {title_number}"
    sections: set[str] = set()
    nodes: set[str] = set()
    for event in _walk_title(payload, title_number):
        if isinstance(event, Section):
            sections.add(event.cite)
        elif event.level == "title":
            heading = event.heading or heading
        else:
            nodes.add(event.cite)
    return TitleSummary(
        title=title_number,
        heading=heading,
        sections=frozenset(sections),
        nodes=frozenset(nodes),
    )


def walk_title(payload: bytes, title_number: int) -> Iterator[Node | Section]:
    """Stream a title that already passed `validate_title`."""
    yield from _walk_title(payload, title_number)


def iter_title(payload: bytes, title_number: int) -> Iterator[Node | Section]:
    """Validate then stream one title's nodes and sections. Structural nodes (title, chapters
    including parts and subparts) are yielded as `Node`; each section is yielded as a `Section`
    carrying its `Node`. Nothing is yielded for an invalid or empty document."""
    validate_title(payload, title_number)
    yield from _walk_title(payload, title_number)


def statute_refs(entity: Section | Node) -> set[tuple[str, str]]:
    """The authority cites this CFR node or section names, as (statute cite, 'authority')."""
    refs = entity.node.statute_refs if isinstance(entity, Section) else entity.statute_refs
    return {(cite, "authority") for cite in refs}
