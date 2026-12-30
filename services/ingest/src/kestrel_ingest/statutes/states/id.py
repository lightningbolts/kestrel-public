"""The Idaho Code from the Legislature's own site (K-655, decision 0665).

The title list links each title; a title page links each chapter's HTML index and its whole-chapter
PDF, and the PDF carries the chapter's sections. One PDF per chapter is about 600 requests, not
the 15,000 section pages the site also offers. The "How current is this law?" page states the year
the statutes are current through; that is the stamp that lets an unchanged chapter be skipped.
robots.txt allows `/statutesrules/`, the site carries no bar on reuse, and the text is public law.
Only the statute text is kept; the bracketed source notes are not.

A title page can link a chapter PDF the site has not posted yet (2026's new chapter 44-28 answered
404 on 2026-12-09). Then `fetch_fallback` reads the chapter's index page and each section's own
page, which carry the same text as the PDF, and the parser reads them the same way (K-692).

The cite is `Idaho Code § 67-5909`; a chapter is `Idaho Code tit. 67, ch. 59`. Idaho bill text
writes `Idaho Code § 67-5909`, `section 67-5909, Idaho Code`, and `I.C. § 67-5909`.
"""

from __future__ import annotations

import hashlib
import html
import io
import re
from typing import Any
from urllib.parse import urlsplit

from pypdf import PdfReader

from kestrel_ingest.backfill.rawstore import RawObject
from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://legislature.idaho.gov"
LIST = f"{ROOT}/statutesrules/idstat/"
CURRENT = f"{ROOT}/statutesrules/howcurrentisthislaw"
OFFICIAL = ROOT

_TITLE_LINK = re.compile(r'href="\s*(/statutesrules/idstat/[Tt]itle[0-9A-Za-z]+)\s*"', re.I)
_CHAPTER_LINK = re.compile(
    r'href="\s*(/statutesrules/idstat/Title[0-9A-Za-z]+/T[0-9A-Za-z]+CH[0-9A-Za-z]+)\s*"',
    re.I,
)
_CURRENT_YEAR = re.compile(r"current through the (\d{4})\s+Legislative\s+Session", re.I)

_SECTION = re.compile(r"(?<![\w-])(\d+-\d+[A-Z]?)\.\s+([A-Z][^.]*?)\.[\"”]?\s+")
_TITLE_CHAPTER = re.compile(r"^\s*TITLE\s+(\S+)\s+(.*?)\s+CHAPTER\s+(\S+)\s+(.*?)\s*$", re.I)
_HISTORY = re.compile(r"\s*\[(?:\(|\d+\s*-\s*\d+[A-Za-z]?\s*,)|\s*History:", re.I)

_CITE_NUM = r"\d+\s*-\s*\d+[A-Za-z]?"
# Do not take the first two parts of a three-part number ("31-6" of "31-6-4").
_NOT_LONGER = r"(?!\s*-\s*\d)"
_CODE = re.compile(
    rf"\bIdaho\s+Code\s*,?\s*(?:§+|sections?|secs?\.?)\s*({_CITE_NUM}){_NOT_LONGER}", re.I
)
_SECTION_CODE = re.compile(rf"\bsections?\s+({_CITE_NUM}){_NOT_LONGER}\s*,?\s+Idaho\s+Code\b", re.I)
_IC = re.compile(rf"\bI\.?\s*C\.?\s*§+\s*({_CITE_NUM}){_NOT_LONGER}", re.I)
_BARE = re.compile(rf"\bsections?\s+({_CITE_NUM}){_NOT_LONGER}", re.I)
# The number before the code name, with any subsections in parentheses:
# "(18-4006(3)(c), Idaho Code)".
_BEFORE_CODE = re.compile(
    rf"\b({_CITE_NUM}){_NOT_LONGER}(?:\s*\([^)]*\))*\s*,?\s*Idaho\s+Code\b", re.I
)
# A bill amends a whole chapter: "That Chapter 24, Title 41, Idaho Code".
_CHAPTER_OF_CODE = re.compile(
    r"\bChapter\s+(\d+[A-Za-z]?)\s*,?\s*Title\s+(\d+[A-Za-z]?)\s*,?\s*Idaho\s+Code\b", re.I
)
# A new code section opens with its own number and an all-caps catchline: "37-1603. INGREDIENT
# LIST REQUIREMENTS". A bill's own "Section 1." has no hyphen, so it is never taken.
_HEADER = re.compile(r"(?<!\d)(?<!\d-)(\d+\s*-\s*\d+[A-Za-z]?)\.\s+(?=[A-Z]{2})")


def _clean(text: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())


def _number(text: str) -> str:
    return re.sub(r"\s*-\s*", "-", text)


