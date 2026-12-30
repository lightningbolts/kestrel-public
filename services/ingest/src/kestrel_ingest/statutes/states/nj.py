"""The New Jersey Statutes from the Legislature's bulk plain-text download (K-657).

`pub.njleg.gov/statutes/STATUTES-TEXT.zip` is the Legislature's own unannotated text of the
General and Permanent Statutes: one 84 MB `STATUTES.TXT` inside a 41 MB zip. The download page
that links it is a JavaScript page, but its own catalog answers at
`www.njleg.state.nj.us/api/downloads/statutes/pub.njleg.gov/Statutes`; the entry for the zip
carries the `DateModified` the loader uses as the change stamp. The zip is the whole code in one
request, so a first read is one file, not the twenty thousand title pages decision 0661 expected.

The text is a title line (`TITLE 10  CIVIL RIGHTS`), then sections as `10:5-12  caption`, with
the body indented under it. Each section ends with a history line (`L.1945, c.169...`), which is
dropped: only the statute text is kept. The cite is `N.J. Stat. Ann. § 10:5-12`; a chapter is
`N.J. Stat. Ann. ch. 10:5` and a title is `N.J. Stat. Ann. tit. 10`.
"""

from __future__ import annotations

import html
import io
import json
import re
import zipfile
from typing import Any

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://www.njleg.state.nj.us"
CATALOG = f"{ROOT}/api/downloads/statutes/pub.njleg.gov/Statutes"
ZIP = "https://pub.njleg.gov/statutes/STATUTES-TEXT.zip"
OFFICIAL = (
    "https://lis.njleg.state.nj.us/nxt/gateway.dll/statutes/1"
    "?f=templates&fn=default.htm&vid=Publish:10.1048/Enu"
)
SHORT = "N.J. Stat. Ann."
CODE_CITE = SHORT

# A title line, a section start, and the history note that ends a section.
_TITLE = re.compile(r"^TITLE\s+(\d+[A-Z]?)\s+(\S.*?)\s*$")
_SECTION = re.compile(r"^(\d+[A-Z]?:\d+[A-Z]?-\d+[A-Za-z]?(?:\.\d+)?)\.?\s+(\S.*?)\s*$")
_HISTORY = re.compile(
    r"^\s*(?:L\.\s?\d|L\.\d|Amended\s+by\b|Added\s+by\b|Repealed\s+by\b|R\.S\.\d|C\.S\.\d)",
    re.I,
)
_HEADER = re.compile(r"^(?:NEW JERSEY GENERAL AND PERMANENT STATUTES|\(UPDATED THROUGH)\b")

_CODE = (
    r"(?:N\.\s*J\.\s*(?:Stat\.\s*Ann\.|S\.\s*A\.|Stat\.)|N\.J\.S\.A\."
    r"|New\s+Jersey\s+Statutes\s+Annotated)"
)
_CITE = re.compile(
    rf"\b{_CODE}\s*,?\s*(?:§{{1,2}}\s*)?(\d+[A-Z]?:\d+[A-Z]?-\d+[A-Za-z]?(?:\.\d+)?)\b",
    re.I,
)
# New Jersey bill text cites the compiled statute as C.10:5-12, often after the public law.
_C_FORM = re.compile(r"\bC\.\s*(\d+[A-Z]?:\d+[A-Z]?-\d+[A-Za-z]?(?:\.\d+)?)\b", re.I)


def _clean(text: str) -> str:
    return " ".join(html.unescape(text).split())


def _payload(response: object) -> bytes:
    payload = getattr(response, "payload", None)
    if isinstance(payload, (bytes, bytearray)):
        return bytes(payload)
    body = getattr(response, "body", None)
    if isinstance(body, (bytes, bytearray)):
        return bytes(body)
    raise RuntimeError("the source returned no payload")


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(part) for part in re.split(r"[:.-]", number) if part)


def cite_for(number: str) -> str:
    return f"{SHORT} § {number}"


class NewJerseyStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:nj/government"
    abbr = "nj"
    name = "New Jersey Statutes"
    short = SHORT
    prefixes = ("N.J. Stat. Ann.", "N.J.S.A.", "N.J. Stat.")
    time_zone = "America/New_York"
    home_url = OFFICIAL
    source = "nj-statutes"
    hosts = ("www.njleg.state.nj.us", "pub.njleg.gov")

    def plan(self, client: Any) -> list[FetchUnit]:
        """The one text zip, stamped with the catalog's own modification date."""
        stamp: str | None = None
        try:
            page = _payload(client.get(CATALOG)).decode("utf-8", "replace")
            for entry in json.loads(page):
                if entry.get("FileName") == "STATUTES-TEXT.zip":
                    stamp = entry.get("DateModified") or None
                    break
        except (RuntimeError, ValueError, TypeError):
            stamp = None
        return [FetchUnit(url=ZIP, kind="statutes", stamp=stamp, group=CODE_CITE, sort=0)]

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind != "statutes":
            raise ValueError(f"{unit.kind}: unknown unit")
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            names = archive.namelist()
            name = (
                "STATUTES.TXT"
                if "STATUTES.TXT" in names
                else next((n for n in names if n.upper().endswith(".TXT")), "")
            )
            if not name:
                raise ValueError("the zip holds no statutes text")
            text = archive.read(name).decode("cp1252", "replace")

        nodes: list[StateNode] = []
        sections: list[Section] = []
        seen_titles: set[str] = set()
        seen_chapters: set[str] = set()
        title_cite: str | None = None
        chapter_cite: str | None = None
        current: tuple[str, str, str | None, str, list[str]] | None = None

        def flush() -> None:
            nonlocal current
            if current is None:
                return
            number, cite, parent, heading, lines = current
            body = self._body(number, lines)
            if body:
                sections.append(
                    Section(cite=cite, title=heading, body=body, history=None, notes=None)
                )
            current = None

        for line in text.splitlines():
            if not line.strip():
                if current is not None:
                    current[4].append("")
                continue
            match = _TITLE.match(line)
            if match is not None:
                flush()
                number, heading = match.group(1), _clean(match.group(2))
                title_cite = f"{SHORT} tit. {number}"
                if title_cite not in seen_titles:
                    seen_titles.add(title_cite)
                    nodes.append(
                        StateNode(
                            "title",
                            title_cite,
                            None,
                            _sort_key(number),
                            heading or None,
                            OFFICIAL,
                            0,
                        )
                    )
                chapter_cite = None
                continue
            match = _SECTION.match(line)
            if match is not None:
                flush()
                number = match.group(1)
                heading = _clean(match.group(2)).rstrip(".")
                cite = cite_for(number)
                chapter = number.split("-", 1)[0]
                chapter_cite = f"{SHORT} ch. {chapter}"
                if chapter_cite not in seen_chapters:
                    seen_chapters.add(chapter_cite)
                    nodes.append(
                        StateNode(
                            "chapter",
                            chapter_cite,
                            title_cite,
                            _sort_key(chapter),
                            None,
                            OFFICIAL,
                            1,
                        )
                    )
                nodes.append(
                    StateNode(
                        "section",
                        cite,
                        chapter_cite,
                        _sort_key(number),
                        heading or None,
                        OFFICIAL,
                        2,
                    )
                )
                current = (number, cite, chapter_cite, heading, [])
                continue
            if current is not None:
                current[4].append(line)
        flush()
        return Parsed(nodes=nodes, sections=sections)

    @staticmethod
    def _body(number: str, lines: list[str]) -> str:
        kept: list[str] = []
        for line in lines:
            text = _clean(line)
            if not text or _HISTORY.match(line) or _HEADER.match(text):
                continue
            kept.append(text)
        body = "\n".join(kept)
        # A few sections repeat their own cite as the first body line.
        return re.sub(rf"^{re.escape(number)}\.\s*", "", body)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_CITE, _C_FORM):
            for match in pattern.finditer(text):
                found.add(cite_for(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        for prefix in (f"{SHORT} § ", f"{SHORT} ch. ", f"{SHORT} tit. ", SHORT):
            if cite.startswith(prefix):
                return cite[len(prefix) :].strip()
        return cite


CODE = NewJerseyStatutes()
