"""The Hawaii Revised Statutes from the Legislature's own data site (K-669, decision 0675).

`data.capitol.hawaii.gov/hrscurrent/` is a plain directory listing of the current HRS: one folder
per volume, one folder per chapter (`HRS0431`), and one HTML page per section
(`HRS_0431-0010C-0301.htm`) with the file's date and time in the listing beside it. A chapter's own
listing carries the chapter page (`HRS_0431-.htm`: the chapter heading, its articles, and every
section heading) and its section pages, so a chapter costs one listing, one chapter page, and its
sections. The listing's date is the change marker: a chapter whose newest file date still matches
the stored stamp is not read again, and a re-run of an unchanged code costs the listings only.

robots.txt allows every path but the ASP.NET `.axd` handlers, and the Legislature's privacy
statement raises no bar on reading the site (decision 0675); the statutes are public law. Only the
statute text is kept: the section pages carry cross-reference, case, and law-journal notes in
`XNotes` blocks and a bracketed history at the end of the text, and all of them are dropped.

The cite is `Haw. Rev. Stat. § 431:10C-301`, and the chapter part keeps its colon, so a section of
chapter 46 sits under `Haw. Rev. Stat. ch. 46` and one of chapter 431's article 10C under
`Haw. Rev. Stat. ch. 431:10C` (bills write "Chapter 431:10C, Hawaii Revised Statutes"). The HRS
prints a division, title, or subtitle heading only on the page where that part begins, so a chapter
page does not reliably name its title; the chapter is the root of its own tree, the article-headed
parts of the larger insurance chapters hang beneath it, and sections hang beneath those.
"""

from __future__ import annotations

import html
import re
from typing import Any

from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

ROOT = "https://data.capitol.hawaii.gov/hrscurrent/"
OFFICIAL = "https://www.capitol.hawaii.gov/hrsall/"
SHORT = "Haw. Rev. Stat."

# One row of an IIS directory listing: the date, the time, a size or "<dir>", and the link.
_ROW = re.compile(
    r"(\d{1,2}/\d{1,2}/\d{4})\s+(\d{1,2}:\d{2}\s*[AP]M)\s+(?:&lt;dir&gt;|[\d,]+)\s+"
    r'<A HREF="([^"]+)">([^<]+)</A>',
    re.I,
)
_CHAPTER_DIR = re.compile(r"^HRS([0-9]+[A-Z]?)$", re.I)
_CHAPTER_FILE = re.compile(r"^HRS_([0-9]+[A-Z]?)-\.htm$", re.I)
_SECTION_FILE = re.compile(r"^HRS_([0-9]+[A-Z]?)-[0-9][0-9A-Za-z_.-]*\.htm$", re.I)
_CHAPTER_PATH = re.compile(r"/HRS([0-9]+[A-Z]?)/", re.I)

_PARA = re.compile(r"<p\b([^>]*)>(.*?)</p>", re.I | re.S)
_CENTER = re.compile(r"""align\s*=\s*["']?center""", re.I)
_BOLD = re.compile(r"<b>(.*?)</b>", re.I | re.S)
_TAG = re.compile(r"<[^>]+>")
_HEADING = re.compile(
    r"^(DIVISION|TITLE|SUBTITLE|CHAPTER|ARTICLE)\s+([0-9][0-9A-Za-z]*(?::[0-9A-Za-z]+)?)\.?\s*(.*)$",
    re.I,
)
# A section line of a chapter page: "46-1 Meeting place of council", "431:10C-301 Required ...".
_ENTRY = re.compile(
    r"^([0-9][0-9A-Za-z]*(?::[0-9A-Za-z]+)?)-([0-9]+(?:\.[0-9]+)*[A-Za-z]?)(?:\s+(.*))?$"
)
# A section page's heading: "§46-1  Meeting place of council.", or "[§1-4.5]  Cession ...".
_SECTION_HEAD = re.compile(
    r"^\[?\s*§{1,2}\s*([0-9][0-9A-Za-z]*(?::[0-9A-Za-z]+)?-[0-9]+(?:\.[0-9]+)*[A-Za-z]?)"
    r"\s*\]?\s*(.*)$"
)
# The bracketed history that ends a section's text: "[L 1892, c 57, §5; ... HRS §1-1]".
_HISTORY = re.compile(r"\s*\[(?:L|RL|Supp|HRS|Sp|am)\b[^\[\]]*\]\s*$")
# The editorial notes that follow a section's text; they are not statute text.
_NOTES = re.compile(r'class="XNotes', re.I)

