"""The Code of Alabama from the Legislature's keyless API (K-662, decision 0671).

`alaleg.gov/api/code-of-alabama` returns the code as a flat list of title, chapter, article,
division, and section rows, 500 per page. It publishes no page count and no page-level change
stamp, so the plan walks `PAGES` pages (the code ended at page 119 on 2026-12-08) and each run
re-reads them; a page's rows still carry their own `updatedAt` for the tree. The API needs no
key and its `robots.txt` is absent, so decision 0369 approves it in advance.

The cite is `Ala. Code § 25-5-1`; bill text writes `Section 25-5-1, Code of Alabama 1975`.
"""

from __future__ import annotations

import html
import json
import re
from urllib.parse import quote

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

API = "https://alaleg.gov/api/code-of-alabama"
OFFICIAL = "https://alaleg.gov/code-of-alabama"
PAGES = 120
PAGE_SIZE = 500
_TAG = re.compile(r"<[^>]+>")

_NUM = r"\d+[A-Za-z]?-\d+[A-Za-z]?-\d+(?:\.\d+)?[A-Za-z]?"
_NUM_RE = re.compile(_NUM)
_CODE = re.compile(rf"\bAla\.?\s+Code\s*,?\s*(?:§{{1,2}}|sections?|secs?\.?)\s*({_NUM})", re.I)
_OF = re.compile(
    rf"\b(?:Section|Sections|Sec\.?)\s+({_NUM})\s+of\s+(?:the\s+)?Code\s+of\s+Alabama\b",
    re.I,
)
_COMMA = re.compile(
    rf"\b(?:Section|Sections|Sec\.?)\s+({_NUM})\s*,\s*"
    r"(?:Code\s+of\s+Alabama(?:\s+1975)?|Ala\.?\s+Code(?:\s+1975)?)\b",
    re.I,
)
_ALABAMA = re.compile(
    rf"\bCode\s+of\s+Alabama(?:\s+1975)?\s*,?\s*(?:§{{1,2}}|sections?)\s*({_NUM})", re.I
)
# Bills list the sections they amend: "Sections 31-6-4, 31-6-5, and 31-6-11, Code of Alabama
# 1975". A session-law note ("as last amended by Act 2023-350") can sit inside the list, so a
# number within a short distance of the code's name is also a cite.
_SEP = r"(?:\s*,\s*(?:and\s+)?|\s+and\s+)"
_LIST = re.compile(rf"\b(?:Sections?|Sec\.?)\s+{_NUM}(?>(?:{_SEP}{_NUM})*)", re.I)
_NEAR_CODE = re.compile(
    rf"\b({_NUM})\b(?=[^;]{{0,240}}?\b(?:Code\s+of\s+Alabama|Ala\.?\s+Code)\b)", re.I
)
# The three-part number is distinctive enough that Alabama bills write a bare
# "Section 13A-1-2" when the code name is understood.
_BARE = re.compile(rf"\b(?:Sections?|Sec\.?)\s+({_NUM})\b", re.I)


def _clean(text: str | None) -> str:
    if not text:
        return ""
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


def _ancestor(
    rows: dict[int, dict[str, object]], row: dict[str, object], kinds: set[str]
) -> dict[str, object] | None:
    seen: set[int] = set()
    parent = row.get("parentId")
    for _ in range(8):
        if not isinstance(parent, int) or parent in seen:
            return None
        seen.add(parent)
        found = rows.get(parent)
        if found is None or found is row:
            return None
        if str(found.get("type") or "").lower() in kinds:
            return found
        parent = found.get("parentId")
    return None


def _title_chapter(row: dict[str, object]) -> tuple[str | None, str | None]:
    display = str(row.get("displayId") or "")
    kind = str(row.get("type") or "").lower()
    if kind == "title":
        return display or None, None
    parts = display.split("-")
    if len(parts) >= 2:
        return parts[0], parts[1]
    range_text = str(row.get("sectionRange") or "")
    match = re.search(r"(\d+[A-Za-z]?)-(\d+[A-Za-z]?)", range_text)
    if match:
        return match.group(1), match.group(2)
    return None, None


