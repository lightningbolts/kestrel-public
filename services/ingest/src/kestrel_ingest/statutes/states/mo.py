"""The Revised Statutes of Missouri from the Revisor of Statutes (K-660).

`revisor.mo.gov/main/Home.aspx` lists every title and chapter; one
`/main/ViewChapter.aspx?chapter=<n>` page carries the whole chapter's sections and text. The site
publishes no bulk file, no `lastmod`, and no `Last-Modified` header, so a run reads the home page
and then each chapter (about 470 requests). Only statute text is kept: the `(L. ...)` history and
the `(2006)` case annotations after a section are dropped.

The cite is `Mo. Rev. Stat. § 213.010`; a chapter is `Mo. Rev. Stat. ch. 213` and a title is
`Mo. Rev. Stat. tit. XII`. Bill text writes it as "section 213.010, RSMo" or "RSMo § 213.010".
"""

from __future__ import annotations

import html
import re
from urllib.parse import parse_qs, urlsplit

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://revisor.mo.gov"
HOME = f"{ROOT}/main/Home.aspx"
CHAPTER = f"{ROOT}/main/ViewChapter.aspx?chapter={{chapter}}"
OFFICIAL = ROOT

_TAG = re.compile(r"<[^>]+>")
_DETAILS = re.compile(r"<details[^>]*>(.*?)</details>", re.I | re.S)
_SUMMARY = re.compile(r"<summary[^>]*>(.*?)</summary>", re.I | re.S)
_TITLE = re.compile(r"<span[^>]*>\s*([IVXLCDM]+)\s+(.+?)</span>", re.I | re.S)
_CHAPTER_LINK = re.compile(
    r'<a[^>]*href="/main/OneChapter\.aspx\?chapter=(\d+)"[^>]*>(.*?)</a>', re.I | re.S
)
_CHAPTER_NUMBER = re.compile(r"^\s*(\d+)\s+(.+?)\s*$", re.S)
_SECTION = re.compile(
    r'<span class="bold">[\s*]*(\d+\.\d+[A-Za-z]?)\.\s*<span>[^<]*</span>(.*?)</span>', re.S
)


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


def _pad(chapter: str) -> str:
    match = re.match(r"(\d+)(.*)", chapter)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else chapter


def cite_for_section(number: str) -> str:
    return f"Mo. Rev. Stat. § {number}"


def cite_for_chapter(number: str) -> str:
    return f"Mo. Rev. Stat. ch. {number}"


def cite_for_title(number: str) -> str:
    return f"Mo. Rev. Stat. tit. {number}"


def _is_note(paragraph: str) -> bool:
    """A history line, a case annotation, or the page's section separator."""
    return bool(
        re.match(r"^(?:\(L\.|\(\d{4}\)|Effective\b|----)", paragraph)
        or paragraph.strip("\u00ad- ") == ""
    )


# A Missouri section number is "115.123" or "43.500". A long repeal list puts its RSMo cue at
# the end, so a number within a short distance of "RSMo" is a cite even when the list is long.
_NUM = r"\d+\.\d+[A-Za-z]?"
_NUM_RE = re.compile(_NUM)
_NEAR_RSMO = re.compile(rf"\b({_NUM})\b(?=[^;]{{0,320}}?\bRSMo\b)", re.I)
_SEP = r"(?:\s*,\s*(?:and\s+)?|\s+and\s+)"
_KNOWN = re.compile(
    rf"\bto\s+be\s+known\s+as\s+sections?\s+{_NUM}(?>(?:{_SEP}{_NUM})*)",
    re.I,
)


