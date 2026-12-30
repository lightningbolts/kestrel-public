"""The Oregon Revised Statutes from the Legislature's own site (K-654, decision 0664).

`oregonlegislature.gov/bills_laws/ors/` is a SharePoint folder holding one HTML file per ORS
chapter (`ors001.html`, `ors659A.html`, ...). Each file carries the chapter's whole text, so a
full read is about 689 chapter requests, not one request per section. The folder's listing view
(`Forms/AllItems.aspx`) pages through every file and shows its modified time, which is the
chapter's change marker. Its robots.txt answers 404, so the read is allowed by RFC 9309; there is
no terms page, and the compiled statute text is public law.

The code's cite is `ORS 659A.030`; a chapter is `ORS 659A`. Only the section text is kept, not the
notes or tables the page carries.
"""

from __future__ import annotations

import html
import re
from urllib.parse import urljoin, urlsplit

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://www.oregonlegislature.gov"
LISTING = f"{ROOT}/bills_laws/ors/Forms/AllItems.aspx"
OFFICIAL = f"{ROOT}/bills_laws/ors/"

_ROW = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.I | re.S)
_FILE = re.compile(r'href="(/bills_laws/ors/(ors[0-9A-Za-z]+)\.html)"', re.I)
_DATE = re.compile(r"<nobr>\s*([^<]+?)\s*</nobr>", re.I)
_NEXT = re.compile(r'RefreshPageTo\(event,\s*"([^"]+)"\)', re.I)
_FIRST_ROW = re.compile(r"[?&]PageFirstRow=(\d+)")

# The forms an Oregon Revised Statutes cite takes in bill text and in the code itself.
_CITE = re.compile(r"\bORS\s+(\d+[A-Z]?\.\d{3})\b", re.I)
_OF_CODE = re.compile(
    r"\bsections?\s+(\d+[A-Z]?\.\d{3})\s+of\s+the\s+Oregon\s+Revised\s+Statutes\b", re.I
)
_NAMED = re.compile(
    r"\bOregon\s+Revised\s+Statutes\s*,?\s*(?:section\s+)?(\d+[A-Z]?\.\d{3})\b", re.I
)

_TAG = re.compile(r"<[^>]+>")
_PARA = re.compile(r"<p\b[^>]*>(.*?)</p>", re.I | re.S)
_SECTION = re.compile(r"^(\d+[A-Z]?\.\d{3})\s+(?=[A-Z0-9\u201c\"'])(\S.*)$")
_NOTE = re.compile(r"^(?:Notes?|History|Annotations?)\b\s*[:.]", re.I)
_HEADING_END = re.compile(r"\.\s+(?=[A-Z0-9(\"\u201c])")
_ALLCAPS = re.compile(r"[A-Z][A-Z0-9 ,;:'&()\-./]{0,90}")
_SUBSERIES = re.compile(r"^\([A-Z][^()]{0,80}\)$")
_CHAPTER = re.compile(r"^Chapter\s+([0-9A-Za-z]+)\s*[\u2014\u2013-]\s*(.+)$")


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).replace("\xa0", " ").split())


def cite_for(number: str) -> str:
    return f"ORS {number}"


def _number(value: str) -> str:
    """`001` and `079A` are the folder's padded names; the cite is `1` and `79A`."""
    return re.sub(r"^0+(?=\d)", "", value)


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(p) for p in number.split("."))


class OregonRevisedStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:or/government"
    abbr = "or"
    name = "Oregon Revised Statutes"
    short = "ORS"
    prefixes = ("ORS", "Oregon Revised Statutes")
    time_zone = "America/Los_Angeles"
    home_url = OFFICIAL
    source = "or-ors"
    hosts = ("www.oregonlegislature.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        """Every chapter the folder lists, each with the folder's modified time as its stamp."""
        found: dict[str, FetchUnit] = {}
        url: str | None = LISTING
        seen: set[str] = set()
        while url and url not in seen:
            seen.add(url)
            raw = client.get(url)  # type: ignore[attr-defined]
            if raw is None:
                raise RuntimeError(f"no ORS listing at {url}")
            payload = getattr(raw, "payload", raw)
            text = html.unescape(
                payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)
            )
            for row in _ROW.findall(text):
                match = _FILE.search(row)
                if match is None:
                    continue
                number = _number(match.group(2).removeprefix("ors"))
                stamp = _DATE.search(row)
                href = match.group(1)
                found[href] = FetchUnit(
                    url=urljoin(ROOT, href),
                    kind="chapter",
                    stamp=stamp.group(1) if stamp else None,
                    group=cite_for(number),
                    sort=int(re.match(r"\d+", number).group(0)),  # type: ignore[union-attr]
                )
            first = _FIRST_ROW.search(urlsplit(url).query)
            current = int(first.group(1)) if first else 1
            url = self._next_page(text, current)
        if not found:
            raise RuntimeError(f"no ORS chapters on {LISTING}")
        return sorted(found.values(), key=lambda unit: unit.group or "")

    @staticmethod
    def _next_page(text: str, current: int) -> str | None:
        best: tuple[int, str] | None = None
        for match in _NEXT.finditer(text):
            href = html.unescape(match.group(1)).replace("&amp;", "&")
            row = _FIRST_ROW.search(href)
            if row is None:
                continue
            first = int(row.group(1))
            if first > current and (best is None or first < best[0]):
                best = (first, href)
        return urljoin(ROOT, best[1]) if best else None

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind != "chapter":
            raise ValueError(f"{unit.kind}: unknown unit")
        page = payload.decode("windows-1252", "replace")
        paragraphs = [_clean(part) for part in _PARA.findall(page)]
        number = re.search(r"ors([0-9A-Za-z]+)\.html", urlsplit(unit.url).path)
        if number is None:
            return Parsed()
        chapter = _number(number.group(1))
        chapter_cite = cite_for(chapter)
        heading = None
        for text in paragraphs:
            match = _CHAPTER.match(text)
            if match and match.group(1).upper() == chapter.upper():
                heading = match.group(2).strip()
                break

        nodes = [
            StateNode(
                level="chapter",
                cite=chapter_cite,
                parent_cite=None,
                sort_key=_sort_key(chapter),
                heading=heading,
                official_url=unit.url,
                depth=0,
            )
        ]
        sections: dict[str, tuple[str, str]] = {}
        sections_out: list[Section] = []
        current: tuple[str, str] | None = None
        body: list[str] = []
        for text in paragraphs:
            if not text:
                continue
            if _NOTE.match(text):
                if current is not None:
                    self._keep(sections, current, body)
                current, body = None, []
                continue
            match = _SECTION.match(text)
            if match:
                if current is not None:
                    self._keep(sections, current, body)
                section_heading, first = self._split_heading(match.group(2))
                current = (match.group(1), section_heading)
                body = [first] if first else []
            elif (
                current is not None and not _ALLCAPS.fullmatch(text) and not _SUBSERIES.match(text)
            ):
                body.append(text)
        if current is not None:
            self._keep(sections, current, body)

        for section_number, (section_heading, text) in sections.items():
            if not text:
                continue
            cite = cite_for(section_number)
            nodes.append(
                StateNode(
                    level="section",
                    cite=cite,
                    parent_cite=chapter_cite,
                    sort_key=_sort_key(section_number),
                    heading=section_heading,
                    official_url=f"{unit.url}#{section_number}",
                    depth=1,
                )
            )
            sections_out.append(
                Section(cite=cite, title=section_heading, body=text, history=None, notes=None)
            )
        return Parsed(nodes=nodes, sections=sections_out)

    @staticmethod
    def _split_heading(text: str) -> tuple[str, str]:
        match = _HEADING_END.search(text)
        if match is None:
            return text.strip(), ""
        return text[: match.start() + 1].strip(), text[match.end() :].strip()

    @staticmethod
    def _keep(
        sections: dict[str, tuple[str, str]], current: tuple[str, str], body: list[str]
    ) -> None:
        text = "\n".join(part for part in body if part).strip()
        number, heading = current
        if number in sections and not text:
            return
        sections[number] = (heading, text)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_CITE, _OF_CODE, _NAMED):
            for match in pattern.finditer(text):
                found.add(cite_for(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        return cite.removeprefix("ORS ")


CODE = OregonRevisedStatutes()
