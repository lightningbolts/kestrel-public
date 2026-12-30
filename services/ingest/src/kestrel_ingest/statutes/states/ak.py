"""The Alaska Statutes from the Legislature's own site (K-654, decision 0664).

`akleg.gov/basis/statutes.asp` is the code browser. It lists the 47 titles inline, and its own
scripts ask the same page for two other views: `media=js&type=TOC&title=<title>` gives a title's
chapters, and `media=print&secStart=<chapter>.000&secEnd=<chapter>.999` gives one chapter's whole
text. One chapter per request is far cheaper than one request per section. robots.txt allows
`/basis/` (it disallows only a journal endpoint and some old directories); it asks for a
`Content-Signal` of `search=yes, ai-train=no, use=reference`, which this reference display
respects. There is no terms page; the compiled statutes are public law.

The code's cite is `Alaska Stat. § 18.80.220`; a chapter is `Alaska Stat. ch. 18.80` and a title
is `Alaska Stat. tit. 18`. The Legislature lists the annual edition in the browser's breadcrumb;
that year is the change marker. Only the section text is kept.
"""

from __future__ import annotations

import html
import re

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

BASE = "https://www.akleg.gov/basis/statutes.asp"
OFFICIAL = "https://www.akleg.gov/basis/statutes.asp"

_TITLE_LINK = re.compile(r"loadTOC\(\s*(\d+)\s*\);?[^>]*>(.*?)</a>", re.I | re.S)
_TOC_LINK = re.compile(r'loadTOC\(\s*"?([0-9.]+)"?\s*\);?[^>]*>(.*?)</a>', re.I | re.S)
_EDITION = re.compile(r">\s*(\d{4})\s*->")
_SECTION = re.compile(
    # Some headings have no period after the number, and none runs into the next one (K-1215).
    r'<b><a name="([0-9A-Za-z.]+)">\s*</a>Sec\.\s*([0-9A-Za-z.]+?)\.?\s+'
    r"((?:(?!<a name=).)*?)<BR>\s*</b>",
    re.I | re.S,
)
_TAG = re.compile(r"<[^>]+>")
_BREAK = re.compile(r"<br\s*/?>", re.I)

# The forms an Alaska Statutes cite takes in bill text and in the code itself.
_CITE = re.compile(r"\bAS\s+(\d+\.\d+\.\d+)\b")
_ALASKA = re.compile(
    r"\bAlaska\s+Stat(?:ute)?s?\.?\s*(?:§{1,2}|secs?\.?|sections?)?\s*(\d+\.\d+\.\d+)\b", re.I
)
_OF_CODE = re.compile(r"\bsections?\s+(\d+\.\d+\.\d+)\s+of\s+the\s+Alaska\s+Statutes\b", re.I)


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).replace("\xa0", " ").split())


def _lines(text: str) -> str:
    return "\n".join(
        part
        for part in (
            " ".join(html.unescape(_TAG.sub(" ", line)).replace("\xa0", " ").split())
            for line in _BREAK.split(text)
        )
        if part
    )


def title_cite(number: str) -> str:
    return f"Alaska Stat. tit. {number}"


def chapter_cite(number: str) -> str:
    return f"Alaska Stat. ch. {number}"


def cite_for(number: str) -> str:
    return f"Alaska Stat. § {number}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(p) for p in number.split("."))


def _chapter_of(section: str) -> str:
    return ".".join(section.split(".")[:2])


def _strip_prefix(text: str, pattern: str) -> str:
    return re.sub(pattern, "", text, count=1, flags=re.I).strip()


class AlaskaStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:ak/government"
    abbr = "ak"
    name = "Alaska Statutes"
    short = "Alaska Stat."
    prefixes = ("Alaska Stat.", "AS")
    time_zone = "America/Juneau"
    home_url = OFFICIAL
    source = "ak-statutes"
    hosts = ("www.akleg.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        """Every title's table of contents, then one ranged answer per chapter."""
        raw = client.get(BASE)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no statutes page at {BASE}")
        page = self._text(raw)
        edition = _EDITION.search(page)
        stamp = edition.group(1) if edition else None
        titles = [(number, _clean(text)) for number, text in _TITLE_LINK.findall(page)]
        if not titles:
            raise RuntimeError(f"no titles on {BASE}")
        units: list[FetchUnit] = []
        for number, _heading in titles:
            toc_url = f"{BASE}?media=js&type=TOC&title={number}"
            toc = client.get(toc_url)  # type: ignore[attr-defined]
            if toc is None:
                continue
            _title_heading, chapters = self._parse_title_toc(self._text(toc))
            group = title_cite(number)
            units.append(
                FetchUnit(
                    url=toc_url,
                    kind="chapters",
                    stamp=stamp,
                    group=group,
                    sort=int(number),
                )
            )
            for chapter, _chapter_heading in chapters:
                units.append(
                    FetchUnit(
                        url=(f"{BASE}?media=print&secStart={chapter}.000&secEnd={chapter}.999"),
                        kind="chapter",
                        stamp=stamp,
                        group=chapter_cite(chapter),
                        sort=int(number),
                    )
                )
        if not units:
            raise RuntimeError(f"no chapters under {BASE}")
        return units

    @staticmethod
    def _text(raw: object) -> str:
        payload = getattr(raw, "payload", raw)
        return payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)

    @staticmethod
    def _parse_title_toc(page: str) -> tuple[str | None, list[tuple[str, str]]]:
        anchors = [(number, _clean(text)) for number, text in _TOC_LINK.findall(page)]
        if not anchors:
            return None, []
        title_number, title_text = anchors[0]
        heading = _strip_prefix(title_text, rf"Title\s+{re.escape(title_number)}\s*[.\-\u2013]?\s*")
        chapters: list[tuple[str, str]] = []
        for number, text in anchors[1:]:
            if "." not in number:
                continue
            chapters.append(
                (
                    number,
                    _strip_prefix(text, r"Chapter\s+[0-9A-Za-z.]+\s*[.\-\u2013]?\s*"),
                )
            )
        return heading or None, chapters

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind == "chapters":
            return self._parse_title(unit, payload)
        if unit.kind == "chapter":
            return self._parse_chapter(unit, payload)
        raise ValueError(f"{unit.kind}: unknown unit")

    def _parse_title(self, unit: FetchUnit, payload: bytes) -> Parsed:
        page = payload.decode("utf-8", "replace")
        anchors = [(number, _clean(text)) for number, text in _TOC_LINK.findall(page)]
        if not anchors:
            return Parsed()
        title_number = anchors[0][0]
        heading = _strip_prefix(
            anchors[0][1], rf"Title\s+{re.escape(title_number)}\s*[.\-\u2013]?\s*"
        )
        year = re.search(r"[?&]year=(\d{4})", page)
        title_url = (
            f"{BASE}?year={year.group(1)}&title={title_number}"
            if year is not None
            else f"{BASE}?title={title_number}"
        )
        nodes = [
            StateNode(
                level="title",
                cite=title_cite(title_number),
                parent_cite=None,
                sort_key=_sort_key(title_number),
                heading=heading or None,
                official_url=title_url,
                depth=0,
            )
        ]
        for number, text in anchors[1:]:
            if "." not in number:
                continue
            chapter_heading = _strip_prefix(text, r"Chapter\s+[0-9A-Za-z.]+\s*[.\-\u2013]?\s*")
            nodes.append(
                StateNode(
                    level="chapter",
                    cite=chapter_cite(number),
                    parent_cite=title_cite(title_number),
                    sort_key=_sort_key(number),
                    heading=chapter_heading or None,
                    official_url=f"{title_url}#{number}",
                    depth=1,
                )
            )
        return Parsed(nodes=nodes)

    def _parse_chapter(self, unit: FetchUnit, payload: bytes) -> Parsed:
        page = payload.decode("utf-8", "replace")
        matches = list(_SECTION.finditer(page))
        nodes: list[StateNode] = []
        sections: list[Section] = []
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(page)
            number = match.group(2).strip()
            heading = _clean(match.group(3))
            if not heading.endswith((".", "?", ";")):
                heading += "."
            body = _lines(page[match.end() : end]).strip()
            if not body:
                continue
            cite = cite_for(number)
            nodes.append(
                StateNode(
                    level="section",
                    cite=cite,
                    parent_cite=chapter_cite(_chapter_of(number)),
                    sort_key=_sort_key(number),
                    heading=heading,
                    official_url=f"{OFFICIAL}#{number}",
                    depth=2,
                )
            )
            sections.append(Section(cite=cite, title=heading, body=body, history=None, notes=None))
        return Parsed(nodes=nodes, sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_CITE, _ALASKA, _OF_CODE):
            for match in pattern.finditer(text):
                found.add(cite_for(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        for prefix in ("Alaska Stat. § ", "Alaska Stat. ch. ", "Alaska Stat. tit. "):
            if cite.startswith(prefix):
                return cite.removeprefix(prefix)
        return cite


CODE = AlaskaStatutes()