class MissouriCode:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:mo/government"
    abbr = "mo"
    name = "Revised Statutes of Missouri"
    short = "Mo. Rev. Stat."
    prefixes = ("Mo. Rev. Stat.", "RSMo")
    time_zone = "America/Chicago"
    home_url = HOME
    source = "mo-rsmo"
    hosts = ("revisor.mo.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        """The chapters listed on the home page; each page is a whole chapter's text."""
        raw = client.get(HOME)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no home page at {HOME}")
        payload = getattr(raw, "payload", raw)
        text = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)
        chapters = _chapters(text)
        if not chapters:
            raise RuntimeError(f"no chapters on {HOME}")
        units = [
            FetchUnit(
                url=CHAPTER.format(chapter=chapter),
                kind="chapter",
                group=cite_for_chapter(chapter),
                sort=int(chapter),
            )
            for chapter in sorted(chapters, key=int)
        ]
        # The home page is its own unit so its title and chapter nodes are written from the same
        # raw payload as the rest of the run (rule 3); it has no stamp because the host sends
        # neither Last-Modified nor ETag and the page names no revision date.
        units.insert(
            0,
            FetchUnit(url=HOME, kind="chapters", group=self.short, sort=0),
        )
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind == "chapters":
            return self._parse_home(payload)
        if unit.kind == "chapter":
            return self._parse_chapter(unit, payload)
        raise ValueError(f"{unit.kind}: unknown unit")

    def _parse_home(self, payload: bytes) -> Parsed:
        text = payload.decode("utf-8", "replace")
        nodes: list[StateNode] = []
        for block in _DETAILS.findall(text):
            summary = _SUMMARY.search(block)
            title = _TITLE.search(summary.group(1)) if summary else None
            title_number = title.group(1).upper() if title else None
            title_cite = cite_for_title(title_number) if title_number else None
            if title is not None:
                nodes.append(
                    StateNode(
                        level="title",
                        cite=title_cite,  # type: ignore[arg-type]
                        parent_cite=None,
                        sort_key=f"{_roman_key(title_number or ''):04d}",
                        heading=_clean(title.group(2)),
                        official_url=HOME,
                        depth=0,
                    )
                )
            for link in _CHAPTER_LINK.finditer(block):
                number = link.group(1)
                heading = _clean(link.group(2))
                match = _CHAPTER_NUMBER.match(heading)
                name = match.group(2) if match else heading
                nodes.append(
                    StateNode(
                        level="chapter",
                        cite=cite_for_chapter(number),
                        parent_cite=title_cite,
                        sort_key=f"{_roman_key(title_number or ''):04d}.{_pad(number)}",
                        heading=name or None,
                        official_url=CHAPTER.format(chapter=number),
                        depth=1,
                    )
                )
        return Parsed(nodes=nodes)

    def _parse_chapter(self, unit: FetchUnit, payload: bytes) -> Parsed:
        query = parse_qs(urlsplit(unit.url).query)
        number = (query.get("chapter") or [""])[0]
        if not number.isdigit():
            return Parsed()
        parent = cite_for_chapter(number)
        text = payload.decode("utf-8", "replace")
        starts = list(_SECTION.finditer(text))
        nodes: list[StateNode] = []
        sections: list[Section] = []
        for index, match in enumerate(starts):
            end = starts[index + 1].start() if index + 1 < len(starts) else len(text)
            cite = cite_for_section(match.group(1))
            heading = _clean(match.group(2)).strip(" .—–-") or None
            paragraphs = [
                _clean(part)
                for part in re.split(r"</p\s*>|<br\s*/?>", text[match.end() : end], flags=re.I)
                if _clean(part) and not _is_note(_clean(part))
            ]
            if not paragraphs:
                continue
            nodes.append(
                StateNode(
                    level="section",
                    cite=cite,
                    parent_cite=parent,
                    sort_key=f"{_pad(number)}.{match.group(1).removeprefix(number + '.')}",
                    heading=heading,
                    official_url=f"{ROOT}/main/OneSection.aspx?section={match.group(1)}",
                    depth=2,
                )
            )
            sections.append(
                Section(
                    cite=cite,
                    title=heading or match.group(1),
                    body="\n".join(paragraphs),
                    history=None,
                    notes=None,
                )
            )
        return Parsed(nodes=nodes, sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        patterns = (
            re.compile(
                r"\b(?:section|sections|secs?\.?)\s+"
                r"(\d+\.\d+[A-Za-z]?)\b(?=[^.;]{0,40}\bRSMo\b)",
                re.I,
            ),
            re.compile(r"\bRSMo\s*(?:Supp\.?\s*\d{4}\s*)?(?:§{1,2}\s*)?(\d+\.\d+[A-Za-z]?)\b"),
            re.compile(r"\bMo\.\s*Rev\.\s*Stat\.\s*(?:§{1,2}\s*)?(\d+\.\d+[A-Za-z]?)\b", re.I),
        )
        for pattern in patterns:
            for match in pattern.finditer(text):
                found.add(cite_for_section(match.group(1)))
        # Missouri repeals and enacts whole lists at once ("Sections 115.123, ..., and 115.904,
        # RSMo"), and names the new sections after "to be known as section". The list can run
        # past the 40-character window above, so each number near an RSMo cue counts.
        for match in _NEAR_RSMO.finditer(text):
            found.add(cite_for_section(match.group(1)))
        for match in _KNOWN.finditer(text):
            found.update(cite_for_section(number) for number in _NUM_RE.findall(match.group(0)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        for prefix in ("Mo. Rev. Stat. § ", "Mo. Rev. Stat. ch. ", "Mo. Rev. Stat. tit. "):
            if cite.startswith(prefix):
                return cite.removeprefix(prefix)
        return cite


def _roman_key(number: str) -> int:
    """A title's place in the code, for sorting: XII comes after XI."""
    values = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
    total = 0
    previous = 0
    for letter in reversed(number):
        value = values.get(letter, 0)
        total += -value if value < previous else value
        previous = max(previous, value)
    return total


def _chapters(text: str) -> dict[str, str]:
    """Every chapter number and its title's summary from the home page."""
    found: dict[str, str] = {}
    for block in _DETAILS.findall(text):
        summary = _SUMMARY.search(block)
        title = _clean(summary.group(1)) if summary else ""
        for link in _CHAPTER_LINK.finditer(block):
            found[link.group(1)] = title
    return found


CODE = MissouriCode()
