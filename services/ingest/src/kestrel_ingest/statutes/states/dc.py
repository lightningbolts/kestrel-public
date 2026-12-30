"""The District of Columbia Code from the D.C. Council's published XML (K-653, K-1190).

The Council publishes the code as one XML file per section in the public repository
`DCCouncil/law-xml-codified`, and its site asks readers to download it there rather than read
the pages one by one. Each publication is a branch (`publication/<date>`), so the plan reads the
branch list, takes the newest one, and fetches that commit as a single archive. The commit is
the change marker.

Until K-1190 this loader read the site's chapter JSON. That file is a table of contents: it cuts
every paragraph at about 80 characters and leaves out the text of a section that has no numbered
paragraphs, so Kestrel held cut sentences and was missing a third of the code (decision 0967).

The cite is `D.C. Code § 2-1402.11`, and `D.C. Code § 28:1-101` in the Uniform Commercial Code; a
title is `D.C. Code tit. 2`, a chapter is `D.C. Code tit. 2, ch. 14`, and a Uniform Commercial
Code article is `D.C. Code tit. 28, art. 1`. Only the statute text is kept. A section with no
text of its own ("Repealed.", "Not Funded.") is left out, and so is title 99, where the Council
keeps the versions that are not in force while temporary legislation is.
"""

from __future__ import annotations

import io
import json
import posixpath
import re
import zipfile
from collections.abc import Iterator
from xml.etree import ElementTree

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://code.dccouncil.gov"
CODE_PATH = "/us/dc/council/code"
REPOSITORY = "DCCouncil/law-xml-codified"
BRANCHES = f"https://api.github.com/repos/{REPOSITORY}/git/matching-refs/heads/publication/"
_PUBLICATION = re.compile(r"^refs/heads/publication/(\d{4}-\d{2}-\d{2})$")
_CODIFY = "{https://code.dccouncil.us/schemas/codify}"
_NOT_IN_FORCE = "99"

# Forms a D.C. Code cite takes in bill text and in the code itself.
_SECTION_NUM = r"\d+[A-Z]?(?::\d+[A-Z]?)?-\d+(?:\.\d+)?[0-9A-Za-z]*"
_CODE = r"(?:D\.\s*C\.\s*(?:Official\s+)?Code|District\s+of\s+Columbia\s+(?:Official\s+)?Code)"
_CITE = re.compile(rf"\b{_CODE}\s*,?\s*(?:§{{1,2}}|sections?|secs?\.?)\s*({_SECTION_NUM})\b", re.I)
_OF_CODE = re.compile(
    rf"\b(?:section|sections|secs?\.?)\s+({_SECTION_NUM})\s+of\s+(?:the\s+)?{_CODE}\b", re.I
)


def _clean(text: str) -> str:
    return " ".join(text.replace("\u2013", "-").replace("\u2014", "—").split())


def _number(value: str) -> str:
    """A D.C. chapter or section number without the section sign or an en dash."""
    number = _clean(value).lstrip("§").strip()
    return re.sub(r"\([^)]*\)$", "", number).strip()


def cite_for(number: str) -> str:
    return f"D.C. Code § {number}"


def _chapter_cite(title: str, chapter: str) -> str:
    return f"D.C. Code tit. {title}, ch. {chapter}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(value: str) -> str:
    return ".".join(_pad(p) for p in re.split(r"[|.:\-]", value) if p)


def archive_url(commit: str) -> str:
    return f"https://codeload.github.com/{REPOSITORY}/zip/{commit}"


def newest_publication(payload: bytes) -> str:
    """The commit of the newest publication branch in the repository's branch list."""
    try:
        listed = json.loads(payload)
    except ValueError as err:
        raise RuntimeError(f"not a branch list: {err}") from err
    found: list[tuple[str, str]] = []
    for item in listed if isinstance(listed, list) else []:
        match = _PUBLICATION.match(str(item.get("ref") or ""))
        commit = str((item.get("object") or {}).get("sha") or "")
        if match and commit:
            found.append((match.group(1), commit))
    if not found:
        raise RuntimeError(f"no publication branch in {BRANCHES}")
    return max(found)[1]


def _name(item: ElementTree.Element) -> str:
    return item.tag.rsplit("}", 1)[-1] if isinstance(item.tag, str) else ""


