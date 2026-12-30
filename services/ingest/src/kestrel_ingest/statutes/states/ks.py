"""The Kansas Statutes Annotated from the Revisor of Statutes' own site (K-669, decision 0675).

`ksrevisor.gov/ksa.html` lists the 91 chapters, each `statutes/ksa_ch<N>.html` lists its articles
and every section with its caption and the section page's address, and each section page
(`statutes/chapters/ch<N>/<NNN>_<NNN>_<NNNN>.html`) holds that section's text, its history, and
the publisher's annotations. A full read is one index, 91 chapter pages, and one page per section.
The server publishes no `Last-Modified` and the pages carry no date of their own, so the units go
without a stamp: a run reads the indexes and the section pages again, and the content hash keeps an
unchanged section from writing a row (rule 4).

robots.txt disallows only `/images/`, `/cgi-bin/`, `/err/`, `/css/`, `/sjtest/`, and `/scripts/`,
and the statutes are public law (decision 0675). Only the statute text is kept: the history line,
`Source or Prior Law`, law-journal references, and case annotations after the text are dropped. A
"21-5213 through 21-5219" entry in a chapter's tree is a repealed range with no text and no
address of its own, so it gets no node and no fetch.

The cite is `Kan. Stat. Ann. § 21-5402`; a chapter is `Kan. Stat. Ann. ch. 21` and an article is
`Kan. Stat. Ann. art. 54`. A section number may carry a thousands comma (`75-52,144`) or a letter
(`21-5407a`), and both are kept as the Revisor prints them.
"""

from __future__ import annotations

import html
import re
from typing import Any

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://www.ksrevisor.gov"
INDEX = f"{ROOT}/ksa.html"
SHORT = "Kan. Stat. Ann."

_CHAPTER_LINK = re.compile(
    r'<a\s+href="/statutes/ksa_ch([0-9]+[a-z]?)\.html"[^>]*>(.*?)</a>', re.I | re.S
)
_CHAPTER_HEAD = re.compile(
    r"<h2>\s*Chapter\s+([0-9]+[a-z]?)\.\s*[\u2014-]\s*(.*?)\s*</h2>", re.I | re.S
)
# One step of a chapter's tree: an article marker, or a section number with its page and caption.
_ITEM = re.compile(
    r'<a[^>]*class="(?:collapsed|expanded)"[^>]*>\s*Article\s+([0-9]+[a-z]?)\.\s*'
    r"[\u2014-]\s*(.*?)</a>"
    r'|<li>\s*([0-9]+-[0-9][0-9,A-Za-z]*)\s*<a\s+href="(/statutes/chapters/[^"]+)"'
    r"[^>]*>(.*?)</a>",
    re.I | re.S,
)
_CHAPTER_NUMBER = re.compile(r"/(?:ksa_ch([0-9]+[a-z]?)\.html|ch([0-9]+)[a-z]?/)", re.I)
_STAT_NUMBER = re.compile(r'<span class="stat_number">\s*(.*?)\s*</span>', re.I | re.S)
_STAT_CAPTION = re.compile(r'<span class="stat_caption">\s*(.*?)\s*</span>', re.I | re.S)
_STAT_PARA = re.compile(
    r'<p class="ksa_stat">(.*?)</p>|<p class="(?:ksa_stat_hist|ksa_8pt[^"]*)">', re.I | re.S
)
_PRINT_START = re.compile(r'<div id="print"[^>]*>', re.I)
_TAG = re.compile(r"<[^>]+>")

# The forms a Kansas Statutes Annotated cite takes in bill text: "K.S.A. 21-5402",
# "K.S.A. 2025 Supp. 21-5402", "K.S.A. 21-5402 and 21-5403", "K.S.A. 75-52,144",
# "Kan. Stat. Ann. § 21-5402". A number's comma is a thousands separator, so a list separated by
# ", " never runs into the next number.
_CODE = r"(?:K\.\s*S\.\s*A\.|Kan\.\s*Stat\.\s*Ann\.|Kansas\s+Statutes\s+Annotated)"
_SUPP = r"(?:(?:\d{4}\s+){1,2}Supp\.?\s*)?"
_NUMBER = r"\d[0-9]*-(?>\d{1,3}(?:,\d{3})+|\d+(?:[a-z][0-9]*)?)"
_CITE = re.compile(rf"\b{_CODE}\s*(?:§{{1,2}}\s*)?{_SUPP}({_NUMBER})", re.I)
_OF = re.compile(
    rf"\b[Ss]ections?\s+({_NUMBER})\s+of\s+(?:the\s+)?Kansas\s+Statutes\s+Annotated\b", re.I
)
_NEXT = re.compile(rf"\s*(?:,\s*(?:and\s+|or\s+)?|and\s+|or\s+|through\s+|to\s+)({_NUMBER})")


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


def _payload(response: object) -> bytes:
    payload = getattr(response, "payload", None)
    if isinstance(payload, (bytes, bytearray)):
        return bytes(payload)
    body = getattr(response, "body", None)
    if isinstance(body, (bytes, bytearray)):
        return bytes(body)
    raise RuntimeError("the source returned no payload")


def cite_for(number: str) -> str:
    return f"{SHORT} § {number}"


def chapter_cite(number: str) -> str:
    return f"{SHORT} ch. {number}"


def article_cite(number: str) -> str:
    return f"{SHORT} art. {number}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(part) for part in re.split(r"[-.]", number) if part)


def _heading(text: str) -> str | None:
    cleaned = _clean(text)
    return cleaned.rstrip(" .;:") or None


class KansasStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:ks/government"
    abbr = "ks"
    name = "Kansas Statutes Annotated"
    short = SHORT
    prefixes = ("Kan. Stat. Ann.", "K.S.A.", "Kansas Statutes Annotated")
    time_zone = "America/Chicago"
    home_url = INDEX
    source = "ks-statutes"
    hosts = ("www.ksrevisor.gov",)

    def plan(self, client: Any) -> list[FetchUnit]:
        """Every chapter's tree page, then one page per section it names."""
        index = self._page(client, INDEX).decode("utf-8", "replace")
        chapters = [m.group(1) for m in _CHAPTER_LINK.finditer(index)]
        if not chapters:
            raise RuntimeError(f"no chapters on {INDEX}")
        units: list[FetchUnit] = []
        for number in sorted(set(chapters), key=_sort_key):
            url = f"{ROOT}/statutes/ksa_ch{number}.html"
            page = self._page(client, url).decode("utf-8", "replace")
            group = chapter_cite(number)
            sort = int(re.match(r"\d+", number).group(0))  # type: ignore[union-attr]
            units.append(FetchUnit(url=url, kind="chapter", group=group, sort=sort))
            for item in _ITEM.finditer(page):
                if item.group(3) is None:
                    continue
                units.append(
                    FetchUnit(
                        url=f"{ROOT}{item.group(4)}",
                        kind="section",
                        group=group,
                        sort=sort,
                    )
                )
        return units

    @staticmethod
    def _page(client: Any, url: str) -> bytes:
        raw = client.get(url)
        if raw is None:
            raise RuntimeError(f"no page at {url}")
        return _payload(raw)

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind == "chapter":
            return self._parse_chapter(unit, payload)
        if unit.kind == "section":
            return self._parse_section(payload)
        raise ValueError(f"{unit.kind}: unknown unit")

    def _parse_chapter(self, unit: FetchUnit, payload: bytes) -> Parsed:
        """The chapter, its articles, and every section number the tree lists with its caption."""
        page = payload.decode("utf-8", "replace")
        found = _CHAPTER_NUMBER.search(unit.url)
        number = (found.group(1) or found.group(2)) if found is not None else None
        head = _CHAPTER_HEAD.search(page)
        chapter_heading = _heading(head.group(2)) if head is not None else None
        if number is None and head is not None:
            number = head.group(1)
        if number is None:
            return Parsed()
        chapter = chapter_cite(number)
        nodes: list[StateNode] = [
            StateNode(
                level="chapter",
                cite=chapter,
                parent_cite=None,
                sort_key=_sort_key(number),
                heading=chapter_heading,
                official_url=f"{ROOT}/statutes/ksa_ch{number}.html",
                depth=0,
            )
        ]
        article: str | None = None
        seen_articles: set[str] = set()
        seen_sections: set[str] = set()
        for item in _ITEM.finditer(page):
            if item.group(1) is not None:
                article = article_cite(item.group(1))
                if article not in seen_articles:
                    seen_articles.add(article)
                    nodes.append(
                        StateNode(
                            level="article",
                            cite=article,
                            parent_cite=chapter,
                            sort_key=_sort_key(f"{number}-{item.group(1)}"),
                            heading=_heading(item.group(2)),
                            official_url=f"{ROOT}/statutes/ksa_ch{number}.html",
                            depth=1,
                        )
                    )
                continue
            section = cite_for(item.group(3))
            if section in seen_sections:
                continue
            seen_sections.add(section)
            nodes.append(
                StateNode(
                    level="section",
                    cite=section,
                    parent_cite=article or chapter,
                    sort_key=_sort_key(item.group(3)),
                    heading=_heading(item.group(5)),
                    official_url=f"{ROOT}{item.group(4)}",
                    depth=2 if article is not None else 1,
                )
            )
        return Parsed(nodes=nodes)

    @staticmethod
    def _parse_section(payload: bytes) -> Parsed:
        """One section page: the text between its heading and its history or annotations."""
        page = payload.decode("utf-8", "replace")
        start = _PRINT_START.search(page)
        if start is None:
            return Parsed()
        number_match = _STAT_NUMBER.search(page, start.end())
        if number_match is None:
            return Parsed()
        number = _clean(number_match.group(1)).rstrip(".")
        caption_match = _STAT_CAPTION.search(page, start.end())
        title = _heading(caption_match.group(1)) if caption_match is not None else None
        lines: list[str] = []
        for para in _STAT_PARA.finditer(page, start.end()):
            fragment = para.group(1)
            if fragment is None:  # the history or a publisher's note starts here
                break
            body = _STAT_CAPTION.sub("", _STAT_NUMBER.sub("", fragment))
            text = _clean(body)
            if text:
                lines.append(text)
        body_text = "\n".join(lines)
        if not body_text or not number:
            return Parsed()
        return Parsed(
            sections=[
                Section(
                    cite=cite_for(number),
                    title=title or "",
                    body=body_text,
                    history=None,
                    notes=None,
                )
            ]
        )

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_CITE, _OF):
            for match in pattern.finditer(text):
                found.add(cite_for(match.group(1)))
                position = match.end(1)
                while True:
                    following = _NEXT.match(text, position)
                    if following is None:
                        break
                    found.add(cite_for(following.group(1)))
                    position = following.end(1)
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        for prefix in (
            f"{SHORT} § ",
            f"{SHORT} ch. ",
            f"{SHORT} art. ",
            SHORT,
        ):
            if cite.startswith(prefix):
                return cite[len(prefix) :].strip()
        return cite


CODE = KansasStatutes()