# The forms a Hawaii Revised Statutes cite takes in bill text: "Section 141-3, Hawaii Revised
# Statutes" and "Chapter 431:10C, Hawaii Revised Statutes". A bare "section 152-4" inside amended
# text is a cross-reference, not the subject of the bill, so only a cite that names the code
# counts; that also keeps a bill's own "SECTION 2." out (a section number has a hyphen).
_CODE = r"(?:Hawaii\s+Revised\s+Statutes|Haw\.\s*Rev\.\s*Stat\.|H\.\s*R\.\s*S\.|HRS)"
_STATUTES = rf"(?:the\s+)?{_CODE}"
_SECTION_NUMBER = r"\d[0-9]*[A-Z]?(?::[0-9]+[A-Z]?)?-\d[0-9]*[A-Z]?(?:\.[0-9]+)*"
_CHAPTER_NUMBER = r"\d[0-9]*[A-Z]?(?::[0-9]+[A-Z]?)?"
# A list of sections before the code name: "sections 141-3 and 141-4, Hawaii Revised Statutes".
# The list is atomic so a long one is matched once, never retried (decision 0618).
_SECTION_LIST = (
    rf"(?>{_SECTION_NUMBER}"
    rf"(?:\s*(?:,\s*(?:and\s+|or\s+)?|and\s+|or\s+|through\s+|to\s+){_SECTION_NUMBER})*)"
)
_NUMBER = re.compile(_SECTION_NUMBER)
_SECTION = re.compile(
    rf"\b[Ss]ections?\s+({_SECTION_LIST})\s*,?\s*(?:of\s+)?{_STATUTES}(?![A-Za-z])"
)
_CHAPTER = re.compile(
    rf"\b[Cc]hapters?\s+({_CHAPTER_NUMBER})\s*,?\s*(?:of\s+)?{_STATUTES}(?![A-Za-z])"
)
_SYMBOL = re.compile(rf"\b{_CODE}\s*§{{1,2}}\s*({_SECTION_NUMBER})\b")
# Inside the code's own text a cross-reference is bare: "section 431:10C-304", "chapter 91".
_BARE_SECTION = re.compile(rf"\b[Ss]ections?\s+({_SECTION_LIST})\b(?![A-Za-z])")
_BARE_CHAPTER = re.compile(rf"\b[Cc]hapters?\s+({_CHAPTER_NUMBER})\b(?![A-Za-z])")


def _clean(text: str) -> str:
    text = html.unescape(_TAG.sub(" ", text))
    text = text.translate({0x2010: "-", 0x2011: "-"})
    return " ".join(text.split())


def _heading_text(lines: list[str]) -> str | None:
    text = " ".join(part for part in lines if part).strip()
    return text.strip(" .;:") or None


def chapter_cite(number: str) -> str:
    return f"{SHORT} ch. {number}"


def cite_for(number: str) -> str:
    """The canonical cite for a section number (`431:10C-301`) or a chapter (`46`)."""
    return f"{SHORT} § {number}" if "-" in number else chapter_cite(number)


def _chapter_of(number: str) -> str:
    """The citable chapter of a section number: `46-1` -> `46`, `431:10C-301` -> `431:10C`."""
    prefix, sep, _section = number.rpartition("-")
    return prefix.upper() if sep else number.upper()


def _pad(part: str) -> str:
    match = re.match(r"(\d+)(.*)", part)
    return f"{int(match.group(1)):04d}{match.group(2)}" if match else part


def _sort_key(number: str) -> str:
    return ".".join(_pad(part) for part in re.split(r"[:.-]", number) if part)


def _unpad(part: str) -> str:
    """`0001` as `1` and `0302A` as `302A`: the padding a folder name carries."""
    return re.sub(r"^0+(?=\d)", "", part)


def _stamp(date_text: str, time_text: str) -> str:
    """The listing's date and time as "YYYY-MM-DD HH:MM", the chapter's change marker."""
    month, day, year = (int(part) for part in date_text.split("/"))
    clock, meridiem = " ".join(time_text.split()).split()
    hour, minute = (int(part) for part in clock.split(":"))
    if meridiem.upper() == "PM" and hour != 12:
        hour += 12
    elif meridiem.upper() == "AM" and hour == 12:
        hour = 0
    return f"{year:04d}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}"


