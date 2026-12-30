"""Louisiana: the Louisiana Administrative Code and the Louisiana Register from the Office of
the State Register's Word files (K-973, decision 0870).

LAC 1:I.§315 lets anyone reproduce the text of rules, but not the authority notes, historical
notes, tables of contents, or other apparatus without the Office's written consent. Kestrel
therefore stores the rule text and headings only: no authority or historical note, and no
register preamble or summary. A filing keeps its facts (kind, agency, dates, cited sections).

The code is one file per title or volume of a title, each re-read only when its Last-Modified
changed. The tree is title 'LAC 1', part 'LAC 1:I', chapter 'LAC 1:I ch. 1', section
'LAC 1:I.101'.
"""

from __future__ import annotations

import html
import re
from calendar import month_name
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from urllib.parse import urljoin

from kestrel_ingest.rules import docx, state, store
from kestrel_ingest.rules.text import first_date, scrub, scrub_body, written_dates, written_time

CODE = state.Code(
    code="lac",
    jurisdiction_id=state.jurisdiction("la"),
    name="Louisiana Administrative Code",
    short="LAC",
    adapter="la-lac",
    zone="America/Chicago",
    home="https://www.doa.la.gov/doa/osr/louisiana-administrative-code/",
)
REGISTER = state.Code(
    code="lac",
    jurisdiction_id=CODE.jurisdiction_id,
    name=CODE.name,
    short=CODE.short,
    adapter="la-register",
    zone=CODE.zone,
    home=CODE.home,
)
REGISTER_PAGE = "https://www.doa.la.gov/doa/osr/louisiana-register/"
_CODE_FILE = re.compile(r"^(\d{2})(?:v[\d-]+)?\.docx$")
_ISSUE_FILE = re.compile(r"^(\d{2})(0[1-9]|1[0-2])\.docx$")
_PART = re.compile(r"^Part\s+([IVXLC]+)\.\s*(.*)$")
_CHAPTER = re.compile(r"^Chapter\s+(\d+[A-Z]?)\.\s*(.*)$")
_SECTION = re.compile(r"^§\s*(\d+[A-Z]?)\.\s*(.*)$")
_NOTE = re.compile(r"^(?:AUTHORITY NOTE|HISTORICAL NOTE)")


class LaParseError(ValueError):
    pass


def links(payload: bytes, base: str, name: re.Pattern[str]) -> dict[str, str]:
    """The Word files a page links, by file name."""
    text = payload.decode("utf-8", "replace")
    if "</html>" not in text.lower():
        raise LaParseError("page cut off")
    out: dict[str, str] = {}
    for href in re.findall(r'href="([^"]+\.docx)"', text):
        url = urljoin(base, html.unescape(href))
        filename = url.rsplit("/", 1)[-1]
        if name.match(filename):
            out.setdefault(filename, url)
    if not out:
        raise LaParseError("no files")
    return out


_ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}


def roman(text: str) -> int:
    total = 0
    for i, ch in enumerate(text):
        value = _ROMAN[ch]
        total += -value if i + 1 < len(text) and _ROMAN[text[i + 1]] > value else value
    return total


@dataclass
class Section:
    number: str
    title: str
    body: list[str] = field(default_factory=list)


@dataclass
class Chapter:
    part: str
    number: str
    name: str
    sections: list[Section] = field(default_factory=list)


@dataclass
class Title:
    number: int
    name: str
    parts: dict[str, str]
    chapters: list[Chapter]


