"""The Minnesota Statutes from the Revisor's own site (K-659, decisions 0661 and 0669).

`revisor.mn.gov/statutes/` publishes the current statutes as one page per chapter. The table of
chapters is split into parts, and each part lists its chapters; a chapter's full text is
`/statutes/cite/<chapter>/full`, which carries the chapter heading and every section's text,
subdivision headings, and history. That is about 230 requests for the whole code, not one per
section.

The statutes are published once a year, and the index names the edition ("2026 Minnesota
Statutes"); that edition is the change marker every chapter unit carries, so a same-edition rerun
fetches only the index and the part pages. The cite is `Minn. Stat. § 363A.08`; a chapter is
`Minn. Stat. ch. 363A`. History is kept in its own field, and a note paragraph the page marks
`see_note` is dropped.
"""

from __future__ import annotations

import html
import re
from urllib.parse import urlsplit

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://www.revisor.mn.gov"
INDEX = f"{ROOT}/statutes/"
OFFICIAL = ROOT

_PART = re.compile(r'href="(https://www\.revisor\.mn\.gov/statutes/part/[^"]+)"', re.I)
_CHAPTER = re.compile(r'href="https://www\.revisor\.mn\.gov/statutes/cite/([0-9]+[A-Z]?)"', re.I)
_EDITION = re.compile(r"(\d{4})\s+Minnesota\s+Statutes", re.I)
_CHAPTER_URL = re.compile(r"/statutes/cite/([0-9]+[A-Z]?)/full", re.I)

_TAG = re.compile(r"<[^>]+>")
_CHAPTER_TITLE = re.compile(r'<h2 class="chapter_title">(.*?)</h2>', re.I | re.S)
_SECTION_START = re.compile(r'<div class="section" id="stat\.([^"]+)">', re.I)
_SECTION_HEAD = re.compile(r'<h1 class="shn">(.*?)</h1>', re.I | re.S)
_HISTORY = re.compile(r'<div class="history" id="[^"]*">(.*?)</div>', re.I | re.S)
_PERMALINK = re.compile(r'<a[^>]*class="permalink"[^>]*>.*?</a>', re.I | re.S)
_SEE_NOTE = re.compile(r'<p class="see_note">.*?</p>', re.I | re.S)

# The forms a Minnesota Statutes cite takes in bill text and in the code.
_SECTION_NUM = r"\d+[A-Z]?\.\d+[0-9A-Za-z]*"
_LIST = rf"(?>{_SECTION_NUM}(?:\s*(?:,\s*and|,|and|through|to)\s*{_SECTION_NUM})*)"
_NUMBER = re.compile(_SECTION_NUM)
_CODE = r"(?:Minn\.\s*Stat\.|Minnesota\s+Statutes)"
_CITE = re.compile(
    rf"\b{_CODE}\s*(?:\d{{4}}\s*)?,?\s*(?:§{{1,2}}|sections?|secs?\.?)\s*({_LIST})",
    re.I,
)
_OF_CODE = re.compile(
    rf"\b(?:section|sections|secs?\.?)\s+({_LIST})\s*,?\s+"
    rf"(?:of\s+)?(?:the\s+)?{_CODE}\b",
    re.I,
)
_BARE = re.compile(rf"\b({_SECTION_NUM})\s*,\s*(?:Minn\.\s*Stat\.|Minnesota\s+Statutes)\b", re.I)
# A Minnesota bill names a section by number alone ("as defined in section 260.755") or by a
# bracketed header for a new section ("Sec. 3. [260.63]"). The bill's own "Section 2." has no
# decimal point, so it never matches.
_BARE_SECTION = re.compile(rf"\b(?:section|sections|secs?\.?)\s+({_LIST})", re.I)
_HEADER = re.compile(rf"\b(?:Section|Sec\.)\s+\d+\.\s*\[({_SECTION_NUM})\]", re.I)


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


def cite_for(number: str) -> str:
    """The canonical cite for a section (`363A.08`) or a chapter (`363A`)."""
    return f"Minn. Stat. § {number}" if "." in number else f"Minn. Stat. ch. {number}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(p) for p in re.split(r"[.-]", number))


