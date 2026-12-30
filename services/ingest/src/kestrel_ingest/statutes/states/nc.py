"""The North Carolina General Statutes from the General Assembly's own site (K-659, decisions
0661 and 0669).

`ncleg.gov/Laws/GeneralStatutesTOC` lists every chapter and names the session law the compilation
reaches ("changes through S.L. 2026-40"). Each chapter is one HTML page carrying its article
headings and every section's text, so a full read is about 150 requests, not one per section.

The cite is `N.C. Gen. Stat. § 143-422.2`; a chapter is `N.C. Gen. Stat. ch. 143` and an article
is `N.C. Gen. Stat. ch. 143, art. 49A`. Only the statute text is kept; the article headings and
the history the page prints with each section are part of the state's text.
"""

from __future__ import annotations

import html
import re
from urllib.parse import urlsplit

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://www.ncleg.gov"
INDEX = f"{ROOT}/Laws/GeneralStatutesTOC"
OFFICIAL = ROOT

_CHAPTER_LINK = re.compile(
    r'<a\s+href="/EnactedLegislation/Statutes/HTML/ByChapter/Chapter_([0-9A-Za-z]+)\.html"',
    re.I,
)
_SESSION_LAW = re.compile(r"changes\s+through\s+S\.L\.\s*(\d{4}-\d+)", re.I)
_CHAPTER_URL = re.compile(r"/ByChapter/Chapter_([0-9A-Za-z]+)\.html", re.I)

_TAG = re.compile(r"<[^>]+>")
_H3 = re.compile(r"<h3[^>]*>(.*?)</h3>", re.I | re.S)
_ARTICLE = re.compile(
    r"<p[^>]*><span[^>]*>\s*(Article\s+[0-9A-Za-z]+)\.\s*</span></p>\s*"
    r"<p[^>]*><span[^>]*>\s*([^<]+?)\s*</span></p>",
    re.I | re.S,
)
_SECTION = re.compile(
    # The first section after an article's name has an empty anchor before it (K-1215).
    r"<p[^>]*>(?:<a[^>]*>\s*</a>)?<span[^>]*>&sect;\s*"
    r"([0-9]+[A-Z]?-(?:[0-9]+[A-Za-z]*-)*[0-9]+[A-Za-z]?(?:\.[0-9]+[A-Za-z]?)*)[.:]"
    r"\s+(?:&nbsp;)?\s*([^<]*)</span></p>",
    re.I,
)

# The forms a North Carolina General Statutes cite takes in bill text and in the code.
_SECTION_NUM = r"\d+[A-Z]?-(?:\d+[A-Za-z]*-)*\d+[A-Za-z]?(?:\.\d+[A-Za-z]?)*"
_CITE = re.compile(rf"\bG\.?\s*S\.?\s*(?:§{{1,2}}\s*)?({_SECTION_NUM})\b", re.I)
_FULL = re.compile(rf"\bN\.?\s*C\.?\s*Gen\.?\s*Stat\.?\s*(?:§{{1,2}}\s*)?({_SECTION_NUM})\b", re.I)
_OF_CODE = re.compile(
    rf"\bsection\s+({_SECTION_NUM})\s+of\s+the\s+(?:North\s+Carolina\s+)?General\s+Statutes\b",
    re.I,
)


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


def cite_for(number: str) -> str:
    """The canonical cite for a section (`143-422.2`) or a chapter (`143`)."""
    return f"N.C. Gen. Stat. § {number}" if "-" in number else f"N.C. Gen. Stat. ch. {number}"


def article_cite(chapter: str, article: str) -> str:
    return f"N.C. Gen. Stat. ch. {chapter}, art. {article}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(p) for p in re.split(r"[.-]", number))


def _paragraphs(fragment: str) -> list[str]:
    text = re.sub(r"<br\s*/?>|</p>|</h3>|</h6>|</div>", "\n", fragment, flags=re.I)
    lines = [_clean(line) for line in text.splitlines()]
    return [line for line in lines if line and line != "\u00a0"]


class NorthCarolinaStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:nc/government"
    abbr = "nc"
    name = "North Carolina General Statutes"
    short = "N.C. Gen. Stat."
    prefixes = ("N.C. Gen. Stat.", "General Statutes", "G.S.")
    time_zone = "America/New_York"
    home_url = f"{ROOT}/Laws/GeneralStatutes"
    source = "nc-statutes"
    hosts = ("www.ncleg.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        """Each chapter's page, stamped with the session law the compilation reaches."""
        raw = client.get(INDEX)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no statutes index at {INDEX}")
        payload = getattr(raw, "payload", raw)
        index = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)
        session_law = _SESSION_LAW.search(_clean(index))
        stamp = session_law.group(1) if session_law else None

        chapters = sorted(set(_CHAPTER_LINK.findall(index)), key=_sort_key)
        if not chapters:
            raise RuntimeError(f"no chapters under {INDEX}")
        return [
            FetchUnit(
                url=f"{ROOT}/EnactedLegislation/Statutes/HTML/ByChapter/Chapter_{chapter}.html",
                kind="chapter",
                stamp=stamp,
                group=cite_for(chapter),
                sort=int(re.match(r"\d+", chapter).group(0)),  # type: ignore[union-attr]
            )
            for chapter in chapters
        ]

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        page = payload.decode("utf-8", "replace")
        match = _CHAPTER_URL.search(urlsplit(unit.url).path)
        if match is None:
            return Parsed()
        chapter = match.group(1)
        headings = [_clean(h) for h in _H3.findall(page)]
        heading = headings[1] if len(headings) > 1 else None
        if heading is not None:
            heading = re.sub(rf"^Chapter\s+{re.escape(chapter)}\.?\s*", "", heading).strip(" .")
            heading = heading or None
        chapter_cite = cite_for(chapter)
        nodes: list[StateNode] = [
            StateNode(
                level="chapter",
                cite=chapter_cite,
                parent_cite=None,
                sort_key=_sort_key(chapter),
                heading=heading,
                official_url=f"{ROOT}/EnactedLegislation/Statutes/HTML/ByChapter/Chapter_{chapter}.html",
                depth=0,
            )
        ]

        articles: list[tuple[int, str, str, str]] = []
        for article in _ARTICLE.finditer(page):
            number = _clean(article.group(1))
            articles.append(
                (
                    article.start(),
                    number,
                    article_cite(chapter, number.split()[-1]),
                    _clean(article.group(2)).strip(" .") or number,
                )
            )
        for _pos, _number, cite, title in articles:
            nodes.append(
                StateNode(
                    level="article",
                    cite=cite,
                    parent_cite=chapter_cite,
                    sort_key=_sort_key(cite.rsplit(" ", 1)[-1]),
                    heading=title,
                    official_url=f"{ROOT}/EnactedLegislation/Statutes/HTML/ByChapter/Chapter_{chapter}.html",
                    depth=1,
                )
            )

        sections: list[Section] = []
        starts = list(_SECTION.finditer(page))
        for index, section in enumerate(starts):
            end = starts[index + 1].start() if index + 1 < len(starts) else len(page)
            number = section.group(1)
            if number.split("-", 1)[0] != chapter:
                continue
            title = _clean(section.group(2)).strip(" .;:") or number
            if re.match(r"^(?:Repealed|Reserved)\b", title, re.I):
                continue
            parent = chapter_cite
            depth = 1
            for pos, _number, cite, _title in articles:
                if pos < section.start():
                    parent = cite
                    depth = 2
            cite = cite_for(number)
            body_html = page[section.end() : end]
            # An article heading or the next chapter heading ends a section's text.
            for stop in ('<p class="cs2E44D3A6">', "<h3", "<h6"):
                cut = body_html.find(stop)
                if cut >= 0:
                    body_html = body_html[:cut]
            lines = _paragraphs(body_html)
            if not lines:
                continue
            official = (
                f"{ROOT}/EnactedLegislation/Statutes/HTML/BySection/Chapter_{chapter}/"
                f"GS_{number}.html"
            )
            nodes.append(
                StateNode(
                    level="section",
                    cite=cite,
                    parent_cite=parent,
                    sort_key=_sort_key(number),
                    heading=title,
                    official_url=official,
                    depth=depth,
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
        for pattern in (_CITE, _FULL, _OF_CODE):
            for match in pattern.finditer(text):
                found.add(cite_for(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        return cite.removeprefix("N.C. Gen. Stat. § ").removeprefix("N.C. Gen. Stat. ch. ")


CODE = NorthCarolinaStatutes()
