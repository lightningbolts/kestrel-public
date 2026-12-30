"""The Illinois Compiled Statutes from the General Assembly (K-658).

The ILGA file repository (`ftp.ilga.gov/ILCS/`) has one small HTML file per section, but it also
offers no whole-act file. The public site's own `Legislation/ILCS/details?...&ChapAct=FullText`
page returns a whole act in one HTML answer, which is the cheapest official free bulk form: one
request per act (about 2,800 requests at the site's 10-second Crawl-delay) instead of about 80,000
section files. The page is the public statute text; annotations and source notes are dropped.

The cite is ``775 ILCS 5/2-101``; an act is ``775 ILCS 5`` and a chapter is ``775 ILCS``. The
site's robots.txt allows the ILCS pages, asks for 10 seconds between requests, and points
automated readers at the file repository (which this adapter reads only through the whole-act
pages it offers). The ILCS are public law.
"""

from __future__ import annotations

import html
import re
from urllib.parse import quote, urlsplit

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://www.ilga.gov"
CHAPTERS = f"{ROOT}/legislation/ILCS/Chapters"
ACTS = f"{ROOT}/legislation/ILCS/Acts"
DETAILS = f"{ROOT}/legislation/ILCS/details"
OFFICIAL = f"{ROOT}/legislation/ILCS/Chapters"

_CHAPTER_LINK = re.compile(
    r'<a[^>]+href="([^"]*Acts\?ChapterID=(\d+)[^"]*)"[^>]*>(.*?)</a>', re.I | re.S
)
_ACT_LINK = re.compile(r'<a[^>]+href="[^"]*Articles\?ActID=(\d+)[^"]*"[^>]*>(.*?)</a>', re.I | re.S)
_ACT_TEXT = re.compile(r"^\s*(\d{1,4})\s*ILCS\s*(\d+(?:\.\d+)?)/\s*(.*?)\s*$", re.I | re.S)
_TITLE = re.compile(r"<title>\s*Illinois General Assembly\s*-\s*(.*?)</title>", re.I | re.S)
_MARKER = re.compile(r"\((\d{1,4})\s+ILCS\s+(\d+(?:\.\d+)?)/([^)<]*?)\)", re.I)
# What the page prints between a section's cite and its "Sec.": "(from Ch. 48, par. 1004)", "(was
# 720 ILCS 5/9-1)", "(Text of Section before amendment by P.A. 104-12)". Most older sections have
# one, and without this they were left out of the code (K-1215). While an amendment waits, the text
# in force is printed first and the later one after its "(Source:", where the body ends.
_NOTES = r"(?:\((?:[^()]|\([^()]*\))*\)\s*)*"
_SEC = re.compile(rf"^\s*{_NOTES}Sec\.\s*([A-Za-z0-9.\-]+)\.\s*", re.I)
_ARTICLE = re.compile(r"^\s*ARTICLE\s+([A-Za-z0-9.\-]+)\.?\s*", re.I)
_TAG = re.compile(r"<[^>]+>")
_BREAK = re.compile(r"<br\s*/?>|</p\s*>|</div\s*>|</center\s*>|</tr\s*>|</table\s*>", re.I)

_ILCS = re.compile(r"\b(\d{1,4})\s+ILCS\s+(\d+(?:\.\d+)?)/([A-Za-z0-9.\-]+)", re.I)
_NAME = re.compile(r"\b(?:Section|Sec\.)\s+([A-Za-z0-9.\-]+)\s+of\s+the\s+(.+?)\s+Act\b", re.I)

_ACTS: dict[str, str] = {
    "illinois human rights act": "775 ILCS 5",
    "human rights act": "775 ILCS 5",
    "religious freedom restoration act": "775 ILCS 35",
    "illinois religious freedom restoration act": "775 ILCS 35",
}


def _normalize(text: str) -> str:
    text = text.lower().replace("&", " and ")
    text = re.sub(r"[.'’,]", "", text)
    return " ".join(text.split())


_ACT_NAMES = {_normalize(name): cite for name, cite in _ACTS.items()}


