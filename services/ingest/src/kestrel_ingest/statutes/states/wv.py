"""The West Virginia Code from the Legislature's own site (K-651, decision 0660).

`code.wvlegislature.gov` is a WordPress site with one page per chapter, article, and section. Its
`sitemap.xml` lists every chapter, article, and section with a `lastmod`; the page itself loads
the article's text by POST to `wp-admin/admin-ajax.php` (`action=get_all_sections`), which its
robots.txt allows (`Disallow: /wp-admin/` with `Allow: /wp-admin/admin-ajax.php`). A chapter's
page gives its heading, and `action=get_articles` gives each article's heading. One article's
sections arrive in one answer, so a full read is about 1,900 requests, not 25,000.

The code's cite is `W. Va. Code § 1-1-1`; a chapter is `W. Va. Code ch. 1` and an article is
`W. Va. Code § 1-1`. Only the statute text is kept (no annotations or publisher notes).
"""

from __future__ import annotations

import html
import json
import re
from urllib.parse import urlencode, urlsplit

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://code.wvlegislature.gov"
SITEMAP = f"{ROOT}/sitemap.xml"
AJAX = f"{ROOT}/wp-admin/admin-ajax.php"
OFFICIAL = ROOT

# A sitemap path: a chapter ("1"), an article ("1-1", "5A-1A"), or a section ("1-1-1").
_CHAPTER_PATH = re.compile(r"^(\d+[A-Za-z]?)/?$")
_ARTICLE_PATH = re.compile(r"^(\d+[A-Za-z]?)-(\d+[A-Za-z]?)/?$")
_SECTION_PATH = re.compile(r"^(\d+[A-Za-z]?)-(\d+[A-Za-z]?)-(\d+[A-Za-z]?)/?$")
_LOC = re.compile(r"<loc>\s*([^<]+?)\s*</loc>(?:\s*<lastmod>\s*([^<]+?)\s*</lastmod>)?", re.I)

_TAG = re.compile(r"<[^>]+>")
_H3 = re.compile(r"<h3[^>]*>(.*?)</h3>", re.I | re.S)
_H4 = re.compile(r"<h4[^>]*>(.*?)</h4>", re.I | re.S)
# A section's heading opens with its number. The page also uses <h4> for blank lines and for a
# repealed section's words, and those belong to the section above them (K-1191).
_SECTION_HEAD = re.compile(r"^§?\s*(\d+[A-Za-z]?-\d+[A-Za-z]?-\d+[A-Za-z]?)(?![\w-])")
_LINE_END = re.compile(r"</(?:p|h[1-6]|li|tr|div)\s*>|<br\s*/?>", re.I)
_ARTICLE_BLOCK = re.compile(
    r"<div id='id-\d+' class='article-desc'[^>]*>(.*?)</div>\s*</div>", re.I | re.S
)

# The forms a West Virginia Code cite takes in bill text and in the code itself.
_CODE = r"(?:W\.\s*Va\.\s*Code|West\s+Virginia\s+Code)"
_SYMBOL = r"(?:§{1,2}|sections?|secs?\.?)"
_CITE = re.compile(
    rf"\b{_CODE}\s*,?\s*{_SYMBOL}\s*(\d+[A-Za-z]?(?:-\d+[A-Za-z]?)?(?:-\d+[A-Za-z]?)?)\b",
    re.I,
)
_OF_CODE = re.compile(
    r"\b(?:section|sections|secs?\.?)\s+"
    r"(\d+[A-Za-z]?(?:-\d+[A-Za-z]?)?(?:-\d+[A-Za-z]?)?)\s+of\s+"
    rf"(?:the\s+)?{_CODE}\b",
    re.I,
)

# West Virginia bills write "§17C-17-11 of the Code of West Virginia, 1931" and, later in the same
# bill, a bare "§17C-17-11". Inside a West Virginia bill or code section a bare section sign with
# chapter and article is always this code, so a bare cite counts. "§§18-2-5 and 18-2-6" names
# both; each number after the double sign is its own cite.
_NUM = r"\d+[A-Za-z]?-\d+[A-Za-z]?(?:-\d+[A-Za-z]?)?"
_BARE = re.compile(rf"§\s*({_NUM})\b")
_LIST = re.compile(rf"§§\s*{_NUM}(?:\s*(?:,\s*and|,|and|through|to)\s*§?\s*{_NUM})+")
_LIST_NUM = re.compile(_NUM)


