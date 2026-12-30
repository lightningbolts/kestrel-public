"""The Florida Statutes from Online Sunshine (K-653, decisions 0661 and 0663).

The state's bulk download is a Folio Views distribution (`FLLawDL2026.zip`) whose text lives in
proprietary `.nxt` files, so this adapter reads the official chapter pages instead: one request
per chapter (about 1,000), each carrying the chapter's heading and every section's text. The
statutes are published once a year, and the index states the edition ("2026 Florida Statutes"),
which is the change marker every chapter unit carries. A same-edition rerun fetches the index and
the title pages only, then skips every chapter.

The cite is `Fla. Stat. § 440.09`; a chapter is `Fla. Stat. ch. 440`. Only the statute text is
kept: the History and Note blocks on the page are dropped.
"""

from __future__ import annotations

import html
import re
from urllib.parse import urlsplit

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://www.leg.state.fl.us/statutes/"
INDEX = f"{ROOT}index.cfm"
OFFICIAL = "https://www.leg.state.fl.us"

# The main index links one page per title; a title page names its heading and chapter range and
# links its chapters' contents indexes.
_TITLE_LINK = re.compile(r"Title_Request=([IVXL]+)", re.I)
_TITLE_ROW = re.compile(
    r'Title_Request=([IVXL]+)#Title\1">TITLE\s+\1</a></font></b></td>\s*'
    r"<td[^>]*><font[^>]*>(?:<b>)?(.*?)(?:</b>)?</font></td>\s*"
    r"<td[^>]*><font[^>]*>(?:<b>)?(Ch\.\s*[^<]+)",
    re.I | re.S,
)
_CHAPTER_LINK = re.compile(r"Display_Statute&URL=(\d{4}-\d{4})/(\d+)/")
_EDITION = re.compile(r"(\d{4})\s+Florida\s+Statutes", re.I)
_CHAPTER_URL = re.compile(r"URL=(\d{4}-\d{4})/(\d+)/\d+\.html")

_TAG = re.compile(r"<[^>]+>")
_CHAPTER_NAME = re.compile(r'<div class="ChapterName">(.*?)</div>', re.I | re.S)
_SECTION = re.compile(
    r'<div class="Section">(.*?)(?=<div class="Section">|</div></div></body>|$)',
    re.I | re.S,
)
_SECTION_NUMBER = re.compile(r'<span class="SectionNumber">\s*([^<]+?)\s*</span>', re.I)
_SECTION_CATCH = re.compile(
    r'<span class="Catchline">(.*?)</span>\s*<span class="SectionBody">', re.I | re.S
)
_SECTION_BODY = re.compile(r'<span class="SectionBody">(.*)', re.I | re.S)

# Forms a Florida Statutes cite takes in bill text and in the code. A bill's title writes
# "amending s. 20.32, F.S.;" and "creating part VII of ch. 420, F.S.".
_SECTION_NUM = r"\d+\.\d+[0-9A-Za-z]*"
_LIST = rf"(?>{_SECTION_NUM}(?:\s*(?:,\s*and|,|and|through|to|&)\s*{_SECTION_NUM})*)"
_CODE = r"(?:Fla\.\s*Stat\.|Florida\s+Statutes)"
_CITE = re.compile(rf"\b{_CODE}\s*,?\s*(?:§{{1,2}}|ss?\.|sections?)\s*({_LIST})", re.I)
_OF_CODE = re.compile(
    rf"\b(?:section|sections|ss?\.)\s+({_LIST})\s*,?\s+"
    rf"(?:of\s+)?(?:the\s+)?{_CODE}\b",
    re.I,
)
_BARE = re.compile(rf"\b({_SECTION_NUM})\s*,\s*(?:Fla\.\s*Stat\.|Florida\s+Statutes)\b", re.I)
_NUMBER = re.compile(_SECTION_NUM)
_S_FS = re.compile(rf"\b(?:s\.|ss\.|sections?)\s*({_LIST})\s*,?\s*F\.\s*S\.", re.I)
_CHAPTER_FS = re.compile(r"\bch\.\s*(\d+[A-Za-z]?)\s*,?\s*F\.\s*S\.", re.I)


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


def cite_for(number: str) -> str:
    """The canonical cite for a section (`440.09`) or a chapter (`440`)."""
    return f"Fla. Stat. § {number}" if "." in number else f"Fla. Stat. ch. {number}"


def _chapter_number(number: str) -> str:
    return str(int(number))


_ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def _roman_value(value: str) -> int:
    total = 0
    previous = 0
    for letter in reversed(value.upper()):
        amount = _ROMAN.get(letter, 0)
        total += -amount if amount < previous else amount
        previous = max(previous, amount)
    return total


def _title_node(roman: str, heading: str | None) -> StateNode:
    return StateNode(
        level="title",
        cite=f"Fla. Stat. tit. {roman}",
        parent_cite=None,
        sort_key=f"{_roman_value(roman):04d}",
        heading=heading,
        official_url=f"{INDEX}?App_mode=Display_Index&Title_Request={roman}",
        depth=0,
    )


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(p) for p in number.replace(".", "-").split("-"))


