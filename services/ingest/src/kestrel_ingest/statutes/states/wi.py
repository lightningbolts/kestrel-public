"""The Wisconsin Statutes from the Legislative Reference Bureau (K-658).

`docs.legis.wisconsin.gov/document/statutes/toc` lists every chapter with its title and one PDF
per chapter. The chapter PDF is the cheapest official free bulk form: one request carries the
whole chapter, the running head prints the publication date ("Published 12-4-26"), and the TOC
date is the change marker, so an unchanged edition costs one request. The PDF also carries the
publisher's annotations (case notes) after each section's ``History:`` line; only the statute
text before that line is stored.

The cite is ``Wis. Stat. § 35.18``; a chapter is ``Wis. Stat. ch. 35``. robots.txt allows the
statutes pages (it disallows only frames, feeds, and search), and the published code is public
law.
"""

from __future__ import annotations

import io
import re
from urllib.parse import quote, urlsplit

from pypdf import PdfReader

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://docs.legis.wisconsin.gov"
TOC = f"{ROOT}/document/statutes/toc"
OFFICIAL = f"{ROOT}/document/statutes"
DOCUMENT = f"{OFFICIAL}/"

_CHAPTER_LINK = re.compile(
    r'<a[^>]+href="/document/statutes/ch\.%20(\d+[A-Za-z]?)[^"]*"[^>]*>([^<]+)</a>',
    re.I,
)
_PUBLISHED = re.compile(r"Published\s+(\d{1,2})-(\d{1,2})-(\d{2,4})", re.I)
_CHAPTER_HEAD = re.compile(r"(?m)^CHAPTER\s+(\d+[A-Za-z]?)\s*\n([^\n]+)")
_SECTION = re.compile(r"(?m)^\s*(\d+\.\d+[A-Za-z]*)\s+([A-Z][^\n]*)$")

_NUMBER = r"\d+\.\d+[A-Za-z]*"
_CITE = re.compile(rf"\bWis\.\s*Stat\.\s*§{{1,2}}\s*({_NUMBER})\b", re.I)
_SECTION_CITE = re.compile(rf"\bs{{1,2}}\.\s*({_NUMBER})\b", re.I)
_OF_STATUTES = re.compile(
    rf"\b(?:section|sections)\s+({_NUMBER})\s+of\s+the\s+Wisconsin\s+Statutes\b", re.I
)
_CHAPTER_CITE = re.compile(r"\bWis\.\s*Stat\.\s*ch(?:apter)?\.?\s+(\d+[A-Za-z]?)\b", re.I)
# Wisconsin bills name a statute section as "807.14 of the statutes is amended" and list the
# sections an act touches in its header ("AN ACT to amend 885.37 (1), 885.38 (3) (a)"). Both
# forms leave out "Wis. Stat." and "s." (K-668).
_OF_STATUTES_BARE = re.compile(
    rf"\b({_NUMBER})(?:\s*\([0-9A-Za-z]+\))*\s+of\s+the\s+statutes\b", re.I
)
_AN_ACT = re.compile(r"\bAN\s+ACT\b", re.I)
_ACT_TO = re.compile(r"\bto\s+(?:amend|repeal|renumber|create)\b", re.I)

_HEADER = re.compile(r"^[A-Z][A-Z0-9 ,.&'’()/-]* \d+\.\d+[A-Za-z]*  Updated .*$")
_NUMBER_HEADER = re.compile(r"^\d+\s+\d+\.\d+[A-Za-z]*\s+[A-Z].*$")
_FOOTER = re.compile(
    r"^(Updated 20\d\d-\d\d Wis\. Stats\."
    r"|20\d\d-\d\d Wisconsin Statutes updated through"
    r"|after December \d+, \d{4}, are designated by NOTES\."
    r"|.*Published and certified under s\. 35\.18.*)",
    re.I,
)
_UPPER = re.compile(r"^[A-Z0-9 ,.&'’()/-]+$")


def cite_for(number: str) -> str:
    return f"Wis. Stat. § {number}"


def chapter_cite(number: str) -> str:
    return f"Wis. Stat. ch. {number}"


def _sort_key(number: str) -> str:
    """Chapter first, then the section's decimal digits padded on the right.

    ``35.001`` and ``35.01`` are different sections; padding the digits on the right keeps their
    order (001000 before 010000) instead of collapsing both to the integer 1.
    """
    chapter, dot, section = number.partition(".")
    key = f"{int(chapter):04d}" if chapter.isdigit() else chapter
    if not dot:
        return key
    digits = re.match(r"\d+", section)
    if digits is None:
        return f"{key}.{section}"
    value = digits.group(0)
    return f"{key}.{value.ljust(6, '0')}{section[len(value) :]}"


class WisconsinStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:wi/government"
    abbr = "wi"
    name = "Wisconsin Statutes"
    short = "Wis. Stat."
    prefixes = ("Wis. Stat.", "Wisconsin Statutes")
    time_zone = "America/Chicago"
    home_url = f"{ROOT}/statutes/"
    source = "wi-stats"
    hosts = ("docs.legis.wisconsin.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        """One PDF per chapter, stamped with the edition's publication date."""
        raw = client.get(TOC)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no table of contents at {TOC}")
        page = _payload(raw)
        stamp = None
        published = _PUBLISHED.search(page)
        if published is not None:
            stamp = _iso_date(published.group(1), published.group(2), published.group(3))
        units: list[FetchUnit] = []
        seen: set[str] = set()
        for number, _label in _CHAPTER_LINK.findall(page):
            if number in seen:
                continue
            seen.add(number)
            units.append(
                FetchUnit(
                    url=f"{ROOT}/document/statutes/ch.%20{quote(number)}.pdf",
                    kind="chapter",
                    stamp=stamp,
                    group=chapter_cite(number),
                    sort=int(re.match(r"\d+", number).group(0)),  # type: ignore[union-attr]
                )
            )
        if not units:
            raise RuntimeError(f"no chapters on {TOC}")
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind != "chapter":
            raise ValueError(f"{unit.kind}: unknown unit")
        number = _chapter_from_url(unit.url)
        if number is None:
            return Parsed()
        text = _pdf_text(payload)
        nodes, sections = _parse_chapter(text, number, unit.url)
        if not sections:
            return Parsed()
        return Parsed(nodes=nodes, sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_CITE, _SECTION_CITE, _OF_STATUTES, _OF_STATUTES_BARE):
            for match in pattern.finditer(text):
                found.add(cite_for(match.group(1)))
        for match in _CHAPTER_CITE.finditer(text):
            found.add(chapter_cite(match.group(1)))
        for act in _AN_ACT.finditer(text):
            tail = text[act.end() : act.end() + 1500]
            for verb in _ACT_TO.finditer(tail):
                stop = tail.find(";", verb.end())
                clause = tail[verb.end() :] if stop == -1 else tail[verb.end() : stop]
                found.update(cite_for(number) for number in re.findall(_NUMBER, clause))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        return cite.removeprefix("Wis. Stat. ch. ").removeprefix("Wis. Stat. § ")


def _payload(raw: object) -> str:
    payload = getattr(raw, "payload", raw)
    return payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)


def _pdf_text(payload: bytes) -> str:
    reader = PdfReader(io.BytesIO(payload))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def _iso_date(month: str, day: str, year: str) -> str:
    if len(year) == 2:
        year = ("20" if int(year) < 70 else "19") + year
    return f"{int(year):04d}-{int(month):02d}-{int(day):02d}"


def _chapter_from_url(url: str) -> str | None:
    path = urlsplit(url).path
    match = re.search(r"/statutes/ch\.%20(\d+[A-Za-z]?)", path, re.I)
    return match.group(1) if match else None


def _parse_chapter(text: str, number: str, url: str) -> tuple[list[StateNode], list[Section]]:
    matches = list(_SECTION.finditer(text))
    if not matches:
        return [], []
    # The table of contents repeats every section before the text begins. The first cite's
    # second appearance is the start of the chapter's text.
    first = matches[0]
    body_start = next(
        (m.start() for m in matches[1:] if m.group(1) == first.group(1)), first.start()
    )
    toc_heading: dict[str, str] = {}
    for match in matches:
        if match.start() >= body_start:
            break
        toc_heading.setdefault(match.group(1), _caption(match.group(2)))

    body_matches = [m for m in matches if m.start() >= body_start]
    if not body_matches:
        body_matches = matches
    body_matches.sort(key=lambda m: m.start())
    nodes: list[StateNode] = []
    sections: list[Section] = []
    chapter_heading = _chapter_heading(text)
    nodes.append(
        StateNode(
            level="chapter",
            cite=chapter_cite(number),
            parent_cite=None,
            sort_key=_sort_key(number),
            heading=chapter_heading,
            official_url=f"{OFFICIAL}/ch.%20{number}",
            depth=0,
        )
    )
    for index, match in enumerate(body_matches):
        cite_number = match.group(1)
        if not cite_number.startswith(number + "."):
            continue
        end = body_matches[index + 1].start() if index + 1 < len(body_matches) else len(text)
        block = text[match.start() : end]
        heading = toc_heading.get(cite_number) or _caption(match.group(2))
        body = _block_body(block, cite_number, heading)
        if not body:
            continue
        cite = cite_for(cite_number)
        nodes.append(
            StateNode(
                level="section",
                cite=cite,
                parent_cite=chapter_cite(number),
                sort_key=_sort_key(cite_number),
                heading=heading,
                official_url=f"{DOCUMENT}{cite_number}",
                depth=1,
            )
        )
        sections.append(Section(cite=cite, title=heading, body=body, history=None, notes=None))
    if not sections:
        return [], []
    return nodes, sections


def _chapter_heading(text: str) -> str | None:
    match = _CHAPTER_HEAD.search(text)
    if match is None:
        return None
    heading = " ".join(match.group(2).split()).strip(" .;:")
    return heading or None


def _caption(text: str) -> str:
    value = " ".join(text.split()).strip()
    value = re.sub(r"\s+\.\s*$", ".", value)
    return value.rstrip(" .;:")


def _block_body(block: str, number: str, heading: str) -> str:
    text = re.sub(rf"^\s*{re.escape(number)}\s*", "", block)
    folded = " ".join(text.split())
    target = " ".join(heading.split())
    if target and folded.lower().startswith(target.lower()):
        pattern = r"\s*".join(re.escape(word) for word in target.split())
        found = re.search(pattern, text, re.I | re.S)
        if found is not None:
            text = text[found.end() :]
    text = re.split(r"(?m)^History:", text, maxsplit=1)[0]
    lines: list[str] = []
    for line in text.splitlines():
        stripped = " ".join(line.split())
        if not stripped:
            continue
        if _HEADER.match(stripped) or _NUMBER_HEADER.match(stripped) or _FOOTER.match(stripped):
            continue
        if _UPPER.match(stripped) and not stripped.endswith(".") and len(stripped) < 100:
            continue
        if stripped.startswith("Cross Reference:") or stripped.startswith("Note:"):
            break
        if lines and lines[-1].endswith("-"):
            lines[-1] = lines[-1][:-1] + stripped
        else:
            lines.append(stripped)
    return " ".join(lines).strip(" .;:-")


CODE = WisconsinStatutes()