def parse_code(payload: bytes, title_number: int) -> Title:
    """One code file's parts, chapters, and sections, from its paragraph styles. The table of
    contents and the authority and historical notes are not read."""
    title_name = ""
    parts: dict[str, str] = {}
    chapters: list[Chapter] = []
    part = None
    chapter: Chapter | None = None
    section: Section | None = None
    for p in docx.paragraphs(payload):
        style, text = p.style, p.text
        if style.startswith("TOC") or _NOTE.match(text) or style.endswith("Note"):
            continue
        if style == "Title1":
            if text.split()[-1:] != [str(title_number)]:
                raise LaParseError(f"not Title {title_number}: {text!r}")
            continue
        if style == "Title2":
            title_name = text
            continue
        if style == "Part" and (m := _PART.match(text)):
            part, chapter, section = m.group(1), None, None
            parts[part] = m.group(2)
        elif style == "Chapter" and (m := _CHAPTER.match(text)):
            if part is None:
                raise LaParseError("a chapter outside a part")
            chapter, section = Chapter(part, m.group(1), m.group(2)), None
            chapters.append(chapter)
        elif style == "Section" and (m := _SECTION.match(text)):
            if chapter is None:
                raise LaParseError("a section outside a chapter")
            section = Section(m.group(1), m.group(2).strip().rstrip("."))
            chapter.sections.append(section)
        elif style.startswith(("Sub", "Chapter", "Part")):
            section = None
        elif section is not None:
            section.body.append(text)
    if not title_name or not any(c.sections for c in chapters):
        raise LaParseError("no title or no sections")
    return Title(title_number, title_name, parts, chapters)


def _rs(text: str) -> list[str]:
    """The statutes a rule's own text names: 'R.S. 49:953'."""
    found = re.findall(r"R\.S\.\s*(\d+:\d+(?:\.\d+)*)", text)
    return list(dict.fromkeys(f"La. R.S. {n}" for n in found))


def load_code(ctx: state.Context) -> None:
    raw = state.fetch(ctx, CODE.home)
    files = state.parsed(ctx, CODE.home, lambda b: links(b, CODE.home, _CODE_FILE), raw)
    if files is None:
        return
    cursor = state.read_cursor(ctx, CODE)
    before = dict(cursor)
    stamps = dict(cursor.get("files", {}))
    for filename, url in sorted(files.items()):
        number = int(filename[:2])
        if ctx.titles is not None and str(number) not in ctx.titles:
            continue
        stamp = ctx.head(url)
        if not ctx.force and stamp is not None and stamps.get(filename) == stamp:
            ctx.run.counts["files_unchanged"] += 1
            continue
        if ctx.dry_run:
            ctx.run.counts["would_fetch"] += 1
            continue
        whole = _load_file(ctx, filename, url, number)
        # A run of chosen titles removes nothing, so it leaves the stamp for a whole run.
        if whole and stamp is not None and not ctx.partial:
            stamps[filename] = stamp
            cursor["files"] = dict(stamps)
            state.write_cursor(ctx, CODE, cursor, before)
            before = dict(cursor)


def _load_file(ctx: state.Context, filename: str, url: str, number: int) -> bool:
    raw = state.fetch(ctx, url)
    title = state.parsed(ctx, url, lambda b: parse_code(b, number), raw)
    if title is None or raw is None:
        return False
    top = state.Node("title", f"LAC {number}", None, CODE.home, 0, state.natural(f"LAC {number}"))
    ok = True
    by_part: dict[str, set[str]] = {}
    for c in title.chapters:
        part_cite = f"{top.cite}:{c.part}"
        part = state.Node(
            "chapter",
            part_cite,
            top.cite,
            url,
            1,
            f"{top.sort_key}:{roman(c.part):05d}",
        )
        chapter = state.Node(
            "chapter",
            f"{part_cite} ch. {c.number}",
            part_cite,
            url,
            2,
            f"{part.sort_key}.{state.natural(c.number)}",
        )
        by_part.setdefault(part_cite, set()).add(chapter.cite)
        sections = []
        for s in c.sections:
            if s.title.lower().startswith("reserved"):
                continue
            cite = f"{part_cite}.{s.number}"
            node = state.Node(
                "section",
                cite,
                chapter.cite,
                url,
                3,
                f"{part.sort_key}.{state.natural(s.number)}",
            )
            body = scrub_body("\n".join(s.body))
            repealed = None
            only = re.fullmatch(r"(?:[A-Z]\.\s*)?Repealed\.", body)
            if s.title.lower().startswith("repealed") or only:
                repealed = "Repealed."
            sections.append(
                state.Sec(
                    node,
                    scrub(s.title) or None,
                    body,
                    url,
                    raw.id,
                    refs=frozenset((r, "cites") for r in _rs(body)),
                    repealed=repealed,
                )
            )
        unit = state.Unit(
            chapter,
            scrub(c.name) or None,
            url,
            None,
            [(top, title.name), (part, title.parts.get(c.part) or None)],
            sections,
            {s.node.cite for s in sections},
            # Reserved sections are the file showing that the chapter has no rule; so is a
            # heading with none under a chapter that never had one.
            bool(c.sections) or not store.live_sections(ctx.conn, CODE.code, chapter.cite),
        )
        ok &= state.write_unit(ctx, CODE, unit)
    if ok:
        # A part lives in one file, so a chapter this file no longer has is gone.
        for part_cite, listed in by_part.items():
            ok &= state.remove_children(ctx, CODE, part_cite, listed)
    return ok


