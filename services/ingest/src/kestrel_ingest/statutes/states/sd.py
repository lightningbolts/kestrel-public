"""The South Dakota Codified Laws from the Legislature's site (K-660).

`sdlegislature.gov` serves the code as a Vue app, but its own API returns one whole title as a
single HTML page: `/api/Statutes/<title>.html?all=true` (UTF-16) carries every chapter and section
of that title. `/api/Statutes/Title` lists the 71 titles and
`/api/Statutes/LastStatuesEffectiveDate` is the code's own currency date, used as the unit stamp so
an unchanged title is not read again. The site's robots.txt allows the API and the sitemaps; the
statute text is public law. Only the statute text is kept, not headnotes or source notes.

The cite is `S.D. Codified Laws § 20-13-10`; a chapter is `S.D. Codified Laws ch. 20-13` and a
title is `S.D. Codified Laws tit. 20`. Bill text writes it as `SDCL 20-13-10`.
"""

from __future__ import annotations

import html
import json
import re

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://sdlegislature.gov"
TITLES = f"{ROOT}/api/Statutes/Title"
LAST = f"{ROOT}/api/Statutes/LastStatuesEffectiveDate"
TITLE_HTML = f"{ROOT}/api/Statutes/{{title}}.html?all=true"
OFFICIAL = ROOT

_TAG = re.compile(r"<[^>]+>")
_TITLE = re.compile(
    r"<title>\s*SDLRC\s*-\s*Codified Law\s+(\d+[A-Z]?)\s*-\s*(.*?)</title>", re.I | re.S
)
_CHAPTER = re.compile(r'og:title"\s+content="SD\s+(\d+[A-Z]?-\d+[A-Z]?)\s*-\s*([^"]+)"', re.I)
_SECTION = re.compile(r'Statute=([0-9A-Za-z.\-]+)"><span[^>]*SENU[^>]*>([^<]+)</span>')
_NUMBER = re.compile(r"^\d+[A-Za-z]?-\d+[A-Za-z]?-\d+[A-Za-z]?(?:\.[0-9A-Za-z]+)*$")
_CHAPTER_OF = re.compile(r"^(\d+[A-Za-z]?-\d+[A-Za-z]?)")
_NOTE = re.compile(
    r"^(?:Source|Cross\s+Reference|Law\s+Implemented|Editor'?s?\s+Note|Note)\s*:", re.I
)

# Bill text writes "SDCL 20-13-10", "S.D. Codified Laws § 20-13-10", a bare "§ 13-10-12 be
# AMENDED", a bare "§§ 34-35-20, 41-20A-8, ...", or "added to chapter 34-35". The bill's own
# "Section 1." has no three-part code number, so it never matches.
_SECTION_NUM = r"\d+[A-Za-z]?-\d+[A-Za-z]?-\d+[A-Za-z]?(?:\.[0-9A-Za-z]+)*"
_LIST = rf"(?>{_SECTION_NUM}(?:\s*(?:,\s*and|,|and|through|to|&)\s*{_SECTION_NUM})*)"
_CITE_NUMBER = re.compile(_SECTION_NUM)
_BARE = re.compile(rf"§{{1,2}}\s*({_SECTION_NUM})\b")
_BARE_LIST = re.compile(rf"§{{1,2}}\s*{_LIST}")
_SECTION_WORD = re.compile(rf"\b(?:Section|Sections|Sec\.?)\s+({_SECTION_NUM})\b", re.I)
_BILL_CHAPTER = re.compile(r"\bchapter\s+(\d+[A-Za-z]?-\d+[A-Za-z]?)\b", re.I)
_SDCL = re.compile(rf"\bSDCL\s*(?:§{{1,2}}\s*)?({_SECTION_NUM})\b")
_OF_CODE = re.compile(rf"\bS\.\s*D\.\s*Codified\s+Laws\s*(?:§{{1,2}}\s*)?({_SECTION_NUM})\b", re.I)
_OF_LAWS = re.compile(
    rf"\b(?:section|sections|secs?\.?)\s+({_SECTION_NUM})\s+of\s+the\s+"
    r"South\s+Dakota\s+Codified\s+Laws\b",
    re.I,
)


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


def cite_for_section(number: str) -> str:
    return f"S.D. Codified Laws § {number}"


def cite_for_chapter(number: str) -> str:
    return f"S.D. Codified Laws ch. {number}"


def cite_for_title(number: str) -> str:
    return f"S.D. Codified Laws tit. {number}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(part) for part in number.split("-"))


def _title_sort(title: str, number: str) -> str:
    return f"{_pad(title)}.{_sort_key(number.removeprefix(title + '-'))}"


