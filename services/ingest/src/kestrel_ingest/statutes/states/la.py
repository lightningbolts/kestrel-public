"""The Louisiana Revised Statutes from the Legislature's own site (K-659, decisions 0661 and
0669).

`legis.la.gov/legis/Laws_Toc.aspx?folder=75&level=Parent` lists the Revised Statutes titles. Its
aspnet tree is drilled by postback, but the title folders are numbered in title order, so the
adapter derives each title's folder (77 for Title 1, then one per title), reads the title's
section list, and fetches each section's printable page. That is about 35,000 requests for the
whole code; the site publishes no bulk file and no per-section change marker, so a full rerun
reads the code again.

The cite is `La. R.S. 23:332`; a title is `La. R.S. tit. 23`. Only the statute text is kept; the
`Acts ...` source line at the end of a section goes in the history field, and the code's `NOTE:`
lines after it go in the notes.
"""

from __future__ import annotations

import html
import re
from urllib.parse import urlsplit

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://legis.la.gov"
INDEX = f"{ROOT}/legis/Laws_Toc.aspx?folder=75&level=Parent"
FIRST_TITLE_FOLDER = 77
OFFICIAL = ROOT

_TAG = re.compile(r"<[^>]+>")
_TITLE_ROW = re.compile(r">TITLE\s+(\d+)</a>\s*</td>\s*<td[^>]*>(.*?)</td>", re.I | re.S)
_TITLE_URL = re.compile(r"folder=(\d+)", re.I)
_SECTION_LINK = re.compile(
    r'href="Law\.aspx\?d=(\d+)"[^>]*>\s*RS\s+([0-9]+:[0-9A-Za-z.]+)\s*</a>', re.I
)
_TITLE_HEAD = re.compile(r">RS\s+(\d+)</a>.*?>TITLE\s+(\d+)\.\s*([^<]*)</a>", re.I | re.S)
_SECTION_URL = re.compile(r"(?:^|[?&])d=(\d+)", re.I)
_SECTION_LABEL = re.compile(
    r'<span id="LabelName"[^>]*>\s*RS\s+([0-9]+:[0-9A-Za-z.]+)\s*</span>', re.I
)
_SECTION_DOC = re.compile(r'<span id="LabelDocument"[^>]*>', re.I)
_SPAN = re.compile(r"<(/?)span\b[^>]*>", re.I)
_LINE_END = re.compile(r"<br\s*/?>|</p>|</div>|</tr>", re.I)
# The section's own heading, "§1061. Abortion; prohibition". A chapter's first section opens with
# the chapter's caption, which is not the section's name.
_OWN_HEAD = re.compile(r"^§+\s*[0-9:A-Za-z.]+")
_CAPTION = re.compile(r"^(?:SUB)?(?:TITLE|CHAPTER|PART)\b", re.I)
_HISTORY = re.compile(
    r"^(?:(?:Added|Amended|Redesignated|Enacted|Renumbered)\b.{0,60}?\b)?Acts\s+\d{4}\b", re.I
)
_NOTE = re.compile(r"^(?:\*+\s*)?NOTE:", re.I)

# The forms a Louisiana Revised Statutes cite takes in bill text and in the code.
_SECTION_NUM = r"\d+:\d+(?:\.\d+)?[A-Za-z]?"
_CITE = re.compile(rf"\bLa\.?\s*R\.?\s*S\.?\s*({_SECTION_NUM})\b", re.I)
_BARE = re.compile(rf"\bR\.?\s*S\.?\s*({_SECTION_NUM})\b", re.I)
_OF_TITLE = re.compile(
    r"\bsection\s+(\d+(?:\.\d+)?[A-Za-z]?)\s+of\s+Title\s+(\d+)\s+of\s+the\s+"
    r"Louisiana\s+Revised\s+Statutes\b",
    re.I,
)


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


def cite_for(number: str) -> str:
    return f"La. R.S. {number}"


def title_cite(title: str) -> str:
    return f"La. R.S. tit. {title}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(p) for p in re.split(r"[.:-]", number))


def _document(page: str) -> str | None:
    """What the document span holds, up to its own end tag. Most pages wrap every paragraph in
    spans of its own, so the first end tag is not the document's (K-1191)."""
    start = _SECTION_DOC.search(page)
    if start is None:
        return None
    depth = 1
    for tag in _SPAN.finditer(page, start.end()):
        depth += -1 if tag.group(1) else 1
        if depth == 0:
            return page[start.end() : tag.start()]
    return page[start.end() :]


def _paragraphs(fragment: str) -> list[str]:
    """Each paragraph on one line: a line break in the page's source is only a space."""
    return [line for part in _LINE_END.split(fragment) if (line := _clean(part))]


class LouisianaStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:la/government"
    abbr = "la"
    name = "Louisiana Revised Statutes"
    short = "La. R.S."
    prefixes = ("La. R.S.", "R.S.")
    time_zone = "America/Chicago"
    home_url = f"{ROOT}/legis/Laws_Toc.aspx?folder=75&level=Parent"
    source = "la-statutes"
    hosts = ("legis.la.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        """Each title's section list and each section's printable page."""
        raw = client.get(INDEX)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no Revised Statutes index at {INDEX}")
        payload = getattr(raw, "payload", raw)
        index = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)
        titles = sorted(
            ((int(number), _clean(name)) for number, name in _TITLE_ROW.findall(index)),
            key=lambda item: item[0],
        )
        if not titles:
            raise RuntimeError(f"no titles under {INDEX}")

        units: list[FetchUnit] = []
        for position, (title, _name) in enumerate(titles):
            folder = FIRST_TITLE_FOLDER + position
            toc_url = f"{ROOT}/legis/Laws_Toc.aspx?folder={folder}&level=Parent"
            page = client.get(toc_url)  # type: ignore[attr-defined]
            if page is None:
                continue
            body = getattr(page, "payload", page)
            text = body.decode("utf-8", "replace") if isinstance(body, bytes) else str(body)
            units.append(
                FetchUnit(
                    url=toc_url,
                    kind="title",
                    group=title_cite(str(title)),
                    sort=title,
                )
            )
            seen: set[str] = set()
            for link in _SECTION_LINK.finditer(text):
                doc, cite = link.groups()
                if cite in seen:
                    continue
                seen.add(cite)
                units.append(
                    FetchUnit(
                        url=f"{ROOT}/legis/LawPrint.aspx?d={doc}",
                        kind="section",
                        group=cite_for(cite),
                        sort=int(re.match(r"\d+", cite).group(0)),  # type: ignore[union-attr]
                    )
                )
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind == "title":
            return self._parse_title(unit, payload)
        if unit.kind == "section":
            return self._parse_section(unit, payload)
        raise ValueError(f"{unit.kind}: unknown unit")

    def _parse_title(self, unit: FetchUnit, payload: bytes) -> Parsed:
        folder = _TITLE_URL.search(urlsplit(unit.url).query)
        if folder is None:
            return Parsed()
        page = payload.decode("utf-8", "replace")
        match = _TITLE_HEAD.search(page)
        if match is not None:
            title = match.group(1)
            heading = match.group(3).strip(" .") or None
        else:
            return Parsed()
        return Parsed(
            nodes=[
                StateNode(
                    level="title",
                    cite=title_cite(title),
                    parent_cite=None,
                    sort_key=_sort_key(title),
                    heading=heading,
                    official_url=unit.url,
                    depth=0,
                )
            ]
        )

    def _parse_section(self, unit: FetchUnit, payload: bytes) -> Parsed:
        doc = _SECTION_URL.search(urlsplit(unit.url).query)
        if doc is None:
            return Parsed()
        page = payload.decode("utf-8", "replace")
        label = _SECTION_LABEL.search(page)
        if label is None:
            return Parsed()
        number = label.group(1)
        document = _document(page)
        if document is None:
            return Parsed()
        paragraphs = _paragraphs(document)
        if not paragraphs:
            return Parsed()
        own = next((i for i, line in enumerate(paragraphs) if _OWN_HEAD.match(line)), 0)
        if own and _CAPTION.match(paragraphs[0]):
            del paragraphs[:own]
        first = paragraphs.pop(0)
        heading = re.sub(r"^§+\s*[0-9:A-Za-z.]+\s*", "", first).strip(" .;:") or first
        # The code's own notes follow the source line: "NOTE: See Acts 2022, No. 545, ...".
        source = next((i for i, line in enumerate(paragraphs) if _HISTORY.match(line)), None)
        history = notes = None
        if source is not None and all(_NOTE.match(line) for line in paragraphs[source + 1 :]):
            history = paragraphs[source]
            notes = "\n".join(paragraphs[source + 1 :]) or None
            del paragraphs[source:]
        title = number.split(":", 1)[0]
        cite = cite_for(number)
        return Parsed(
            nodes=[
                StateNode(
                    level="section",
                    cite=cite,
                    parent_cite=title_cite(title),
                    sort_key=_sort_key(number),
                    heading=heading,
                    official_url=f"{ROOT}/legis/Law.aspx?d={doc.group(1)}",
                    depth=1,
                )
            ],
            sections=[
                Section(
                    cite=cite,
                    title=heading,
                    body="\n".join(paragraphs),
                    history=history,
                    notes=notes,
                )
            ],
        )

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_CITE, _BARE):
            for match in pattern.finditer(text):
                found.add(cite_for(match.group(1)))
        for match in _OF_TITLE.finditer(text):
            found.add(cite_for(f"{match.group(2)}:{match.group(1)}"))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        return cite.removeprefix("La. R.S. ").removeprefix("La. R.S. tit. ")


CODE = LouisianaStatutes()