def _paragraphs(fragment: str) -> list[str]:
    """The visible lines of one section, one paragraph per block."""
    text = _SEE_NOTE.sub("", fragment)
    text = _PERMALINK.sub("", text)
    text = re.sub(r"<br\s*/?>|</p>|</h1>|</h2>|</div>", "\n", text, flags=re.I)
    lines = [_clean(line) for line in text.splitlines()]
    return [line for line in lines if line]


class MinnesotaStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:mn/government"
    abbr = "mn"
    name = "Minnesota Statutes"
    short = "Minn. Stat."
    prefixes = ("Minn. Stat.", "Minnesota Statutes")
    time_zone = "America/Chicago"
    home_url = INDEX
    source = "mn-statutes"
    hosts = ("www.revisor.mn.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        """Each chapter's full text, stamped with the published edition year."""
        raw = client.get(INDEX)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no statutes index at {INDEX}")
        payload = getattr(raw, "payload", raw)
        index = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)
        edition = _EDITION.search(index)
        stamp = edition.group(1) if edition else None

        chapters: dict[str, None] = {}
        for part in sorted(set(_PART.findall(index))):
            page = client.get(html.unescape(part))  # type: ignore[attr-defined]
            if page is None:
                continue
            body = getattr(page, "payload", page)
            text = body.decode("utf-8", "replace") if isinstance(body, bytes) else str(body)
            for chapter in _CHAPTER.findall(text):
                chapters[chapter] = None
        if not chapters:
            raise RuntimeError(f"no chapters under {INDEX}")

        units: list[FetchUnit] = []
        for chapter in sorted(chapters, key=_sort_key):
            units.append(
                FetchUnit(
                    url=f"{ROOT}/statutes/cite/{chapter}/full",
                    kind="chapter",
                    stamp=stamp,
                    group=cite_for(chapter),
                    sort=int(re.match(r"\d+", chapter).group(0)),  # type: ignore[union-attr]
                )
            )
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        page = payload.decode("utf-8", "replace")
        match = _CHAPTER_URL.search(urlsplit(unit.url).path)
        if match is None:
            return Parsed()
        chapter = match.group(1)
        title = _CHAPTER_TITLE.search(page)
        heading = None
        if title is not None:
            heading = re.sub(r"^CHAPTER\s+\S+\.?\s*", "", _clean(title.group(1)), flags=re.I)
            heading = heading.strip(" .") or None
        chapter_cite = cite_for(chapter)
        nodes: list[StateNode] = [
            StateNode(
                level="chapter",
                cite=chapter_cite,
                parent_cite=None,
                sort_key=_sort_key(chapter),
                heading=heading,
                official_url=f"{ROOT}/statutes/cite/{chapter}",
                depth=0,
            )
        ]
        sections: list[Section] = []
        matches = list(_SECTION_START.finditer(page))
        for index, starts in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(page)
            block = page[starts.start() : end]
            head = _SECTION_HEAD.search(block)
            if head is None:
                continue
            label = _clean(head.group(1))
            number = re.match(r"(\d+[A-Z]?\.\d+[0-9A-Za-z]*)", label)
            if number is None:
                continue
            section_cite = cite_for(number.group(1))
            section_title = label[number.end() :].lstrip(". ").strip() or label
            history = _HISTORY.search(block)
            body_html = block[head.end() : history.start() if history else len(block)]
            lines = _paragraphs(body_html)
            if not lines:
                continue
            history_text = _clean(history.group(1)) if history else ""
            history_value = re.sub(r"^History:\s*", "", history_text).strip() or None
            nodes.append(
                StateNode(
                    level="section",
                    cite=section_cite,
                    parent_cite=chapter_cite,
                    sort_key=_sort_key(number.group(1)),
                    heading=section_title,
                    official_url=f"{ROOT}/statutes/cite/{number.group(1)}",
                    depth=1,
                )
            )
            sections.append(
                Section(
                    cite=section_cite,
                    title=section_title,
                    body="\n".join(lines),
                    history=history_value,
                    notes=None,
                )
            )
        return Parsed(nodes=nodes, sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_BARE, _HEADER):
            for match in pattern.finditer(text):
                found.add(cite_for(match.group(1)))
        for pattern in (_CITE, _OF_CODE, _BARE_SECTION):
            for match in pattern.finditer(text):
                found.update(cite_for(number) for number in _NUMBER.findall(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        return cite.removeprefix("Minn. Stat. § ").removeprefix("Minn. Stat. ch. ")


CODE = MinnesotaStatutes()