def _node_cite(row: dict[str, object], rows: dict[int, dict[str, object]]) -> str:
    kind = str(row.get("type") or "").lower()
    display = str(row.get("displayId") or "")
    title, chapter = _title_chapter(row)
    if kind == "title":
        return f"Ala. Code tit. {display}"
    article = _ancestor(rows, row, {"chapter"})
    if article is not None:
        title, chapter = _title_chapter(article)
    if kind == "chapter":
        return f"Ala. Code tit. {title}, ch. {display}"
    if kind == "article":
        return f"Ala. Code tit. {title}, ch. {chapter}, art. {display}"
    if kind == "division":
        return f"Ala. Code tit. {title}, ch. {chapter}, div. {display}"
    return f"Ala. Code § {display}"


def _parent_cite(row: dict[str, object], rows: dict[int, dict[str, object]]) -> str | None:
    kind = str(row.get("type") or "").lower()
    if kind == "title":
        return None
    title, chapter = _title_chapter(row)
    if kind == "chapter":
        return f"Ala. Code tit. {title}"
    if kind in ("article", "division"):
        return f"Ala. Code tit. {title}, ch. {chapter}"
    parent = _ancestor(rows, row, {"article", "division", "chapter"})
    if parent is not None:
        return _node_cite(parent, rows)
    return f"Ala. Code tit. {title}, ch. {chapter}"


def _parse_page(payload: bytes) -> Parsed:
    try:
        rows = json.loads(payload)
    except ValueError as err:
        raise ValueError(f"not a code page: {err}") from err
    if not isinstance(rows, list):
        raise ValueError("not a code page")
    by_id = {int(row["id"]): row for row in rows if isinstance(row, dict) and "id" in row}
    nodes: list[StateNode] = []
    sections: list[Section] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        kind = str(row.get("type") or "").lower()
        display = str(row.get("displayId") or "")
        if not kind or not display:
            continue
        cite = _node_cite(row, by_id)
        heading = _clean(row.get("catchLine")) or _clean(row.get("title")) or None
        nodes.append(
            StateNode(
                level=kind,
                cite=cite,
                parent_cite=_parent_cite(row, by_id),
                sort_key=f"{int(row.get('sortOrder') or 0):08d}",
                heading=heading,
                official_url=f"{OFFICIAL}?section={quote(display)}",
                depth=int(row.get("hierarchyLevel") or 0),
            )
        )
        if kind != "section":
            continue
        body = _clean(row.get("content"))
        history = _clean(row.get("history")) or None
        if body or history:
            sections.append(
                Section(
                    cite=cite,
                    title=heading or "",
                    body=body,
                    history=history,
                    notes=None,
                )
            )
    return Parsed(nodes=nodes, sections=sections)


class AlabamaCode:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:al/government"
    abbr = "al"
    name = "Code of Alabama"
    short = "Ala. Code"
    prefixes = ("Ala. Code", "Alabama Code", "Code of Alabama")
    time_zone = "America/Chicago"
    home_url = OFFICIAL
    source = "al-code"
    hosts = ("alaleg.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        return [
            FetchUnit(
                url=f"{API}?page={page}",
                kind="page",
                group=f"Ala. Code page {page}",
                sort=page,
            )
            for page in range(1, PAGES + 1)
        ]

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind != "page":
            raise ValueError(f"{unit.kind}: unknown unit")
        return _parse_page(payload)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_CODE, _OF, _COMMA, _ALABAMA, _BARE, _NEAR_CODE):
            for match in pattern.finditer(text):
                number = match.group(1).rstrip(".,;:")
                found.add(f"Ala. Code § {number}")
        for match in _LIST.finditer(text):
            found.update(f"Ala. Code § {number}" for number in _NUM_RE.findall(match.group(0)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        return (
            cite.removeprefix("Ala. Code § ")
            .removeprefix("Ala. Code tit. ")
            .replace(", ch. ", "-")
            .replace(", art. ", "-")
            .replace(", div. ", "-")
        )


CODE = AlabamaCode()