def _paragraphs(fragment: str) -> list[str]:
    """The visible lines of one section body, one paragraph per block."""
    text = re.sub(r"<br\s*/?>|</p>|</div>", "\n", fragment, flags=re.I)
    lines = [_clean(line) for line in text.splitlines()]
    return [line for line in lines if line]


class FloridaStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:fl/government"
    abbr = "fl"
    name = "Florida Statutes"
    short = "Fla. Stat."
    prefixes = ("Fla. Stat.", "Florida Statutes")
    time_zone = "America/New_York"
    home_url = ROOT
    source = "fl-statutes"
    hosts = ("www.leg.state.fl.us",)

    def plan(self, client: object) -> list[FetchUnit]:
        """Every chapter's page, stamped with the published edition year."""
        raw = client.get(INDEX)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no index at {INDEX}")
        payload = getattr(raw, "payload", raw)
        index = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)
        edition = _EDITION.search(index)
        stamp = edition.group(1) if edition else None

        chapters: dict[tuple[str, str], StateNode] = {}
        for title in dict.fromkeys(_TITLE_LINK.findall(index)):
            page = client.get(f"{INDEX}?App_mode=Display_Index&Title_Request={title}")  # type: ignore[attr-defined]
            if page is None:
                continue
            body = getattr(page, "payload", page)
            text = body.decode("utf-8", "replace") if isinstance(body, bytes) else str(body)
            heading = None
            for match in _TITLE_ROW.finditer(text):
                if match.group(1).upper() == title.upper():
                    heading = _clean(match.group(2)).strip(" .") or None
                    break
            ancestor = _title_node(title, heading)
            for path in _CHAPTER_LINK.findall(text):
                chapters[path] = ancestor

        if not chapters:
            raise RuntimeError(f"no chapters under {INDEX}")
        units: list[FetchUnit] = []
        for (directory, number), ancestor in chapters.items():
            units.append(
                FetchUnit(
                    url=f"{INDEX}?App_mode=Display_Statute&URL={directory}/{number}/{number}.html",
                    kind="chapter",
                    stamp=stamp,
                    group=cite_for(_chapter_number(number)),
                    sort=int(number),
                    ancestors=(ancestor,),
                )
            )
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        page = payload.decode("utf-8", "replace")
        match = _CHAPTER_URL.search(urlsplit(unit.url).query)
        if match is None:
            return Parsed()
        directory, number = match.groups()
        chapter = _chapter_number(number)
        name = _CHAPTER_NAME.search(page)
        ancestors = list(unit.ancestors)
        parent = ancestors[-1] if ancestors else None
        chapter_depth = parent.depth + 1 if parent is not None else 0
        node = StateNode(
            level="chapter",
            cite=cite_for(chapter),
            parent_cite=parent.cite if parent is not None else None,
            sort_key=_sort_key(chapter),
            heading=_clean(name.group(1)).strip(" .") if name else None,
            official_url=f"{INDEX}?App_mode=Display_Statute&URL={directory}/{number}/{number}.html",
            depth=chapter_depth,
        )
        nodes: list[StateNode] = [*ancestors, node]
        sections: list[Section] = []
        for block in _SECTION.findall(page):
            label = _SECTION_NUMBER.search(block)
            catch = _SECTION_CATCH.search(block)
            body = _SECTION_BODY.search(block)
            if label is None or catch is None or body is None:
                continue
            section_number = _clean(label.group(1))
            title = _clean(catch.group(1)).rstrip("—- ").strip() or section_number
            fragment = body.group(1)
            for stop in ('<div class="History">', '<div class="Note">'):
                cut = fragment.find(stop)
                if cut >= 0:
                    fragment = fragment[:cut]
            lines = _paragraphs(fragment)
            if not lines:
                continue
            suffix = section_number.split(".", 1)[1]
            official = (
                f"{INDEX}?App_mode=Display_Statute&Search_String=&URL={directory}/{number}/"
                f"Sections/{number}.{suffix}.html"
            )
            cite = cite_for(section_number)
            nodes.append(
                StateNode(
                    level="section",
                    cite=cite,
                    parent_cite=node.cite,
                    sort_key=_sort_key(section_number),
                    heading=title,
                    official_url=official,
                    depth=chapter_depth + 1,
                )
            )
            sections.append(
                Section(
                    cite=cite,
                    title=title,
                    body="\n".join(lines),
                    history=None,
                    notes=None,
                )
            )
        return Parsed(nodes=nodes, sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_CITE, _OF_CODE, _BARE):
            for match in pattern.finditer(text):
                for number in _NUMBER.findall(match.group(1)):
                    found.add(cite_for(number))
        for match in _S_FS.finditer(text):
            found.update(cite_for(number) for number in _NUMBER.findall(match.group(1)))
        for match in _CHAPTER_FS.finditer(text):
            found.add(cite_for(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        return cite.removeprefix("Fla. Stat. § ").removeprefix("Fla. Stat. ch. ")


CODE = FloridaStatutes()
