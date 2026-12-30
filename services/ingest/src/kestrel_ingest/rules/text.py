"""Shared reading for the Code Reviser's rule files (K-938, decision 0839): HTML to lines, cites,
written dates, and the contact details Kestrel never stores.

Both the WAC section files and the State Register filings mark their parts with comments
(`<!-- field: Citations -->` ... `<!-- field: -->`). `lines()` turns a file into one paragraph
per line and puts a `FIELD` marker line where a field starts, so a parser can walk the file in
order. A table row becomes one line with its cells apart by " | ".
"""

from __future__ import annotations

import re
from datetime import date, time
from html.parser import HTMLParser

FIELD = "\x01"  # a line "\x01Citations" starts the Citations field; "\x01" alone ends a field

_BLOCK = {"div", "p", "br", "h1", "h2", "h3", "h4", "table", "li", "ul", "ol", "center", "pre"}


class _Lines(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.buf: list[str] = []
        self._cell = 0
        self._skip = 0
        self._in_cell = 0  # inside a td or th: block tags inside a cell do not break the row

    def handle_comment(self, data: str) -> None:
        m = re.match(r"\s*field:\s*(\w*)\s*$", data)
        if m and not self._in_cell:
            self.buf.append(f"\n{FIELD}{m.group(1)}\n")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("style", "script", "title"):
            self._skip += 1
        elif tag == "tr":
            self.buf.append("\n")
            self._cell = 0
        elif tag in ("td", "th"):
            if self._cell:
                self.buf.append(" | ")
            self._cell += 1
            self._in_cell += 1
        elif tag in _BLOCK:
            self.buf.append(" " if self._in_cell else "\n")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("td", "th"):
            if self._cell:
                self.buf.append(" | ")
            self._cell += 1
        elif tag in ("br", "div"):
            self.buf.append(" " if self._in_cell else "\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("style", "script", "title"):
            self._skip = max(0, self._skip - 1)
        elif tag in ("td", "th"):
            self._in_cell = max(0, self._in_cell - 1)
        elif tag == "tr":
            self.buf.append("\n")
            self._in_cell = 0
        elif tag in _BLOCK:
            self.buf.append(" " if self._in_cell else "\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.buf.append(data)


def lines(payload: bytes) -> list[str]:
    """Every non-empty paragraph, spaces collapsed, with FIELD marker lines in file order. A
    table row's empty cells stay as empty positions between ' | ' separators, so a value
    moving between columns changes the row."""
    p = _Lines()
    p.feed(payload.decode("utf-8-sig", "replace"))
    p.close()
    out: list[str] = []
    for raw in "".join(p.buf).split("\n"):
        line = " ".join(raw.replace("\xa0", " ").split())
        if " | " in line or line.startswith("| ") or line.endswith(" |") or line == "|":
            cells = [c.strip() for c in line.split("|")]
            line = " | ".join(cells).strip() if any(cells) else ""
        if line:
            out.append(line)
    return out


# --- cites ---------------------------------------------------------------------------------------

RCW_SECTION = r"\d+[A-Z]?\.\d+[A-Z]?\.\d+[0-9A-Za-z]*"
RCW_CHAPTER = r"\d+[A-Z]?\.\d+[A-Z]?"
WAC_SECTION = r"\d+[A-Z]?-\d+[A-Z]?-\d+[0-9A-Za-z]*"
WAC_CHAPTER = r"\d+[A-Z]?-\d+[A-Z]?"
_JOIN = r"(?:\s*,\s*(?:and\s+|or\s+)?|\s+and\s+|\s+or\s+|\s*&\s*)"


_END = r"(?![-\d]|\.\d)"  # not the start of a longer cite; a sentence's period may follow


def _listed(head: str, one: str, tail: str = "") -> re.Pattern[str]:
    return re.compile(rf"\b{head}\s+((?:{one}){_END}(?:{_JOIN}(?:{one}){_END})*){tail}")


_RCW_SECTIONS = _listed("RCW", RCW_SECTION)
_RCW_CHAPTERS = _listed(r"[Cc]hapters?", RCW_CHAPTER, r"\s+RCW\b")
_WAC_SECTIONS = _listed("WAC", WAC_SECTION)
_WAC_CHAPTERS = _listed(r"[Cc]hapters?", WAC_CHAPTER, r"\s+WAC\b")


def _members(found: str, one: str) -> list[str]:
    return re.findall(rf"(?<![-.\w])({one}){_END}", found)


def rcw_cites(text: str) -> list[str]:
    """Every RCW section and chapter the text names, in order, once each: 'RCW 17.24.011',
    'RCW 17.24'. A list after one 'RCW' ('RCW 69.25.030, 69.25.080, and 16.36.040') names
    each; a subsection mark ('(4)') is not part of the cite."""
    found: dict[str, None] = {}
    for m in _RCW_SECTIONS.finditer(text):
        for cite in _members(m.group(1), RCW_SECTION):
            found[f"RCW {cite}"] = None
    for m in _RCW_CHAPTERS.finditer(text):
        for cite in _members(m.group(1), RCW_CHAPTER):
            found[f"RCW {cite}"] = None
    return list(found)


def wac_cites(text: str) -> list[str]:
    """Every WAC section and chapter the text names: 'WAC 16-104-005', 'WAC 173-167'."""
    found: dict[str, None] = {}
    for m in _WAC_SECTIONS.finditer(text):
        for cite in _members(m.group(1), WAC_SECTION):
            found[f"WAC {cite}"] = None
    for m in _WAC_CHAPTERS.finditer(text):
        for cite in _members(m.group(1), WAC_CHAPTER):
            found[f"WAC {cite}"] = None
    return list(found)


WSR_NUMBER = r"\d{2}-\d{2}-\d{3}"


def wsr_sort_key(number: str) -> tuple[int, int, int]:
    """'26-24-057' as (2026, 24, 57): register numbers start with a two-digit year, and the
    register began in 1978."""
    yy, issue, seq = (int(x) for x in number.split("-"))
    return (1900 + yy if yy >= 78 else 2000 + yy, issue, seq)


# --- dates and times -----------------------------------------------------------------------------

_MONTHS = {
    m: i + 1
    for i, m in enumerate(
        (
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        )
    )
}
_MONTH = r"(January|February|March|April|May|June|July|August|September|October|November|December)"
DATE = re.compile(rf"\b{_MONTH}\s+(\d{{1,2}})(?:\s*[-–]\s*\d{{1,2}})?,\s*(\d{{4}})\b", re.I)
_TIME = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\.?|\b(noon)\b", re.I)
_SLASH = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")


def written_dates(text: str) -> list[date]:
    """Each 'January 6, 2027' (or a range, 'November 19-21, 2026', as its first day)."""
    out = []
    for m in DATE.finditer(text):
        try:
            out.append(date(int(m.group(3)), _MONTHS[m.group(1).lower()], int(m.group(2))))
        except ValueError:
            continue
    return out


def first_date(text: str) -> date | None:
    found = written_dates(text)
    return found[0] if found else None


def slash_date(text: str) -> date | None:
    """'12/24/2026' as a date."""
    m = _SLASH.search(text)
    if not m:
        return None
    try:
        return date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
    except ValueError:
        return None


def written_time(text: str) -> time | None:
    """'10:00 a.m.', '2 p.m.', or 'noon'."""
    m = _TIME.search(text)
    if not m:
        return None
    if m.group(4):
        return time(12, 0)
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    if not (1 <= hour <= 12 and minute < 60):
        return None
    if m.group(3).lower() == "p" and hour != 12:
        hour += 12
    elif m.group(3).lower() == "a" and hour == 12:
        hour = 0
    return time(hour, minute)


# --- what is never stored ----------------------------------------------------------------------

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(
    r"(?:\+?1[\s.-]?)?(?:\(\d{3}\)\s*|\b\d{3}[\s.-])\d{3}[\s.-]\d{4}\b(?:,*\d+#?)?"
    r"|(?<![\d-])\d{10}(?![\d-])"
    r"|\bTTY\s+\d{3}\b|\b711\b"
)
_CONTACT = re.compile(
    r"\b(?i:call|contact|reach|ask\s+for|phone)\s+(?:the\s+)?"
    r"(?:Dr\.?\s+)?"
    r"(?P<name>[A-Z][A-Za-z'’-]*(?:\s+(?:(?:[A-Z]\.\s*)?[A-Z][A-Za-z'’-]*)){0,4})"
    r"\s*,?\s*(?:at|on)\s*$"
)
_AGENCY = re.compile(
    r"(?i)\b(?:department|commission|board|office|agency|authority|division|program|"
    r"college|university|services?|administration|council|committee|court|district|"
    r"association|institute|center|patrol|legislature|governor|treasurer|auditor|"
    r"secretary|superintendent|bureau|corps|commissioner)\b"
)


def _contact_name(text: str, phone_start: int) -> tuple[int, int] | None:
    """The personal name just before a phone number in 'call Jane Smith at <phone>', or None
    for an agency name ('call the Department of Agriculture at <phone>')."""
    m = _CONTACT.search(text, 0, phone_start)
    if m is None or _AGENCY.search(m.group("name")):
        return None
    return m.span("name")


def scrub(text: str) -> str:
    """The text without email addresses, phone numbers, or the personal name given with one
    (decision 0839). A WAC cite has a phone number's shape and is kept."""
    keep = [m.span() for p in (_WAC_SECTIONS, _WAC_CHAPTERS) for m in p.finditer(text)]
    removed: list[tuple[int, int]] = []
    for m in _PHONE.finditer(text):
        if any(a <= m.start() < b for a, b in keep):
            continue
        removed.append(m.span())
        name = _contact_name(text, m.start())
        if name is not None:
            removed.append(name)
    removed.extend(m.span() for m in _EMAIL.finditer(text))
    if removed:
        merged: list[tuple[int, int]] = []
        for start, end in sorted(removed):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        parts: list[str] = []
        pos = 0
        for start, end in merged:
            parts.append(text[pos:start])
            pos = end
        parts.append(text[pos:])
        text = "".join(parts)
    return " ".join(text.split())


_BODY_PHONE = re.compile(
    r"(?<![\w.-])(?:\+?1[\s.-]?)?(?:\(\d{3}\)\s*|\d{3}[.-])\d{3}[.-]\d{4}(?![\w-])"
)


def scrub_body(text: str) -> str:
    """A rule's own text without email addresses, formatted phone numbers, or the personal name
    given with one, line by line (K-973). Narrower than `scrub`, which reads a filing's short
    fields: a rule's numbers ('711', a ten-digit account) are part of the law."""
    out = []
    for line in text.split("\n"):
        removed: list[tuple[int, int]] = [m.span() for m in _EMAIL.finditer(line)]
        for m in _BODY_PHONE.finditer(line):
            removed.append(m.span())
            name = _contact_name(line, m.start())
            if name is not None:
                removed.append(name)
        for start, end in sorted(removed, reverse=True):
            line = line[:start] + line[end:]
        line = " ".join(line.split()) if removed else line
        if line:
            out.append(line)
    return "\n".join(out)