def _child(item: ElementTree.Element, name: str) -> str:
    """The text of the first child called `name`, or an empty string."""
    for child in item:
        if _name(child) == name:
            return " ".join("".join(child.itertext()).split())
    return ""


def _flat(item: ElementTree.Element) -> str:
    parts: list[str] = [item.text or ""]
    for child in item:
        if _name(child) == "br":
            parts.append(" ")
        parts.append(_flat(child))
        parts.append(child.tail or "")
    return "".join(parts)


def _text_lines(item: ElementTree.Element) -> Iterator[str]:
    """One line for a text element, or one line per row where it holds a table."""
    pending = item.text or ""
    for child in item:
        if _name(child) in ("table", "thead", "tbody", "tr"):
            yield " ".join(pending.split())
            pending = ""
            if _name(child) == "tr":
                cells = (" ".join(_flat(cell).split()) for cell in child)
                yield " | ".join(cell for cell in cells if cell)
            else:
                yield from _text_lines(child)
        else:
            pending += (" " if _name(child) == "br" else "") + _flat(child)
        pending += child.tail or ""
    yield " ".join(pending.split())


# A block's own label and heading open its first line; the rest is not statute text.
_NOT_TEXT = ("num", "heading", "prefix", "reason", "annotations", "annotation")


def _label(block: ElementTree.Element) -> str:
    """A paragraph's number and heading. The Council marks a number it added only so that the
    paragraph can be cited as `undesignated`, and its own pages do not print it."""
    number = next((c for c in block if _name(c) == "num"), None)
    shown = number is not None and number.get("undesignated") != "true"
    parts = [
        _child(block, "prefix"),
        _child(block, "num") if shown else "",
        _child(block, "heading"),
    ]
    return " ".join(part for part in parts if part)


def _block_lines(block: ElementTree.Element, lead: str = "") -> Iterator[str]:
    """A block's lines in order. `lead` is the label waiting for its first line of text, so
    `(g)` followed at once by `(1)` reads `(g) (1) ...`."""
    for child in block:
        name = _name(child)
        # A `codify:` element is an instruction to the Council's own publishing tool.
        if not name or name in _NOT_TEXT or str(child.tag).startswith(_CODIFY):
            continue
        if name in ("para", "container", "include"):
            opening = " ".join(part for part in (lead, _label(child)) if part)
            lines: Iterator[str] = _block_lines(child, opening)
        else:
            lines = (
                f"{lead} {line}".strip() if index == 0 else line
                for index, line in enumerate([line for line in _text_lines(child) if line])
            )
        used = False
        for line in lines:
            used = True
            yield line
        if used:
            lead = ""
    if lead:
        yield lead


# What stands in place of the text of a section that has none.
_STUB = re.compile(
    r"\[?(?:Repealed|Expired|Not Funded|Not Applicable|Omitted|Abolished|Reserved"
    r"|(?:Recodified|Transferred|Renumbered) (?:as|at|to) §+ ?[\w.:\-]+)\.?\]?\.?",
    re.I,
)


def _section(item: ElementTree.Element, cite: str, heading: str) -> Section | None:
    """The section's text, or None when the code gives it none."""
    lines: list[str] = []
    notes: list[str] = []
    for line in _block_lines(item):
        # "*NOTE: This section includes amendments by temporary legislation ...*"
        (notes if line.startswith("*NOTE") else lines).append(line)
    if not lines:
        return None
    names = {_name(child) for child in item}
    if len(lines) == 1 and "para" not in names:
        # `reason` says why a section is empty ("Repealed"), and the text only repeats it.
        if _STUB.fullmatch(lines[0]) or ("reason" in names and len(lines[0]) < 140):
            return None
    return Section(
        cite=cite,
        title=heading,
        body="\n".join(lines),
        history=None,
        notes="\n".join(note.strip("* ") for note in notes) or None,
    )


class _Archive:
    """The code's own files in one publication, read by the path a reader sees."""

    def __init__(self, payload: bytes) -> None:
        try:
            self._zip = zipfile.ZipFile(io.BytesIO(payload))
        except zipfile.BadZipFile as err:
            raise ValueError(f"not an archive of the D.C. Code: {err}") from err
        index = f"{CODE_PATH}/index.xml"
        roots = [name for name in self._zip.namelist() if name.endswith(index)]
        if len(roots) != 1:
            raise ValueError(f"{len(roots)} code indexes in the archive")
        self._prefix = roots[0].removesuffix(index)
        self.index = index

    def read(self, path: str) -> ElementTree.Element:
        """One file. A file the index names and the archive lacks stops the load: a part of the
        code must not look like a repeal of the rest."""
        return ElementTree.fromstring(self._zip.read(self._prefix + path))