def cite_for(chapter: str, act: str, section: str | None = None) -> str:
    base = f"{int(chapter)} ILCS {act}"
    return f"{base}/{section}" if section else base


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _section_sort(chapter: str, act: str, section: str) -> str:
    parts = re.split(r"[-.]", section)
    padded = "-".join(_pad(part) for part in parts)
    return f"{int(chapter):04d}.{int(act):04d}.{padded}"


def _act_sort(chapter: str, act: str) -> str:
    return f"{int(chapter):04d}.{int(act):04d}"


class IllinoisCompiledStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:il/government"
    abbr = "il"
    name = "Illinois Compiled Statutes"
    short = "ILCS"
    prefixes = ("ILCS", "Illinois Compiled Statutes")
    time_zone = "America/Chicago"
    home_url = CHAPTERS
    source = "il-ilcs"
    hosts = ("www.ilga.gov",)

    def plan(self, client: object) -> list[FetchUnit]:
        """One whole-act page per act, listed by chapter."""
        raw = client.get(CHAPTERS)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no chapter list at {CHAPTERS}")
        chapters = _chapter_links(_payload(raw))
        if not chapters:
            raise RuntimeError(f"no chapters on {CHAPTERS}")
        units: list[FetchUnit] = []
        for chapter_id, url in chapters.items():
            listing = client.get(url)  # type: ignore[attr-defined]
            if listing is None:
                raise RuntimeError(f"no act list at {url}")
            for act_id, text in _act_links(_payload(listing)):
                act = _ACT_TEXT.match(text)
                if act is None:
                    continue
                number, act_number, name = act.groups()
                query = f"ActID={act_id}&ChapterID={chapter_id}&ChapAct=FullText"
                units.append(
                    FetchUnit(
                        url=f"{DETAILS}?{query}",
                        kind="act::" + " ".join(f"{number} ILCS {act_number}/ {name}".split()),
                        group=cite_for(number, act_number),
                        sort=int(act_number.split(".")[0]),
                    )
                )
        if not units:
            raise RuntimeError("no acts on the Illinois chapter pages")
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        kind, _, heading = unit.kind.partition("::")
        if kind != "act":
            raise ValueError(f"{unit.kind}: unknown unit")
        page = payload.decode("utf-8", "replace")
        chapter, act, act_heading = _act_from_page(page, unit.url, heading)
        if chapter is None or act is None:
            return Parsed()
        chapter_cite = f"{int(chapter)} ILCS"
        act_cite = cite_for(chapter, act)
        nodes: list[StateNode] = [
            StateNode(
                level="chapter",
                cite=chapter_cite,
                parent_cite=None,
                sort_key=f"{int(chapter):04d}",
                heading=None,
                official_url=f"{CHAPTERS}",
                depth=0,
            ),
            StateNode(
                level="part",
                cite=act_cite,
                parent_cite=chapter_cite,
                sort_key=_act_sort(chapter, act),
                heading=act_heading,
                official_url=unit.url,
                depth=1,
            ),
        ]
        sections: list[Section] = []
        current_parent = act_cite
        markers = _heads(page)
        for index, marker in enumerate(markers):
            end = markers[index + 1].start() if index + 1 < len(markers) else len(page)
            label = (marker.group(3) or "").strip()
            if label.lower().startswith("art"):
                text = _html_to_text(page[marker.end() : end])
                article = _ARTICLE.match(text)
                if article is None:
                    continue
                title = _article_heading(text[article.end() :])
                number = article.group(1)
                current_parent = f"{act_cite}/Art. {number}"
                nodes.append(
                    StateNode(
                        level="article",
                        cite=current_parent,
                        parent_cite=act_cite,
                        sort_key=f"{_act_sort(chapter, act)}.art.{_pad(number)}",
                        heading=title,
                        official_url=unit.url,
                        depth=2,
                    )
                )
                continue
            if not re.fullmatch(r"[A-Za-z0-9.\-]+", label):
                continue
            segment = _html_to_text(page[marker.end() : end])
            sec = _SEC.match(segment)
            if sec is None:
                continue
            number = sec.group(1)
            rest = segment[sec.end() :]
            cite = f"{act_cite}/{number}"
            title, body = _heading_and_body(rest)
            if not body:
                continue
            nodes.append(
                StateNode(
                    level="section",
                    cite=cite,
                    parent_cite=current_parent,
                    sort_key=_section_sort(chapter, act, number),
                    heading=title,
                    official_url=unit.url,
                    depth=3 if current_parent != act_cite else 2,
                )
            )
            sections.append(
                Section(cite=cite, title=title or "", body=body, history=None, notes=None)
            )
        if not sections:
            return Parsed()
        return Parsed(nodes=nodes, sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for match in _ILCS.finditer(text):
            found.add(cite_for(match.group(1), match.group(2), match.group(3)))
        for match in _NAME.finditer(text):
            cite = _ACT_NAMES.get(_normalize(match.group(2)))
            if cite:
                found.add(f"{cite}/{match.group(1)}")
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        return cite.replace(" ILCS ", "-").replace("/", "-")


def _payload(raw: object) -> str:
    payload = getattr(raw, "payload", raw)
    return payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)