# --- the register ------------------------------------------------------------------------------

_HEADS = {
    "DECLARATION OF EMERGENCY": "emergency",
    "NOTICE OF INTENT": "proposed",
    "RULE": "final",
    "POTPOURRI": "notice",
}
_LOG = re.compile(r"\b(\d{4}#\d{3})(?!\d)")
_BODY_START = re.compile(r"^(?:In accordance|Under |The |Pursuant|This |As |Notice is )")


def parse_register_links(payload: bytes) -> list[tuple[str, str]]:
    """(issue, URL) of each issue file: '2608' is year 26, month 8."""
    found = links(payload, REGISTER_PAGE, _ISSUE_FILE)
    return [(name.removesuffix(".docx"), url) for name, url in sorted(found.items())]


def issue_date(footers: list[str]) -> date | None:
    """The publication date the page footer prints: 'August 20, 2026'."""
    for footer in footers:
        found = written_dates(footer)
        if found:
            return found[0]
    return None


def _section_of(heading: str, text: str, pattern: re.Pattern[str]) -> str:
    found = pattern.search(text)
    return found.group(1) if found else heading


def _under(paragraphs: list[str], heading: str) -> list[str]:
    """The paragraphs after a sub-heading such as 'Public Comments', up to the signature."""
    for i, p in enumerate(paragraphs):
        if p.rstrip(" :").lower() in (heading.lower(), f"{heading.lower()}s"):
            out = []
            for q in paragraphs[i + 1 : i + 6]:
                if q.startswith("FISCAL AND ECONOMIC") or q.rstrip().lower() in (
                    "public hearing",
                    "public hearings",
                ):
                    break
                out.append(q)
            return out
    return []


def split_items(paragraphs: list[docx.Paragraph]) -> list[tuple[str, list[docx.Paragraph]]]:
    """The register's rule items: (heading, paragraphs through its log number)."""
    starts = [i for i, p in enumerate(paragraphs) if p.text in _HEADS]
    out = []
    for n, i in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(paragraphs)
        out.append((paragraphs[i].text, paragraphs[i + 1 : end]))
    return out


def cited(title: str, paragraphs: list[docx.Paragraph]) -> list[tuple[str, str, str | None]]:
    """The sections an item prints ('amends'), else those its title names ('mentions')."""
    out: dict[str, tuple[str, str | None]] = {}
    number = part = None
    for p in paragraphs:
        text = p.text
        if m := re.fullmatch(r"Title\s+(\d+)", text):
            number, part = m.group(1), None
        elif number and (m := _PART.match(text)):
            part = m.group(1)
        elif number and part and (m := _SECTION.match(text)):
            out[f"LAC {number}:{part}.{m.group(1)}"] = ("amends", scrub(m.group(2)) or None)
        if _LOG.search(text):
            break
    if not out:
        for m in re.finditer(
            r"LAC\s+(\d+)[:.]([IVXLC]+)\.\s*((?:Chapters?\s+)?[\d, and-]+)", title
        ):
            base = f"LAC {m.group(1)}:{m.group(2)}"
            if m.group(3).startswith("Chapter"):
                for n in re.findall(r"\d+", m.group(3)):
                    out[f"{base} ch. {n}"] = ("mentions", None)
            else:
                for n in re.findall(r"\d+", m.group(3)):
                    out[f"{base}.{n}"] = ("mentions", None)
    return [(cite, action, caption) for cite, (action, caption) in out.items()]