def _clean(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


def cite_for(number: str) -> str:
    """The canonical cite for ``1``, ``1-1``, or ``1-1-1``."""
    parts = number.count("-") + 1
    if parts >= 3:
        return f"W. Va. Code § {number}"
    if parts == 2:
        return f"W. Va. Code § {number}"
    return f"W. Va. Code ch. {number}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(p) for p in number.split("-"))


class WestVirginiaCode:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:wv/government"
    abbr = "wv"
    name = "West Virginia Code"
    short = "W. Va. Code"
    prefixes = ("W. Va. Code", "W.Va. Code")
    time_zone = "America/New_York"
    home_url = f"{ROOT}/"
    source = "wv-code"
    hosts = ("code.wvlegislature.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        """The chapters the sitemap lists, each with its heading and its articles' text."""
        raw = client.get(SITEMAP)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no sitemap at {SITEMAP}")
        payload = getattr(raw, "payload", raw)
        text = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)

        chapters: dict[str, str] = {}
        articles: dict[str, dict[str, str]] = {}
        for loc, lastmod in _LOC.findall(text):
            path = loc.removeprefix(ROOT).strip("/")
            if m := _CHAPTER_PATH.match(path):
                chapters.setdefault(m.group(1), lastmod or "")
            elif m := _ARTICLE_PATH.match(path):
                chapter = m.group(1)
                articles.setdefault(chapter, {})[m.group(2)] = lastmod or ""
                chapters.setdefault(chapter, lastmod or "")
        if not chapters:
            raise RuntimeError(f"no chapters on {SITEMAP}")

        units: list[FetchUnit] = []
        for chapter in sorted(chapters, key=_sort_key):
            stamp = chapters[chapter] or None
            group = cite_for(chapter)
            units.append(
                FetchUnit(
                    url=f"{ROOT}/{chapter}/",
                    kind="chapter",
                    stamp=stamp,
                    group=group,
                    sort=int(re.match(r"\d+", chapter).group(0)),  # type: ignore[union-attr]
                )
            )
            units.append(
                FetchUnit(
                    url=f"{AJAX}?{urlencode({'action': 'get_articles', 'chp': chapter})}",
                    kind="articles",
                    method="POST",
                    body=urlencode({"action": "get_articles", "chp": chapter}).encode(),
                    headers=(
                        ("Content-Type", "application/x-www-form-urlencoded"),
                        ("X-Requested-With", "XMLHttpRequest"),
                    ),
                    stamp=stamp,
                    group=group,
                    sort=int(re.match(r"\d+", chapter).group(0)),  # type: ignore[union-attr]
                )
            )
            for article, article_stamp in sorted(
                articles.get(chapter, {}).items(), key=lambda item: _sort_key(item[0])
            ):
                query = urlencode({"action": "get_all_sections", "chp": chapter, "art": article})
                units.append(
                    FetchUnit(
                        url=f"{AJAX}?{query}",
                        kind="article",
                        method="POST",
                        body=query.encode(),
                        headers=(
                            ("Content-Type", "application/x-www-form-urlencoded"),
                            ("X-Requested-With", "XMLHttpRequest"),
                        ),
                        stamp=article_stamp or None,
                        group=cite_for(f"{chapter}-{article}"),
                        sort=int(re.match(r"\d+", chapter).group(0)),  # type: ignore[union-attr]
                    )
                )
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind == "chapter":
            return self._parse_chapter(unit, payload)
        if unit.kind == "articles":
            return self._parse_articles(unit, payload)
        if unit.kind == "article":
            return self._parse_article(unit, payload)
        raise ValueError(f"{unit.kind}: unknown unit")

    def _parse_chapter(self, unit: FetchUnit, payload: bytes) -> Parsed:
        chapter = re.search(r"/(\d+[A-Za-z]?)/?$", urlsplit(unit.url).path)
        if chapter is None:
            return Parsed()
        number = chapter.group(1)
        heading = None
        page = payload.decode("utf-8", "replace")
        for match in _H3.finditer(page):
            if "CHAPTER" not in match.group(1).upper():
                continue
            heading = (
                re.sub(
                    r"^CHAPTER\s+\S+\.?\s*",
                    "",
                    _clean(match.group(1)),
                    flags=re.I,
                ).strip()
                or None
            )
            break
        node = StateNode(
            level="chapter",
            cite=cite_for(number),
            parent_cite=None,
            sort_key=_sort_key(number),
            heading=heading,
            official_url=f"{ROOT}/{number}/",
            depth=0,
        )
        return Parsed(nodes=[node])

    def _parse_articles(self, unit: FetchUnit, payload: bytes) -> Parsed:
        chapter = re.search(r"(?:^|&)chp=([^&]+)", urlsplit(unit.url).query)
        if chapter is None:
            return Parsed()
        number = chapter.group(1)
        parent = cite_for(number)
        try:
            body = json.loads(payload)["html"]
        except (ValueError, KeyError, TypeError) as err:
            raise ValueError(f"not an article list: {err}") from err
        nodes: list[StateNode] = []
        seen: set[str] = set()
        for block in _ARTICLE_BLOCK.findall(body):
            label = re.search(r"data-article='([^']+)'", block)
            text = re.search(r"&sect;([^<]+)</span>(.*)$", block, re.S)
            if label is None or text is None:
                continue
            article = label.group(1)
            if article in seen:
                continue
            seen.add(article)
            heading = _clean(text.group(2)).strip(" .;:") or None
            num = f"{number}-{article}"
            nodes.append(
                StateNode(
                    level="article",
                    cite=cite_for(num),
                    parent_cite=parent,
                    sort_key=_sort_key(num),
                    heading=heading,
                    official_url=f"{ROOT}/{num}/",
                    depth=1,
                )
            )
        return Parsed(nodes=nodes)

    def _parse_article(self, unit: FetchUnit, payload: bytes) -> Parsed:
        query = urlsplit(unit.url).query
        chapter = re.search(r"(?:^|&)chp=([^&]+)", query)
        article = re.search(r"(?:^|&)art=([^&]+)", query)
        if chapter is None or article is None:
            return Parsed()
        parent = cite_for(f"{chapter.group(1)}-{article.group(1)}")
        try:
            body = json.loads(payload)["html"]
        except (ValueError, KeyError, TypeError) as err:
            raise ValueError(f"not an article: {err}") from err
        nodes: list[StateNode] = []
        sections: list[Section] = []
        heads = [
            (match, number, label)
            for match in _H4.finditer(body)
            if (number := _SECTION_HEAD.match(label := _clean(match.group(1))))
        ]
        for index, (match, number, label) in enumerate(heads):
            end = heads[index + 1][0].start() if index + 1 < len(heads) else len(body)
            cite = cite_for(number.group(1))
            paragraphs = [
                line for part in _LINE_END.split(body[match.end() : end]) if (line := _clean(part))
            ]
            title = label[number.end() :].lstrip(". ").strip()
            if not title and paragraphs and paragraphs[0].lower().startswith("repealed"):
                title = "Repealed"
            title = title or label.lstrip("§ ")
            section = Section(
                cite=cite,
                title=title,
                body="\n".join(paragraphs),
                history=None,
                notes=None,
            )
            nodes.append(
                StateNode(
                    level="section",
                    cite=cite,
                    parent_cite=parent,
                    sort_key=_sort_key(number.group(1)),
                    heading=title,
                    official_url=f"{ROOT}/{number.group(1)}/",
                    depth=2,
                )
            )
            sections.append(section)
        return Parsed(nodes=nodes, sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_CITE, _OF_CODE, _BARE):
            for match in pattern.finditer(text):
                found.add(cite_for(match.group(1)))
        for match in _LIST.finditer(text):
            found.update(cite_for(num) for num in _LIST_NUM.findall(match.group(0)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        return cite.removeprefix("W. Va. Code § ").removeprefix("W. Va. Code ch. ")


CODE = WestVirginiaCode()
