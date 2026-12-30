"""The New Mexico Statutes Annotated from the Compilation Commission (K-656, decision 0666).

`nmonesource.com` serves the unannotated NMSA as one PDF per chapter. Its robots.txt allows the
statute collection (it disallows four unrelated item pages), and the text is public law. The
unannotated collection is used so no annotations or editorial notes are taken. There is no HTML
chapter text and no bulk archive.

The cite is `N.M. Stat. Ann. § 28-1-1`; a chapter is `N.M. Stat. Ann. ch. 28` and an article is
`N.M. Stat. Ann. ch. 28, art. 1`. The PDF's `History:` lines are dropped.
"""

from __future__ import annotations

import io
import re
from typing import Any

from pypdf import PdfReader

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

BASE = "https://nmonesource.com/nmos/nmsa-unanno/en"
NAV = f"{BASE}/nav_date.do?iframe=true"
OFFICIAL = "https://nmonesource.com/nmos/nmsa-unanno/en/"

_CHAPTER_LINK = re.compile(
    r'href="/nmos/nmsa-unanno/en/item/(\d+)/index\.do"[^>]*>\s*'
    r"Chapter\s+([0-9A-Z]+)\s*-\s*(.*?)\s*</a>",
    re.I | re.S,
)
_PAGE_LINK = re.compile(r'href="[^"]*nav_date\.do\?page=(\d+)"', re.I)
_CHAPTER_HEAD = re.compile(r"^CHAPTER\s+([0-9A-Z]+)\s*$", re.I)
_ARTICLE_HEAD = re.compile(r"^ARTICLE\s+([0-9A-Z]+)\s*$", re.I)
_SECTION_HEAD = re.compile(r"^(\d+-\d+[A-Za-z]?-\d+(?:\.\d+)?)\.\s*(.*)$")
_HISTORY = re.compile(r"^History:", re.I)

# A chapter or article can carry a letter: "32A-3A-13", "24A-8-3".
_NM_SECTION = r"\d+[A-Za-z]?-\d+[A-Za-z]?-\d+(?:\.\d+)?"
_NM_NUM = re.compile(_NM_SECTION)
_CITES = (
    (re.compile(rf"\b({_NM_SECTION})\s*,?\s*NMSA\s*(?:1978)?\b", re.I), "§"),
    (
        re.compile(rf"\bN\.\s*M\.\s*Stat\.\s*Ann\.\s*(?:§{{1,2}}\s*)?({_NM_SECTION})\b", re.I),
        "§",
    ),
    (
        re.compile(rf"\bsections?\s+({_NM_SECTION})\s+of\s+(?:the\s+)?NMSA\b", re.I),
        "§",
    ),
)
# "Sections 32A-8-5 and 32A-8-6 NMSA 1978" is one list with the cue at its end.
_SEP = r"(?:\s*,\s*(?:and\s+)?|\s+and\s+)"
_NM_LIST = re.compile(
    rf"\bSections?\s+{_NM_SECTION}(?>(?:{_SEP}{_NM_SECTION})*)\s*,?\s*NMSA\b", re.I
)


def _payload(client: object, url: str) -> bytes | None:
    get = getattr(client, "get", None)
    if get is None:
        return None
    try:
        raw: Any = get(url)
    except Exception:
        return None
    if raw is None:
        return None
    body = getattr(raw, "payload", raw)
    if isinstance(body, bytes):
        return body
    if isinstance(body, (bytearray, memoryview)):
        return bytes(body)
    if isinstance(body, str):
        return body.encode()
    return None


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(p) for p in re.split(r"[.\-]", number))


def _section_cite(number: str) -> str:
    return f"N.M. Stat. Ann. § {number}"


def _chapter_cite(number: str) -> str:
    return f"N.M. Stat. Ann. ch. {number}"


class NewMexicoStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:nm/government"
    abbr = "nm"
    name = "New Mexico Statutes Annotated"
    short = "N.M. Stat. Ann."
    prefixes = ("N.M. Stat. Ann.", "NMSA")
    time_zone = "America/Denver"
    home_url = BASE
    source = "nm-nmsa"
    hosts = ("nmonesource.com",)

    def plan(self, client: object) -> list[FetchUnit]:
        """Each chapter's unannotated PDF, found on the by-date listing."""
        first = _payload(client, NAV)
        if first is None:
            raise RuntimeError(f"no NMSA listing at {NAV}")
        pages = {1}
        pages.update(int(n) for n in _PAGE_LINK.findall(first.decode("utf-8", "replace")))
        chapters: dict[str, tuple[str, str]] = {}
        for page in sorted(pages):
            url = NAV if page == 1 else f"{BASE}/nav_date.do?iframe=true&page={page}"
            raw = first if page == 1 else _payload(client, url)
            if raw is None:
                raise RuntimeError(f"no NMSA listing page at {url}")
            for item, number, heading in _CHAPTER_LINK.findall(raw.decode("utf-8", "replace")):
                chapters.setdefault(number, (item, heading))
        units: list[FetchUnit] = []
        for number, (item, _) in sorted(chapters.items()):
            units.append(
                FetchUnit(
                    url=f"{BASE}/{item}/1/document.do",
                    kind="chapter",
                    group=_chapter_cite(number),
                    sort=int(re.match(r"\d+", number).group(0)),  # type: ignore[union-attr]
                )
            )
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind != "chapter":
            raise ValueError(f"{unit.kind}: unknown unit")
        text = "\n".join(
            (page.extract_text() or "") for page in PdfReader(io.BytesIO(payload)).pages
        )
        lines = [line.strip() for line in text.splitlines()]
        chapter_number, chapter_heading = _chapter(lines)
        if chapter_number is None:
            return Parsed()
        chapter_cite = _chapter_cite(chapter_number)
        nodes: list[StateNode] = [
            StateNode(
                level="chapter",
                cite=chapter_cite,
                parent_cite=None,
                sort_key=_sort_key(chapter_number),
                heading=chapter_heading,
                official_url=unit.url,
                depth=0,
            )
        ]
        sections: list[Section] = []
        article: str | None = None
        article_lines: list[str] = []
        article_emitted = True
        current: tuple[str, str] | None = None
        body: list[str] = []
        pending_heading = False
        history = False
        for line in lines:
            if not line or line == "UNANNOTATED" or line.isdigit():
                continue
            article_match = _ARTICLE_HEAD.match(line)
            if article_match is not None:
                if current is not None:
                    _append(nodes, sections, chapter_number, article, current, body, unit.url)
                    current, body = None, []
                if article is not None and not article_emitted:
                    _emit_article(
                        nodes, chapter_number, chapter_cite, article, article_lines, unit.url
                    )
                article = article_match.group(1)
                article_lines = []
                article_emitted = False
                continue
            section_match = _SECTION_HEAD.match(line)
            if section_match is not None:
                if current is not None:
                    _append(nodes, sections, chapter_number, article, current, body, unit.url)
                    current, body = None, []
                if article is not None and not article_emitted:
                    _emit_article(
                        nodes, chapter_number, chapter_cite, article, article_lines, unit.url
                    )
                    article_emitted = True
                current = (section_match.group(1), section_match.group(2).strip())
                body = []
                pending_heading = not current[1].endswith(".")
                history = False
                continue
            if article is not None and not article_emitted:
                article_lines.append(line)
                continue
            if current is None:
                continue
            if pending_heading:
                if line[:1].islower():
                    current = (current[0], f"{current[1]} {line}")
                    pending_heading = not current[1].endswith(".")
                    continue
                pending_heading = False
            if _HISTORY.match(line):
                history = True
                continue
            if history:
                continue
            body.append(line)
        if current is not None:
            _append(nodes, sections, chapter_number, article, current, body, unit.url)
        if article is not None and not article_emitted:
            _emit_article(nodes, chapter_number, chapter_cite, article, article_lines, unit.url)
        return Parsed(nodes=nodes, sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern, _ in _CITES:
            for match in pattern.finditer(text):
                found.add(_section_cite(match.group(1)))
        for match in _NM_LIST.finditer(text):
            found.update(_section_cite(number) for number in _NM_NUM.findall(match.group(0)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        rest = cite.removeprefix("N.M. Stat. Ann. ")
        if rest.startswith("§ "):
            return rest[2:]
        if rest.startswith("ch. "):
            rest = rest[len("ch. ") :]
            return rest.replace(", art. ", "-")
        return rest


def _chapter(lines: list[str]) -> tuple[str | None, str | None]:
    for index, line in enumerate(lines):
        match = _CHAPTER_HEAD.match(line)
        if match is None:
            continue
        heading = None
        for later in lines[index + 1 :]:
            if later:
                heading = later.rstrip(".")
                break
        return match.group(1), heading
    return None, None


def _emit_article(
    nodes: list[StateNode],
    chapter_number: str,
    chapter_cite: str,
    article: str,
    lines: list[str],
    url: str,
) -> None:
    heading = " ".join(lines).rstrip(".")
    nodes.append(
        StateNode(
            level="article",
            cite=f"N.M. Stat. Ann. ch. {chapter_number}, art. {article}",
            parent_cite=chapter_cite,
            sort_key=f"{_sort_key(chapter_number)}.{_pad(article)}",
            heading=heading or None,
            official_url=url,
            depth=1,
        )
    )


def _append(
    nodes: list[StateNode],
    sections: list[Section],
    chapter_number: str,
    article: str | None,
    current: tuple[str, str],
    body: list[str],
    url: str,
) -> None:
    number, heading = current
    cite = _section_cite(number)
    nodes.append(
        StateNode(
            level="section",
            cite=cite,
            parent_cite=(
                f"N.M. Stat. Ann. ch. {chapter_number}, art. {article}"
                if article is not None
                else _chapter_cite(chapter_number)
            ),
            sort_key=_sort_key(number),
            heading=heading or None,
            official_url=url,
            depth=2 if article is not None else 1,
        )
    )
    sections.append(
        Section(cite=cite, title=heading, body=" ".join(body), history=None, notes=None)
    )


CODE = NewMexicoStatutes()