def _chapter_links(page: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for href, chapter_id, _text in _CHAPTER_LINK.findall(page):
        # The page writes the chapter name into the query with raw spaces and HTML entities
        # ("Chapter=GENERAL PROVISIONS"); a request line cannot carry them (K-683).
        href = quote(html.unescape(href), safe=":/?&=%#+,;")
        found.setdefault(chapter_id, ROOT + href if href.startswith("/") else href)
    return found


def _act_links(page: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for act_id, raw in _ACT_LINK.findall(page):
        text = " ".join(html.unescape(_TAG.sub(" ", raw)).split())
        out.append((act_id, text))
    return out


def _act_from_page(page: str, url: str, heading: str) -> tuple[str | None, str | None, str | None]:
    act = _ACT_TEXT.match(heading) if heading else None
    if act is None:
        title = _TITLE.search(page)
        if title is not None:
            label = " ".join(html.unescape(_TAG.sub(" ", title.group(1))).split())
            act = _ACT_TEXT.match(label)
    if act is None:
        query = urlsplit(url).query
        chapter = re.search(r"(?:^|&)ActID=(\d+)", query)
        del chapter
        return None, None, None
    number, act_number, name = act.groups()
    return number, act_number, name.strip() or None


def _html_to_text(fragment: str) -> str:
    text = html.unescape(_TAG.sub("", _BREAK.sub("\n", fragment)))
    lines: list[str] = []
    for line in text.splitlines():
        stripped = " ".join(line.replace("\xa0", " ").split())
        if not stripped:
            continue
        if lines and lines[-1].endswith("-"):
            lines[-1] = lines[-1][:-1] + stripped
        else:
            lines.append(stripped)
    value = " ".join(lines)
    value = re.split(r"\(Source:", value, maxsplit=1)[0]
    return value.strip()


def _heading_and_body(rest: str) -> tuple[str | None, str]:
    text = " ".join(rest.split())
    period = text.find(". ")
    if 0 < period <= 220:
        heading = text[:period].strip(" .;:")
        return heading or None, text[period + 2 :].strip()
    return None, text


def _heads(page: str) -> list[re.Match[str]]:
    """The cites that open a section or an article. The law's own text cites sections the same way,
    "(720 ILCS 5/46-4)", and taking one of those for an opening cut the text off there (K-1215)."""
    found = []
    for marker in _MARKER.finditer(page):
        label = (marker.group(3) or "").strip().lower()
        opens = label.endswith("heading") or label.startswith("art")
        if opens or _SEC.match(_plain(page[marker.end() : marker.end() + 3000])):
            found.append(marker)
    return found


def _plain(fragment: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", fragment)).split())


def _article_heading(rest: str) -> str | None:
    text = " ".join(rest.split())
    first = text.split(".", 1)[0]
    return first.strip(" .;:") or None


CODE = IllinoisCompiledStatutes()