def parse_item(
    head: str, paragraphs: list[docx.Paragraph], issue: str, published: date | None, url: str
) -> state.Filing | None:
    """One register item, or None when it has no log number to name it by."""
    texts = [p.text for p in paragraphs]
    logs = [m for t in texts for m in _LOG.findall(t)]
    if not logs:
        return None
    header: list[str] = []
    for text in texts[:8]:
        if _BODY_START.match(text) or len(text) > 250:
            break
        header.append(text)
        if "(LAC " in text and text.endswith(")"):
            break
    if len(header) < 2:
        raise LaParseError(f"{logs[-1]}: no agency and title")
    title_at = next((i for i, t in enumerate(header) if "(LAC" in t or "—" in t), len(header) - 1)
    title_at = max(title_at, 1)
    title = " ".join(header[title_at:])
    names = header[:title_at]
    agency = names[-1]
    parent = names[0] if len(names) > 1 else None
    body = " ".join(texts)
    preamble = " ".join(texts[len(header) : len(header) + 4])
    kind = _HEADS[head]
    deadlines = written_dates(" ".join(_under(texts, "Public Comment")))
    hearings = []
    for text in _under(texts, "Public Hearing")[:2]:
        on = first_date(text)
        if on is None:
            continue
        place = re.search(r"\b(?:in|at)\s+((?:the|The)\s+[^.]+)", text)
        where = scrub(place.group(1)) if place else None
        hearings.append(state.Hearing(on, written_time(text), where))
        break
    effective = None
    if kind == "emergency":
        m = re.search(
            rf"effective(?:\s+on)?\s+((?:{'|'.join(month_name[1:])})\s+\d{{1,2}},\s*\d{{4}})",
            body,
        )
        effective = first_date(m.group(1)) if m else None
    return state.Filing(
        number=logs[-1],
        issue=issue,
        kind=kind,
        source_kind=head,
        url=url,
        agency=scrub(agency),
        parent_agency=scrub(parent) if parent else None,
        title=scrub(title),
        published_on=published,
        comments_close_on=max(deadlines) if deadlines and kind == "proposed" else None,
        effective_on=effective,
        sections=tuple(cited(title, paragraphs)),
        statutes=tuple((c, "authority") for c in _rs(preamble)),
        hearings=tuple(hearings),
    )


def parse_issue(payload: bytes, issue: str, url: str) -> list[state.Filing]:
    paragraphs = docx.paragraphs(payload)
    published = issue_date(docx.footers(payload))
    items = split_items(paragraphs)
    if not items:
        raise LaParseError("no rule items")
    out: dict[str, state.Filing] = {}
    for head, body in items:
        filing = parse_item(head, body, issue, published, url)
        if filing is not None:
            out[filing.number] = filing
    return state.some(list(out.values()), "items with a log number")


def load_register(ctx: state.Context) -> None:
    raw = state.fetch(ctx, REGISTER_PAGE)
    found = state.parsed(ctx, REGISTER_PAGE, parse_register_links, raw)
    if found is None:
        return
    cursor = state.read_cursor(ctx, REGISTER)
    before = dict(cursor)
    # An issue is published on the 20th; its number gives only the month.
    issues = [state.Issue(n, date(_year(n), int(n[2:]), 20), url) for n, url in found]
    agencies = store.Agencies(ctx.conn, REGISTER.jurisdiction_id, ctx.run.id)
    ctx.conn.commit()
    for issue in state.due_issues(ctx, issues, cursor):
        if _load_issue(ctx, issue, agencies):
            state.mark_issue(cursor, issue.number)
            state.write_cursor(ctx, REGISTER, cursor, before)
            before = dict(cursor)
    state.finish_register(ctx)


def _year(issue: str) -> int:
    """The register began in 1975: two digits from 75 are the last century."""
    yy = int(issue[:2])
    return 1900 + yy if yy >= 75 else 2000 + yy


def _load_issue(ctx: state.Context, issue: state.Issue, agencies: Any) -> bool:
    if ctx.dry_run:
        ctx.run.counts["would_fetch"] += 1
        return False
    raw = state.fetch(ctx, issue.url)
    filings = state.parsed(ctx, issue.url, lambda b: parse_issue(b, issue.number, issue.url), raw)
    if filings is None or raw is None:
        return False
    stored = (
        set() if ctx.force else state.stored_filings(ctx, REGISTER, [f.number for f in filings])
    )
    ok = True
    for filing in filings:
        if filing.number not in stored:
            ok &= state.write_filing(ctx, REGISTER, filing, raw.id, agencies)
    ctx.conn.commit()
    return ok
