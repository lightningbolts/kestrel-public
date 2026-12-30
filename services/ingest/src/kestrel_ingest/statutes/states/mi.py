"""The Michigan Compiled Laws from the Legislature's XML directory (K-653, decision 0663).

The survey looked for chapter-range pages, but the Legislature publishes each chapter as a
machine-readable XML file under `legislature.mi.gov/documents/mcl/`, and its directory listing
gives every file's date and size. One request reads the listing; each chapter file is a unit
stamped with its own file date, so an unchanged chapter is skipped next run. The Legislature's
Automated Data Collection Policy permits this at one request per second.

The cite is `Mich. Comp. Laws § 37.2202`; a chapter is `Mich. Comp. Laws ch. 37`. Section text
comes from the XML's `BodyText`; history and editor's notes are dropped.
"""

from __future__ import annotations

import html
import re
from urllib.parse import quote

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://legislature.mi.gov"
LISTING = f"{ROOT}/documents/mcl/"

_ROW = re.compile(
    r"(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d{2})\s*(AM|PM)\s+\d+\s+"
    r'<A HREF="([^"]+)">([^<]+\.xml)</A>',
    re.I,
)
_CHAPTER_FILE = re.compile(r"Chapter\s+([0-9A-Za-z.]+)\.xml$", re.I)
_TAG = re.compile(r"<[^>]+>")
_SEC_NUMBER = re.compile(r"^Sec\.\s*\d+[A-Za-z]?\.\s*", re.I)

# Forms a Michigan Compiled Laws cite takes in bill text and in the code.
_SECTION_NUM = r"\d+\.\d+[0-9A-Za-z]*"
_CODE = r"(?:Mich\.\s*Comp\.\s*Laws|Michigan\s+Compiled\s+Laws)"
_CITE = re.compile(rf"\b{_CODE}\s*,?\s*(?:§{{1,2}}|sections?|secs?\.?)\s*({_SECTION_NUM})\b", re.I)
_OF_CODE = re.compile(
    rf"\b(?:section|sections|secs?\.?)\s+({_SECTION_NUM})\s+of\s+(?:the\s+)?{_CODE}\b", re.I
)
_MCL = re.compile(rf"\bMCL\s*,?\s*(?:§{{1,2}})?\s*({_SECTION_NUM})\b", re.I)


def cite_for(number: str) -> str:
    """The canonical cite for a section or chapter number."""
    return f"Mich. Comp. Laws § {number}" if "." in number else f"Mich. Comp. Laws ch. {number}"


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


def _stamp(month: str, day: str, year: str, hour: str, minute: str, ampm: str) -> str:
    """The directory row's date and time as an ISO minute, the file's own marker."""
    clock = int(hour) % 12 + (12 if ampm.upper() == "PM" else 0)
    return f"{year}-{int(month):02d}-{int(day):02d}T{clock:02d}:{int(minute):02d}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(p) for p in number.split("."))


def _section_body(raw: str) -> str:
    raw = raw.replace("</P>", "\n").replace("</Paragraph>", "\n")
    text = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(text)
    return "\n".join(
        line
        for line in (_SEC_NUMBER.sub("", part.strip()).strip() for part in text.splitlines())
        if line
    )


class MichiganCompiledLaws:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:mi/government"
    abbr = "mi"
    name = "Michigan Compiled Laws"
    short = "Mich. Comp. Laws"
    prefixes = ("Mich. Comp. Laws", "MCL", "Michigan Compiled Laws")
    time_zone = "America/Detroit"
    home_url = f"{ROOT}/Laws/ChapterIndex"
    source = "mi-mcl"
    hosts = ("legislature.mi.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        """Each chapter XML in the directory, stamped with its file date."""
        raw = client.get(LISTING)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no directory listing at {LISTING}")
        payload = getattr(raw, "payload", raw)
        text = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)
        units: list[FetchUnit] = []
        for row in _ROW.finditer(text):
            month, day, year, hour, minute, ampm, href, name = row.groups()
            file = _CHAPTER_FILE.search(name)
            number = file.group(1) if file else None
            units.append(
                FetchUnit(
                    url=f"{ROOT}{href}",
                    kind="chapter",
                    stamp=_stamp(month, day, year, hour, minute, ampm),
                    group=cite_for(number) if number else "Mich. Comp. Laws",
                    sort=int(re.match(r"\d+", number).group(0)) if number else 0,  # type: ignore[union-attr]
                )
            )
        if not units:
            raise RuntimeError(f"no chapter files under {LISTING}")
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        from xml.etree import ElementTree

        try:
            root = ElementTree.fromstring(payload.decode("utf-16"))
        except (UnicodeError, ElementTree.ParseError) as err:
            raise ValueError(f"not an MCL chapter: {err}") from err
        name = (root.findtext("Name") or "").strip()
        file = _CHAPTER_FILE.search(unit.url.rsplit("/", 1)[-1].replace("%20", " "))
        number = file.group(1) if file else name
        if not number:
            return Parsed()
        chapter_cite = cite_for(number)
        official = f"{ROOT}/documents/mcl/Chapter%20{quote(number)}.xml"
        nodes: list[StateNode] = [
            StateNode(
                level="chapter",
                cite=chapter_cite,
                parent_cite=None,
                sort_key=_sort_key(number),
                heading=(root.findtext("Title") or "").strip() or None,
                official_url=official,
                depth=0,
            )
        ]
        sections: list[Section] = []
        for item in root.iter("MCLSectionInfo"):
            section_number = (item.findtext("MCLNumber") or "").strip()
            if not section_number:
                continue
            title = (item.findtext("CatchLine") or "").strip() or section_number
            body = _section_body(item.findtext("BodyText") or "")
            if not body:
                continue
            cite = cite_for(section_number)
            nodes.append(
                StateNode(
                    level="section",
                    cite=cite,
                    parent_cite=chapter_cite,
                    sort_key=_sort_key(section_number),
                    heading=title,
                    official_url=official,
                    depth=1,
                )
            )
            sections.append(
                Section(
                    cite=cite,
                    title=title,
                    body=body,
                    history=None,
                    notes=None,
                )
            )
        return Parsed(nodes=nodes, sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_CITE, _OF_CODE, _MCL):
            for match in pattern.finditer(text):
                found.add(cite_for(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        return cite.removeprefix("Mich. Comp. Laws § ").removeprefix("Mich. Comp. Laws ch. ")


CODE = MichiganCompiledLaws()
