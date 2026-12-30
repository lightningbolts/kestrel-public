"""The South Carolina Code of Laws from the General Assembly's own site (K-657).

`scstatehouse.gov/code/statmast.php` lists the titles; each `titleN.php` lists its chapters, and
each `tNNcNNN.php` page carries a whole chapter's unannotated text. That is about 500 chapter
requests for a full read, not the 20,000 section pages decision 0661 expected, because a chapter
page prints every section it holds. The code has no published per-page date, so the units carry
no stamp and a run reads the titles and chapters again; the content hash keeps an unchanged
section from writing a row (rule 4).

Only the statute text is kept. A page also prints `HISTORY:` and `Editor's Note` blocks; the
parser stops the body at the first of them. The cite is `S.C. Code Ann. § 1-13-80`; a chapter is
`S.C. Code Ann. ch. 1-1` and an article is `S.C. Code Ann. art. 1-1-1`.

Robots.txt disallows images, dashboard, query, and vote-history paths; the code is allowed. The
site's disclaimer says the online code is not the official print edition but raises no bar on
reading it (decision 0667).
"""

from __future__ import annotations

import html
import re
from typing import Any

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://www.scstatehouse.gov"
MASTER = f"{ROOT}/code/statmast.php"
OFFICIAL = f"{ROOT}/code/statmast.php"
SHORT = "S.C. Code Ann."

_TITLE_LINK = re.compile(r'href="/code/title(\d+)\.php"', re.I)
_CHAPTER_LINK = re.compile(r'href="/code/(t\d+c\d+)\.php"', re.I)
_TITLE_DIV = re.compile(
    r'<div style="font-weight: bold; text-align: center;">\s*Title\s+(\d+)\s*-\s*([^<]*)</div>',
    re.I,
)
_CHAPTER_HEAD = re.compile(
    r'<div style="text-align: center;">\s*CHAPTER\s+(\d+[A-Za-z]?)\s*</div>'
    r'\s*<div style="text-align: center;">\s*([^<]*)</div>',
    re.I,
)
_ARTICLE_HEAD = re.compile(
    r'<div style="text-align: center;">\s*ARTICLE\s+([0-9A-Za-z-]+)\s*</div>'
    r'\s*<div style="text-align: center;">\s*([^<]*)</div>',
    re.I,
)
_SECTION_HEAD = re.compile(r"<span[^>]*>\s*SECTION\s+([0-9A-Za-z.-]+)\.?\s*</span>\s*([^<]*)", re.I)
_NOTE = re.compile(
    r"\bHISTORY:|\bEditor's Note|\bCode Commissioner's Note|\bEffect of Amendment", re.I
)

_CODE = r"(?:S\.\s*C\.\s*Code(?:\s+Ann\.)?|South\s+Carolina\s+Code(?:\s+of\s+Laws)?)"
_SECTION_NUM = r"\d+-\d+-\d+[A-Za-z]?"
_LIST = rf"(?>{_SECTION_NUM}(?:\s*(?:,\s*and|,|and|through|to|&)\s*{_SECTION_NUM})*)"
_NUMBER = re.compile(_SECTION_NUM)
_CITE = re.compile(
    rf"\b{_CODE}\s*,?\s*(?:§{{1,2}}\s*)?(?:sections?\s+)?({_SECTION_NUM})\b",
    re.I,
)
_OF_CODE = re.compile(
    rf"\b(?:Section|Sections|Sec\.?)\s+({_LIST})\s+(?:of|in)\s+(?:the\s+)?"
    rf"(?:1976\s+Code(?:\s+of\s+Laws)?|South\s+Carolina\s+Code(?:\s+of\s+Laws)?|{_CODE})\b",
    re.I,
)
# South Carolina bills name a section by its three-part number alone, as in "Section 12-37-220(B)
# of the S.C. Code" or "[a] NEW SECTION ... Section 23-31-9010". A bill's own "Section 1." has
# no second or third part, so it never matches.
_BARE = re.compile(rf"\b(?:Section|Sections|Sec\.?)\s+({_LIST})\b", re.I)
_1976 = re.compile(
    r"\b1976\s+Code(?:\s+of\s+Laws)?\s*,?\s*(?:Sec\.?|Section|Sections)\s+"
    rf"({_SECTION_NUM})\b",
    re.I,
)


def _clean(text: str) -> str:
    return " ".join(html.unescape(text).split())


def _payload(response: object) -> bytes:
    payload = getattr(response, "payload", None)
    if isinstance(payload, (bytes, bytearray)):
        return bytes(payload)
    body = getattr(response, "body", None)
    if isinstance(body, (bytes, bytearray)):
        return bytes(body)
    raise RuntimeError("the source returned no payload")


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(part) for part in number.split("-"))


def title_cite(number: str) -> str:
    return f"{SHORT} tit. {number}"


def chapter_cite(title: str, chapter: str) -> str:
    return f"{SHORT} ch. {title}-{chapter}"


def article_cite(title: str, chapter: str, article: str) -> str:
    return f"{SHORT} art. {title}-{chapter}-{article}"


def cite_for(number: str) -> str:
    return f"{SHORT} § {number}"