class DistrictOfColumbiaCode:
    jurisdiction_id = "ocd-jurisdiction/country:us/district:dc/government"
    abbr = "dc"
    name = "District of Columbia Code"
    short = "D.C. Code"
    prefixes = ("D.C. Code", "D.C. Official Code", "District of Columbia Official Code")
    time_zone = "America/New_York"
    home_url = f"{ROOT}/us/dc/council/code"
    source = "dc-code"
    hosts = ("api.github.com", "codeload.github.com")

    def plan(self, client: object) -> list[FetchUnit]:
        """The newest publication as one archive, stamped with its commit."""
        raw = client.get(BRANCHES)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no branch list at {BRANCHES}")
        commit = newest_publication(getattr(raw, "payload", raw))
        return [FetchUnit(url=archive_url(commit), kind="code", stamp=commit)]

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        archive = _Archive(payload)
        parsed = Parsed()

        def section(path: str, item: ElementTree.Element, parent: StateNode) -> None:
            number = _number(_child(item, "num"))
            heading = _child(item, "heading") or number
            text = _section(item, cite_for(number), heading) if number else None
            if text is None:
                return
            page = posixpath.basename(path).removesuffix(".xml")
            parsed.nodes.append(
                StateNode(
                    level="section",
                    cite=text.cite,
                    parent_cite=parent.cite,
                    sort_key=_sort_key(number),
                    heading=heading,
                    official_url=f"{ROOT}{CODE_PATH}/sections/{page}",
                    depth=parent.depth + 1,
                )
            )
            parsed.sections.append(text)

        def container(
            path: str, item: ElementTree.Element, parent: StateNode | None, page: str
        ) -> None:
            """Titles, chapters, and the commercial code's articles are nodes. The levels
            between and below them only group sections, so they pass their parent on."""
            level = _child(item, "prefix").lower()
            number = _child(item, "num")
            page = f"{page}/{level}s/{number}"
            node = parent
            if parent is None:
                if number == _NOT_IN_FORCE:
                    return
                cite = f"D.C. Code tit. {number}"
            elif level == "chapter":
                cite = _chapter_cite(parent.cite.removeprefix("D.C. Code tit. "), number)
            elif level == "article" and parent.level == "title":
                cite = f"{parent.cite}, art. {number}"
            else:
                cite = ""
            if cite:
                node = StateNode(
                    level=level if parent is not None else "title",
                    cite=cite,
                    parent_cite=parent.cite if parent is not None else None,
                    sort_key=_sort_key(
                        f"{parent.cite.removeprefix('D.C. Code tit. ')}|{number}"
                        if parent is not None
                        else number
                    ),
                    heading=_child(item, "heading") or None,
                    official_url=f"{ROOT}{CODE_PATH}{page}",
                    depth=parent.depth + 1 if parent is not None else 0,
                )
                parsed.nodes.append(node)
            walk(path, item, node, page)

        def walk(path: str, item: ElementTree.Element, parent: StateNode | None, page: str) -> None:
            for child in item:
                name, where = _name(child), path
                if name == "include":
                    where = posixpath.normpath(
                        posixpath.join(posixpath.dirname(path), child.get("href") or "")
                    )
                    if parent is None and where.startswith(f"{CODE_PATH}/titles/{_NOT_IN_FORCE}/"):
                        continue
                    child = archive.read(where)
                    name = _name(child)
                if name == "container":
                    container(where, child, parent, page)
                elif name == "section" and parent is not None:
                    section(where, child, parent)

        walk(archive.index, archive.read(archive.index), None, "")
        if not parsed.sections:
            raise ValueError("no sections in the archive of the D.C. Code")
        return parsed

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_CITE, _OF_CODE):
            for match in pattern.finditer(text):
                found.add(cite_for(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        for part in (", ch. ", ", art. "):
            if part in cite:
                return cite.split(part)[-1]
        return cite.removeprefix("D.C. Code § ").removeprefix("D.C. Code tit. ")


CODE = DistrictOfColumbiaCode()