def _decode(payload: bytes) -> str:
    """The API sends UTF-16 with no reliable charset label; accept UTF-8 too."""
    if payload[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return payload.decode("utf-16", "replace")
    if len(payload) > 2 and payload[1:2] == b"\x00":
        return payload.decode("utf-16-le", "replace")
    return payload.decode("utf-8", "replace")


class SouthDakotaCode:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:sd/government"
    abbr = "sd"
    name = "South Dakota Codified Laws"
    short = "S.D. Codified Laws"
    prefixes = ("S.D. Codified Laws", "SDCL")
    time_zone = "America/Chicago"
    home_url = f"{ROOT}/Statutes"
    source = "sd-codified-laws"
    hosts = ("sdlegislature.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        """One page per title, stamped by the code's own last effective date."""
        titles = _json(client.get(TITLES), "title list")  # type: ignore[attr-defined]
        last = _json(client.get(LAST), "last effective date")  # type: ignore[attr-defined]
        if not isinstance(titles, list) or not titles:
            raise RuntimeError(f"no titles at {TITLES}")
        stamp = str(last).strip().strip('"') or None
        units: list[FetchUnit] = []
        for item in titles:
            number = str(item.get("Statute", "")).strip()
            if not re.fullmatch(r"\d+[A-Z]?", number):
                continue
            units.append(
                FetchUnit(
                    url=TITLE_HTML.format(title=number),
                    kind="title",
                    group=cite_for_title(number),
                    sort=int(re.match(r"\d+", number).group(0)),  # type: ignore[union-attr]
                    stamp=stamp,
                )
            )
        if not units:
            raise RuntimeError(f"no titles at {TITLES}")
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind != "title":
            raise ValueError(f"{unit.kind}: unknown unit")
        text = _decode(payload)
        title_match = _TITLE.search(text)
        if title_match is None:
            raise ValueError(f"no title heading at {unit.url}")
        title_number = title_match.group(1)
        title_cite = cite_for_title(title_number)
        nodes: list[StateNode] = [
            StateNode(
                level="title",
                cite=title_cite,
                parent_cite=None,
                sort_key=_pad(title_number),
                heading=_clean(title_match.group(2)) or None,
                official_url=f"{ROOT}/Statutes/{title_number}",
                depth=0,
            )
        ]

        chapters: dict[str, str] = {}
        for match in _CHAPTER.finditer(text):
            number = match.group(1)
            chapters.setdefault(number, _clean(match.group(2)))
        for number, heading in sorted(chapters.items(), key=lambda item: _sort_key(item[0])):
            nodes.append(
                StateNode(
                    level="chapter",
                    cite=cite_for_chapter(number),
                    parent_cite=title_cite,
                    sort_key=_title_sort(title_number, number),
                    heading=heading or None,
                    official_url=f"{ROOT}/Statutes/{number}",
                    depth=1,
                )
            )

        sections: list[Section] = []
        starts = [
            match
            for match in _SECTION.finditer(text)
            if match.group(1) == match.group(2) and _NUMBER.match(match.group(1))
        ]
        for match in starts:
            # Each section is its own embedded HTML document, so the next section's <style>
            # block is not part of this section's text: stop at the next document start.
            end = text.lower().find("<html", match.end())
            if end < 0:
                end = len(text)
            number = match.group(1)
            chapter_match = _CHAPTER_OF.match(number)
            if chapter_match is None:
                continue
            parent = cite_for_chapter(chapter_match.group(1))
            paragraph_start = text.rfind("<p", 0, match.start())
            paragraph_end = text.find("</p>", match.end())
            if paragraph_start < 0 or paragraph_end < 0:
                continue
            caption = _clean(text[paragraph_start:paragraph_end])
            section_heading = (
                re.sub(rf"^{re.escape(number)}\.?\s*", "", caption).strip(" .—-") or None
            )
            paragraphs = [
                _clean(part)
                for part in re.split(
                    r"</p\s*>|<br\s*/?>", text[paragraph_end + 4 : end], flags=re.I
                )
                if _clean(part) and not _NOTE.match(_clean(part))
            ]
            if not paragraphs:
                continue
            cite = cite_for_section(number)
            nodes.append(
                StateNode(
                    level="section",
                    cite=cite,
                    parent_cite=parent,
                    sort_key=_title_sort(title_number, number),
                    heading=section_heading,
                    official_url=f"{ROOT}/Statutes/Codified_Laws/{number}",
                    depth=2,
                )
            )
            sections.append(
                Section(
                    cite=cite,
                    title=section_heading or number,
                    body="\n".join(paragraphs),
                    history=None,
                    notes=None,
                )
            )
        return Parsed(nodes=nodes, sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_SDCL, _OF_CODE, _OF_LAWS, _BARE, _SECTION_WORD):
            for match in pattern.finditer(text):
                found.add(cite_for_section(match.group(1)))
        for match in _BARE_LIST.finditer(text):
            found.update(
                cite_for_section(number) for number in _CITE_NUMBER.findall(match.group(0))
            )
        for match in _BILL_CHAPTER.finditer(text):
            found.add(cite_for_chapter(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        for prefix in (
            "S.D. Codified Laws § ",
            "S.D. Codified Laws ch. ",
            "S.D. Codified Laws tit. ",
        ):
            if cite.startswith(prefix):
                return cite.removeprefix(prefix)
        return cite


def _json(raw: object, what: str) -> object:
    if raw is None:
        raise RuntimeError(f"no {what}")
    payload = getattr(raw, "payload", raw)
    if not isinstance(payload, (str, bytes, bytearray)):
        raise ValueError(f"not a {what}: payload is not text")
    try:
        return json.loads(payload)
    except (ValueError, TypeError) as err:
        raise ValueError(f"not a {what}: {err}") from err


CODE = SouthDakotaCode()