class HawaiiRevisedStatutes:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:hi/government"
    abbr = "hi"
    name = "Hawaii Revised Statutes"
    short = SHORT
    prefixes = ("Haw. Rev. Stat.", "HRS", "Hawaii Revised Statutes")
    time_zone = "Pacific/Honolulu"
    home_url = OFFICIAL
    source = "hi-hrs"
    hosts = ("data.capitol.hawaii.gov",)

    def plan(self, client: Any) -> list[FetchUnit]:
        """Every chapter's page and section pages, stamped with the chapter folder's newest date."""
        root = self._page(client, ROOT)
        volumes = [self._url(href) for href, name in self._links(root) if name.startswith("Vol")]
        if not volumes:
            raise RuntimeError(f"no volumes under {ROOT}")

        units: list[FetchUnit] = []
        for volume in volumes:
            for href, name in self._links(self._page(client, volume)):
                chapter = _CHAPTER_DIR.match(name)
                if chapter is None:
                    continue
                number = _unpad(chapter.group(1))
                page_url = self._url(href)
                rows = list(_ROW.finditer(self._page(client, page_url)))
                chapter_page: str | None = None
                sections: list[str] = []
                stamps: list[str] = []
                for row in rows:
                    file_name = row.group(4)
                    if not file_name.lower().endswith(".htm") or file_name.lower().endswith(".txt"):
                        continue
                    file_url = self._url(row.group(3))
                    if _CHAPTER_FILE.match(file_name) is not None:
                        chapter_page = file_url
                        stamps.append(_stamp(row.group(1), row.group(2)))
                    elif _SECTION_FILE.match(file_name) is not None:
                        sections.append(file_url)
                        stamps.append(_stamp(row.group(1), row.group(2)))
                if not sections and chapter_page is None:
                    continue
                stamp = max(stamps) if stamps else None
                group = chapter_cite(number)
                sort = int(re.match(r"\d+", number).group(0))  # type: ignore[union-attr]
                if chapter_page is not None:
                    units.append(
                        FetchUnit(
                            url=chapter_page,
                            kind="chapter",
                            stamp=stamp,
                            group=group,
                            sort=sort,
                        )
                    )
                for section_url in sections:
                    units.append(
                        FetchUnit(
                            url=section_url,
                            kind="section",
                            stamp=stamp,
                            group=group,
                            sort=sort,
                        )
                    )
        if not units:
            raise RuntimeError(f"no chapters under {ROOT}")
        return units

    @staticmethod
    def _url(href: str) -> str:
        return "https://data.capitol.hawaii.gov" + href if href.startswith("/") else href

    @staticmethod
    def _links(page: str) -> list[tuple[str, str]]:
        return [
            (row.group(3), row.group(4).strip("/"))
            for row in _ROW.finditer(page)
            if row.group(3).endswith("/")
        ]

    @staticmethod
    def _page(client: Any, url: str) -> str:
        raw = client.get(url)
        if raw is None:
            raise RuntimeError(f"no page at {url}")
        payload = getattr(raw, "payload", raw)
        return payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind == "chapter":
            return self._parse_chapter(unit, payload)
        if unit.kind == "section":
            return self._parse_section(unit, payload)
        raise ValueError(f"{unit.kind}: unknown unit")

    def _parse_chapter(self, unit: FetchUnit, payload: bytes) -> Parsed:
        """The chapter, and each article-headed part of it, as chapter nodes."""
        page = payload.decode("utf-8", "replace")
        found = _CHAPTER_PATH.search(unit.url)
        number = _unpad(found.group(1)) if found is not None else None

        items: list[tuple[str, int, str, str, list[str]]] = []
        for para in _PARA.finditer(page):
            text = _clean(para.group(2))
            if not text:
                continue
            if _CENTER.search(para.group(1)):
                head = _HEADING.match(text)
                if head is not None:
                    items.append(
                        (
                            "heading",
                            para.start(),
                            head.group(1).upper(),
                            head.group(2),
                            [head.group(3).strip()],
                        )
                    )
                elif items and items[-1][0] == "heading":
                    items[-1][4].append(text)
                continue
            entry = _ENTRY.match(text)
            if entry is not None:
                items.append(("section", para.start(), entry.group(1), entry.group(2), []))

        chapter_at: int | None = None
        chapter_heading: str | None = None
        for index, item in enumerate(items):
            if item[0] != "heading" or item[2] != "CHAPTER":
                continue
            if number is not None and item[3].lower() != number.lower():
                continue
            heading = _heading_text(item[4])
            if heading is not None and heading.startswith("[OLD]"):
                continue
            chapter_at, chapter_heading = index, heading
        if chapter_at is None or number is None:
            return Parsed()

        root = chapter_cite(number)
        nodes: list[StateNode] = [
            StateNode(
                level="chapter",
                cite=root,
                parent_cite=None,
                sort_key=_sort_key(number),
                heading=chapter_heading,
                official_url=unit.url,
                depth=0,
            )
        ]
        seen: set[str] = set()
        article_at: int | None = None
        for index in range(chapter_at + 1, len(items)):
            item = items[index]
            if item[0] == "heading":
                if item[2] == "ARTICLE":
                    heading = _heading_text(item[4])
                    article_at = (
                        None if (heading is not None and heading.startswith("[OLD]")) else index
                    )
                continue
            part = item[2].split(":")[-1].upper()
            prefix = item[2].upper()
            if prefix == number.upper() or prefix in seen:
                continue
            article = items[article_at] if article_at is not None else None
            if article is not None and part != article[3].upper():
                article = None
            seen.add(prefix)
            heading = _heading_text(article[4]) if article is not None else chapter_heading
            nodes.append(
                StateNode(
                    level="chapter",
                    cite=chapter_cite(prefix),
                    parent_cite=root,
                    sort_key=_sort_key(prefix),
                    heading=heading,
                    official_url=unit.url,
                    depth=1,
                )
            )
        return Parsed(nodes=nodes)

    def _parse_section(self, unit: FetchUnit, payload: bytes) -> Parsed:
        """One section page: its heading, its text, and the history and notes left out."""
        page = payload.decode("utf-8", "replace")
        paragraphs = list(_PARA.finditer(page))
        start = None
        number = heading = ""
        tail = ""
        for index, para in enumerate(paragraphs):
            bold = _BOLD.search(para.group(2))
            if bold is None:
                continue
            label = _clean(bold.group(1))
            head = _SECTION_HEAD.match(label)
            if head is None:
                continue
            start = index
            number = head.group(1)
            heading = head.group(2).strip(" .;:")
            tail = para.group(2)[bold.end() :]
            break
        if start is None:
            return Parsed()
        cite = cite_for(number)
        parent = chapter_cite(_chapter_of(number))
        lines: list[str] = []
        tail = tail.lstrip(" .;:\u00a0")
        if tail:
            lines.append(_clean(tail))
        for para in paragraphs[start + 1 :]:
            if _NOTES.search(para.group(1)):
                break
            if _CENTER.search(para.group(1)):
                break
            text = _clean(para.group(2))
            if text:
                lines.append(text)
        body = "\n".join(lines)
        body = _HISTORY.sub("", body).strip()
        # A repealed section prints only its history ("L 2001, c 55, §31.") after the heading.
        if not body or re.match(r"^L\s+\d{4}\b", body):
            body = ""
        node = StateNode(
            level="section",
            cite=cite,
            parent_cite=parent,
            sort_key=_sort_key(number),
            heading=heading or None,
            official_url=unit.url,
            depth=2 if ":" in number else 1,
        )
        sections = (
            [Section(cite=cite, title=heading, body=body, history=None, notes=None)] if body else []
        )
        return Parsed(nodes=[node], sections=sections)

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()
        for match in _SECTION.finditer(text):
            found.update(cite_for(number) for number in _NUMBER.findall(match.group(1)))
        for match in _CHAPTER.finditer(text):
            found.add(chapter_cite(match.group(1)))
        for match in _SYMBOL.finditer(text):
            found.add(cite_for(match.group(1)))
        return found

    def reference_cites(self, body: str) -> set[str]:
        """The code's own cross-references: it writes them bare ("section 431:10C-304")."""
        found = self.cites_in_text(body)
        for match in _BARE_SECTION.finditer(body):
            found.update(cite_for(number) for number in _NUMBER.findall(match.group(1)))
        for match in _BARE_CHAPTER.finditer(body):
            found.add(chapter_cite(match.group(1)))
        return found

    def path_slug(self, cite: str) -> str:
        for prefix in (f"{SHORT} § ", f"{SHORT} ch. ", SHORT):
            if cite.startswith(prefix):
                return cite[len(prefix) :].strip()
        return cite


CODE = HawaiiRevisedStatutes()