class SouthCarolinaCode:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:sc/government"
    abbr = "sc"
    name = "South Carolina Code of Laws"
    short = SHORT
    prefixes = ("S.C. Code Ann.", "S.C. Code", "South Carolina Code")
    time_zone = "America/New_York"
    home_url = OFFICIAL
    source = "sc-code"
    hosts = ("www.scstatehouse.gov",)

    def plan(self, client: Any) -> list[FetchUnit]:
        """Every chapter the title pages link, in title and chapter order."""
        master = _payload(client.get(MASTER)).decode("latin-1", "replace")
        titles = sorted({number for number in _TITLE_LINK.findall(master)}, key=int)
        if not titles:
            raise RuntimeError(f"no titles on {MASTER}")
        units: list[FetchUnit] = []
        seen: set[str] = set()
        for title in titles:
            page = _payload(client.get(f"{ROOT}/code/title{title}.php")).decode(
                "latin-1", "replace"
            )
            for code in _CHAPTER_LINK.findall(page):
                match = re.match(r"t(\d+)c(\d+)", code)
                if match is None:
                    continue
                title_number, chapter_number = match.group(1), match.group(2)
                if code in seen:
                    continue
                seen.add(code)
                units.append(
                    FetchUnit(
                        url=f"{ROOT}/code/{code}.php",
                        kind="chapter",
                        stamp=None,
                        group=chapter_cite(str(int(title_number)), str(int(chapter_number))),
                        sort=int(title_number) * 100000 + int(chapter_number),
                    )
                )
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind != "chapter":
            raise ValueError(f"{unit.kind}: unknown unit")
        page = payload.decode("latin-1", "replace")
        title = _TITLE_DIV.search(page)
        chapter = _CHAPTER_HEAD.search(page)
        if title is None or chapter is None:
            return Parsed()
        title_number = title.group(1)
        chapter_number = chapter.group(1)
        title_code = title_cite(title_number)
        chapter_code = chapter_cite(title_number, chapter_number)
        nodes: list[StateNode] = [
            StateNode(
                "title",
                title_code,
                None,
                _sort_key(title_number),
                _clean(title.group(2)) or None,
                f"{ROOT}/code/title{title_number}.php",
                0,
            ),
            StateNode(
                "chapter",
                chapter_code,
                title_code,
                _sort_key(f"{title_number}-{chapter_number}"),
                _clean(chapter.group(2)) or None,
                f"{ROOT}/code/t{title_number.zfill(2)}c{chapter_number.zfill(3)}.php",
                1,
            ),
        ]

        articles = [
            (match.start(), match.group(1), _clean(match.group(2)))
            for match in _ARTICLE_HEAD.finditer(page)
        ]
        sections = [
            (match.start(), match.end(), match.group(1), _clean(match.group(2)))
            for match in _SECTION_HEAD.finditer(page)
        ]
        seen_articles: set[str] = set()
        sections_out: list[Section] = []
        for index, (start, end, number, heading) in enumerate(sections):
            number = number.rstrip(".")
            heading = heading.rstrip(".")
            article = None
            for article_start, article_number, article_heading in articles:
                if article_start < start:
                    article = (article_number, article_heading)
                else:
                    break
            parent = chapter_code
            depth = 2
            if article is not None:
                parent = article_cite(title_number, chapter_number, article[0])
                depth = 3
                if parent not in seen_articles:
                    seen_articles.add(parent)
                    nodes.append(
                        StateNode(
                            "article",
                            parent,
                            chapter_code,
                            _sort_key(f"{title_number}-{chapter_number}-{article[0]}"),
                            article[1] or None,
                            f"{ROOT}/code/t{title_number.zfill(2)}c{chapter_number.zfill(3)}.php",
                            2,
                        )
                    )
            body_end = self._body_end(page, end, index, sections, articles)
            body = self._paragraphs(page[end:body_end])
            cite = cite_for(number)
            nodes.append(
                StateNode(
                    "section",
                    cite,
                    parent,
                    _sort_key(number),
                    heading or None,
                    f"{ROOT}/code/t{title_number.zfill(2)}c{chapter_number.zfill(3)}.php",
                    depth,
                )
            )
            if body:
                sections_out.append(
                    Section(cite=cite, title=heading, body=body, history=None, notes=None)
                )
        return Parsed(nodes=nodes, sections=sections_out)

    @staticmethod
    def _body_end(
        page: str,
        end: int,
        index: int,
        sections: list[tuple[int, int, str, str]],
        articles: list[tuple[int, str, str]],
    ) -> int:
        stops = [len(page)]
        if index + 1 < len(sections):
            stops.append(sections[index + 1][0])
        for article_start, _, _ in articles:
            if article_start > end:
                stops.append(article_start)
                break
        return min(stops)

    @staticmethod
    def _paragraphs(fragment: str) -> str:
        text = re.sub(r"<br\s*/?>", "\n", fragment, flags=re.I)
        text = re.sub(r"<[^>]+>", " ", text)
        text = html.unescape(text)
        note = _NOTE.search(text)
        if note is not None:
            text = text[: note.start()]
        lines = [_clean(line) for line in text.splitlines()]
        return "\n".join(line for line in lines if line)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_CITE, _1976):
            for match in pattern.finditer(text):
                found.add(cite_for(match.group(1)))
        for pattern in (_OF_CODE, _BARE):
            for match in pattern.finditer(text):
                found.update(cite_for(number) for number in _NUMBER.findall(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        for prefix in (f"{SHORT} § ", f"{SHORT} ch. ", f"{SHORT} art. ", f"{SHORT} tit. ", SHORT):
            if cite.startswith(prefix):
                return cite[len(prefix) :].strip()
        return cite


CODE = SouthCarolinaCode()