def title_cite(number: str) -> str:
    return f"Idaho Code tit. {number}"


def chapter_cite(title: str, chapter: str) -> str:
    return f"Idaho Code tit. {title}, ch. {chapter}"


def section_cite(number: str) -> str:
    return f"Idaho Code § {number}"


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(*parts: str) -> str:
    return ".".join(_pad(p) for p in parts)


def _decode(payload: bytes) -> str:
    return payload.decode("utf-8", "replace")


def _pdf_text(payload: bytes) -> str:
    reader = PdfReader(io.BytesIO(payload))
    pages: list[str] = []
    for page in reader.pages:
        lines = (page.extract_text() or "").splitlines()
        # A page's own number, but not a section's that the page breaks after "59" (K-1215).
        while (
            lines
            and re.fullmatch(r"\s*\d+\s*", lines[0])
            and not (len(lines) > 1 and re.match(r"\s*-", lines[1]))
        ):
            lines.pop(0)
        pages.append("\n".join(lines))
    text = "\n".join(pages)
    text = re.sub(r"(?<=[A-Za-z])-\s*\n\s*(?=[A-Za-z])", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([,.;:])", r"\1", text)
    return re.sub(r"(\d)\s*-\s*(\d)", r"\1-\2", text)


_SECTION_PAGE = re.compile(
    r'href="\s*(/statutesrules/idstat/Title[0-9A-Za-z]+/T[0-9A-Za-z]+CH[0-9A-Za-z]+/SECT[0-9A-Za-z-]+)/?\s*"',
    re.I,
)
_PAGE_BODY = re.compile(r'<div class="pgbrk".*?(?=</body>|How current is this law)', re.I | re.S)
_UPPER = re.compile(r"<span[^>]*text-transform:\s*uppercase[^>]*>(.*?)</span>", re.I | re.S)
# A payload built by `fetch_fallback` from section pages, not a PDF.
SECTION_PAGES = b"kestrel:id-section-pages\n"


def _normalize(text: str) -> str:
    text = re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()
    text = re.sub(r"\s+([,.;:])", r"\1", text)
    return re.sub(r"(\d)\s*-\s*(\d)", r"\1-\2", text)


def section_page_text(page: str) -> str:
    """The statute text of one section page, laid out as the chapter PDF's text is."""
    match = _PAGE_BODY.search(page)
    body = match.group(0) if match else ""
    # A catchline is styled upper case on the page and printed upper case in the PDF.
    body = _UPPER.sub(lambda m: html.unescape(m.group(1)).upper(), body)
    return _normalize(html.unescape(re.sub(r"<[^>]+>", " ", body)))


def section_page_urls(index: str) -> list[str]:
    """Each section page a chapter's index page links, in its order, once each."""
    urls: list[str] = []
    for path in _SECTION_PAGE.findall(index):
        url = f"{ROOT}{path}/"
        if url not in urls:
            urls.append(url)
    return urls


def _chapter_from_url(url: str) -> tuple[str, str] | None:
    match = re.search(
        r"/Title([0-9A-Za-z]+)/T[0-9A-Za-z]+CH([0-9A-Za-z]+)\.pdf$",
        urlsplit(url).path,
        re.I,
    )
    return (match.group(1), match.group(2)) if match else None


class IdahoCode:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:id/government"
    abbr = "id"
    name = "Idaho Code"
    short = "Idaho Code"
    prefixes = ("Idaho Code", "I.C.")
    time_zone = "America/Boise"
    home_url = LIST
    source = "id-code"
    hosts = ("legislature.idaho.gov",)

    def _get(self, client: object, url: str) -> str:
        raw = client.get(url)  # type: ignore[attr-defined]
        if raw is None:
            return ""
        payload = getattr(raw, "payload", raw)
        return payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)

    def plan(self, client: object) -> list[FetchUnit]:
        landing = self._get(client, LIST)
        titles = sorted(
            {
                match.group(1).rsplit("/", 1)[-1].removeprefix("Title").removeprefix("title")
                for match in _TITLE_LINK.finditer(landing)
            },
            key=_sort_key,
        )
        if not titles:
            raise RuntimeError(f"no titles on {LIST}")
        stamp = None
        if match := _CURRENT_YEAR.search(_clean(self._get(client, CURRENT))):
            stamp = match.group(1)

        units: list[FetchUnit] = []
        for title in titles:
            title_url = f"{ROOT}/statutesrules/idstat/Title{title}"
            for path in _CHAPTER_LINK.findall(self._get(client, title_url)):
                token = path.rsplit("/", 1)[-1]
                chapter_match = re.search(r"CH([0-9A-Za-z]+)$", token, re.I)
                if chapter_match is None:
                    continue
                chapter = chapter_match.group(1)
                pdf = f"{ROOT}/wp-content/uploads/statutesrules/idstat/Title{title}/{token}.pdf"
                units.append(
                    FetchUnit(
                        url=pdf,
                        kind="chapter",
                        stamp=stamp,
                        group=chapter_cite(title, chapter),
                        sort=int(title),
                    )
                )
        return units

    def fetch_fallback(self, unit: FetchUnit, loader: Any) -> RawObject | None:
        """A chapter whose PDF is missing, read from its index page and its section pages.

        Every page goes through `loader.get`, so it is stored before it is parsed (rule 3) and
        a load-only run reads the stored pages. The parser gets the section texts in the
        index's order, the first with its title and chapter heading; the raw id is the index
        page's.
        """
        from_url = _chapter_from_url(unit.url)
        if unit.kind != "chapter" or from_url is None:
            return None
        title, chapter = from_url
        index = loader.get(f"{ROOT}/statutesrules/idstat/Title{title}/T{title}CH{chapter}/")
        if index is None:
            return None
        texts: list[str] = []
        for url in section_page_urls(_decode(index.payload)):
            page = loader.get(url)
            if page is None:
                return None  # the loader recorded the error: the chapter is incomplete
            text = section_page_text(_decode(page.payload))
            if texts and (first := _SECTION.search(text)):
                text = text[first.start() :]  # one title and chapter heading, at the top
            texts.append(text)
        if not texts:
            return None
        payload = SECTION_PAGES + " ".join(texts).encode()
        return RawObject(index.id, unit.url, hashlib.sha256(payload).digest(), payload)

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind != "chapter":
            raise ValueError(f"{unit.kind}: unknown unit")
        from_url = _chapter_from_url(unit.url)
        if from_url is None:
            return Parsed()
        title_number, chapter_number = from_url
        if payload.startswith(SECTION_PAGES):
            text = _decode(payload[len(SECTION_PAGES) :])
        else:
            text = _pdf_text(payload)
        matches = list(_SECTION.finditer(text))
        if not matches:
            return Parsed()

        prefix = text[: matches[0].start()]
        title_heading = None
        chapter_heading = None
        if match := _TITLE_CHAPTER.match(prefix):
            title_number = match.group(1) or title_number
            title_heading = match.group(2).strip() or None
            chapter_number = match.group(3) or chapter_number
            chapter_heading = match.group(4).strip() or None

        nodes: list[StateNode] = [
            StateNode(
                level="title",
                cite=title_cite(title_number),
                parent_cite=None,
                sort_key=_sort_key(title_number),
                heading=title_heading,
                official_url=f"{ROOT}/statutesrules/idstat/Title{title_number}",
                depth=0,
            ),
            StateNode(
                level="chapter",
                cite=chapter_cite(title_number, chapter_number),
                parent_cite=title_cite(title_number),
                sort_key=_sort_key(title_number, chapter_number),
                heading=chapter_heading,
                official_url=(
                    f"{ROOT}/statutesrules/idstat/Title{title_number}/"
                    f"T{title_number}CH{chapter_number}"
                ),
                depth=1,
            ),
        ]
        sections: list[Section] = []
        for index, match in enumerate(matches):
            number = match.group(1)
            heading = match.group(2).strip()
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            body = text[match.end() : end].strip()
            history = None
            if history_match := _HISTORY.search(body):
                history = body[history_match.start() :].strip() or None
                body = body[: history_match.start()].strip()
            cite = section_cite(number)
            nodes.append(
                StateNode(
                    level="section",
                    cite=cite,
                    parent_cite=chapter_cite(title_number, chapter_number),
                    sort_key=_sort_key(*number.split("-")),
                    heading=heading,
                    official_url=(
                        f"{ROOT}/statutesrules/idstat/Title{title_number}/"
                        f"T{title_number}CH{chapter_number}/SECT{number}"
                    ),
                    depth=2,
                )
            )
            sections.append(
                Section(
                    cite=cite,
                    title=heading,
                    body=body,
                    history=history,
                    notes=None,
                )
            )
        return Parsed(nodes=nodes, sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (_CODE, _SECTION_CODE, _IC, _BARE, _BEFORE_CODE, _HEADER):
            for match in pattern.finditer(text):
                found.add(section_cite(_number(match.group(1))))
        for match in _CHAPTER_OF_CODE.finditer(text):
            found.add(chapter_cite(match.group(2), match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        suffix = cite.removeprefix("Idaho Code ")
        if suffix.startswith("tit. "):
            rest = suffix.removeprefix("tit. ")
            if ", ch. " in rest:
                title, chapter = rest.split(", ch. ", 1)
                return f"{title}-ch{chapter}"
            return rest
        return suffix.removeprefix("§ ")


CODE = IdahoCode()
