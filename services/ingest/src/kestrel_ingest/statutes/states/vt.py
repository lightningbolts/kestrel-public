"""The Vermont Statutes Annotated from the Legislature's own site (K-654, decision 0664).

`legislature.vermont.gov/statutes/` lists the titles; a title page lists its chapters; and
`/statutes/fullchapter/<title>/<chapter>` returns a chapter's whole text. The chapter page itself
only links its sections, so the full-chapter answer keeps a read at about one request per chapter
instead of one per section. robots.txt asks for `Crawl-delay: 30`, which `PoliteClient` obeys; the
statute endpoints are allowed. The site's disclaimer calls its copy unofficial but the text is
public law, and only that text is stored (the history note is separated off).

The code's cite is `Vt. Stat. Ann. tit. 21, § 495`; a chapter is
`Vt. Stat. Ann. tit. 21, ch. 5`. The site publishes no per-chapter change marker, so a plan has no
stamp to skip an unchanged chapter.
"""

from __future__ import annotations

import html
import re
from urllib.parse import urlsplit

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://legislature.vermont.gov"
LANDING = f"{ROOT}/statutes"
OFFICIAL = f"{ROOT}/statutes/"

_TITLE_LINK = re.compile(r'href="/statutes/title/([0-9A-Z]+)"', re.I)
_CHAPTER_LINK = re.compile(r'href="/statutes/chapter/([0-9A-Z]+)/([0-9A-Z]+)"', re.I)
_TITLE_BLOCK = re.compile(r'<h2 class="statute-title">(.*?)</h2>', re.I | re.S)
_CHAPTER_BLOCK = re.compile(r'<h3 class="statute-chapter">(.*?)</h3>', re.I | re.S)
_TITLE_TEXT = re.compile(r"Title\s+([0-9A-Z]+)\s*:\s*(.+)", re.I | re.S)
_CHAPTER_TEXT = re.compile(r"Chapter\s+([0-9A-Z]+)\s*:\s*(.+)", re.I | re.S)
_SECTION = re.compile(r"<b>\s*§\s*([0-9A-Za-z]+)\.\s*(.*?)</b>", re.I | re.S)
_TAG = re.compile(r"<[^>]+>")
_BREAK = re.compile(r"</p\s*>|<br\s*/?>", re.I)
_HISTORY = re.compile(
    r"\s*\((?=[^()]*\b(?:Added|Amended|Effective|Repealed)\b)([^()]*)\)\s*$", re.I | re.S
)

# The forms a Vermont Statutes cite takes in bill text and in the code itself.
_VSA = re.compile(r"\b(\d+[A-Z]?)\s+V\.?\s*S\.?\s*A\.?\s*§{1,2}\s*(\d+[A-Za-z]?)\b", re.I)
_NAMED = re.compile(
    r"\bVt\.\s*Stat\.\s*Ann\.\s*tit\.\s*(\d+[A-Z]?),?\s*§{1,2}\s*(\d+[A-Za-z]?)\b", re.I
)
_OF_TITLE = re.compile(r"\bsections?\s+(\d+[A-Za-z]?)\s+of\s+title\s+(\d+[A-Z]?)\b", re.I)


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).replace("\xa0", " ").split())


def title_cite(title: str) -> str:
    return f"Vt. Stat. Ann. tit. {title}"


def chapter_cite(title: str, chapter: str) -> str:
    return f"Vt. Stat. Ann. tit. {title}, ch. {chapter}"


def cite_for(title: str, section: str) -> str:
    return f"Vt. Stat. Ann. tit. {title}, § {section}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(*parts: str) -> str:
    return ".".join(_pad(p) for p in parts)


class VermontStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:vt/government"
    abbr = "vt"
    name = "Vermont Statutes Annotated"
    short = "Vt. Stat. Ann."
    prefixes = ("Vt. Stat. Ann.", "V.S.A.")
    time_zone = "America/New_York"
    home_url = OFFICIAL
    source = "vt-statutes"
    hosts = ("legislature.vermont.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        """Every title's chapters, each read as one full-chapter page."""
        raw = client.get(LANDING)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no statutes page at {LANDING}")
        titles = sorted(set(_TITLE_LINK.findall(self._text(raw))))
        if not titles:
            raise RuntimeError(f"no titles on {LANDING}")
        units: list[FetchUnit] = []
        for title in titles:
            listing = client.get(f"{ROOT}/statutes/title/{title}")  # type: ignore[attr-defined]
            if listing is None:
                continue
            chapters = {
                chapter
                for found, chapter in _CHAPTER_LINK.findall(self._text(listing))
                if found.upper() == title.upper()
            }
            for chapter in sorted(chapters):
                units.append(
                    FetchUnit(
                        url=f"{ROOT}/statutes/fullchapter/{title}/{chapter}",
                        kind="chapter",
                        group=chapter_cite(title, chapter),
                        sort=int(re.match(r"\d+", title).group(0)),  # type: ignore[union-attr]
                    )
                )
        if not units:
            raise RuntimeError(f"no chapters under {LANDING}")
        return units

    @staticmethod
    def _text(raw: object) -> str:
        payload = getattr(raw, "payload", raw)
        return payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind != "chapter":
            raise ValueError(f"{unit.kind}: unknown unit")
        path = urlsplit(unit.url).path
        found = re.search(r"/fullchapter/([0-9A-Z]+)/([0-9A-Z]+)", path, re.I)
        if found is None:
            return Parsed()
        title, chapter = found.group(1), found.group(2)
        page = payload.decode("utf-8", "replace")
        title_heading = _TITLE_BLOCK.search(page)
        chapter_heading = _CHAPTER_BLOCK.search(page)
        title_text = _TITLE_TEXT.search(_clean(title_heading.group(1))) if title_heading else None
        chapter_text = (
            _CHAPTER_TEXT.search(_clean(chapter_heading.group(1))) if chapter_heading else None
        )
        title_heading_text = title_text.group(2).strip() if title_text else None
        chapter_heading_text = chapter_text.group(2).strip() if chapter_text else None
        nodes = [
            StateNode(
                level="title",
                cite=title_cite(title),
                parent_cite=None,
                sort_key=_sort_key(title),
                heading=title_heading_text,
                official_url=f"{ROOT}/statutes/title/{title}",
                depth=0,
            ),
            StateNode(
                level="chapter",
                cite=chapter_cite(title, chapter),
                parent_cite=title_cite(title),
                sort_key=_sort_key(title, chapter),
                heading=chapter_heading_text,
                official_url=f"{ROOT}/statutes/chapter/{title}/{chapter}",
                depth=1,
            ),
        ]

        matches = list(_SECTION.finditer(page))
        sections: list[Section] = []
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(page)
            number = match.group(1)
            heading = _clean(match.group(2)) or None
            body = self._body(page[match.end() : end])
            if not body:
                continue
            cite = cite_for(title, number)
            nodes.append(
                StateNode(
                    level="section",
                    cite=cite,
                    parent_cite=chapter_cite(title, chapter),
                    sort_key=_sort_key(title, chapter, number),
                    heading=heading,
                    official_url=f"{unit.url}#{number}",
                    depth=2,
                )
            )
            sections.append(
                Section(cite=cite, title=heading or "", body=body, history=None, notes=None)
            )
        return Parsed(nodes=nodes, sections=sections)

    @staticmethod
    def _body(raw: str) -> str:
        paragraphs = [
            " ".join(html.unescape(_TAG.sub(" ", part)).replace("\xa0", " ").split())
            for part in _BREAK.split(raw)
        ]
        body = "\n".join(part for part in paragraphs if part)
        history = _HISTORY.search(body)
        if history is not None:
            body = body[: history.start()].rstrip()
        return body

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_VSA, _NAMED):
            for match in pattern.finditer(text):
                found.add(cite_for(match.group(1), match.group(2)))
        for match in _OF_TITLE.finditer(text):
            found.add(cite_for(match.group(2), match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        match = re.fullmatch(r"Vt\. Stat\. Ann\. tit\. ([0-9A-Z]+), § (\S+)", cite)
        if match:
            return f"{match.group(1)}/{match.group(2)}"
        match = re.fullmatch(r"Vt\. Stat\. Ann\. tit\. ([0-9A-Z]+), ch\. (\S+)", cite)
        if match:
            return f"{match.group(1)}/{match.group(2)}"
        return cite.removeprefix("Vt. Stat. Ann. tit. ")


CODE = VermontStatutes()
