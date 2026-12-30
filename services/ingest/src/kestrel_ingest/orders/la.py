"""Louisiana Governor's executive orders from the Office of State Register list (K-570).

The current year's orders sit in one accordion. Each entry links a DOCX or PDF named
"JML 26-001 - Title"; the list itself prints no date. The date signed is in the order's own
signature block ("... on this 7th day of January, 2026"), so a new order's document is read
once to learn its date and store its text; a stored order reuses its date on later runs
(decision 0608). The order number is stored as `26-001`, the year and the three-digit sequence.
"""

from __future__ import annotations

import html
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date
from io import BytesIO

from kestrel_ingest.orders.links import absolute
from kestrel_ingest.orders.pdf import parse_pdf
from kestrel_ingest.orders.snapshot import OrderSnap

_LINK = re.compile(r'<a\b[^>]*href="(?P<href>[^"]+)"[^>]*>(?P<label>.*?)</a>', re.S)
_NUMBER = re.compile(r"JML\s+(\d{2})-(\d{1,3})", re.I)
_SEPARATOR = re.compile(r"^\s*[-–—:]+\s*")
_TAG = re.compile(r"<[^>]+>")
_SIGNED = re.compile(
    r"(?i)on this\s+(\d{1,2})\s*(?:st|nd|rd|th)?\s+day of\s+([A-Za-z]+)\s*,?\s*"
    r"(20\s?\d\s?\d)"
)
_MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}


@dataclass(frozen=True)
class LaRow:
    number: str
    title: str
    source_url: str
    text_url: str


@dataclass
class LaPage:
    rows: list[LaRow] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=dict)
    next_url: str | None = None


def _clean(value: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", value)).split())


def parse_docx(body: bytes) -> str | None:
    """A DOCX's body text, one paragraph per line. None when it is not a readable DOCX."""
    try:
        with zipfile.ZipFile(BytesIO(body)) as package:
            xml = package.read("word/document.xml").decode("utf-8", "replace")
    except (KeyError, zipfile.BadZipFile, OSError):
        return None
    xml = re.sub(r"</w:p>", "\n", xml)
    text = html.unescape(_TAG.sub("", xml))
    lines = [" ".join(line.split()) for line in text.splitlines()]
    body_text = "\n\n".join(line for line in lines if line).strip()
    return body_text or None


def parse_text(body: bytes) -> str | None:
    """An order's text: its PDF, or the body of its DOCX."""
    if body[:4] == b"%PDF":
        try:
            return parse_pdf(body)
        except Exception:  # noqa: BLE001 - a broken or encrypted PDF is no text, not a failed run
            return None
    return parse_docx(body)


def parse_date(text: str | None) -> date | None:
    """The date signed from the order's own signature block. None when absent."""
    if not text:
        return None
    found = _SIGNED.search(text)
    if not found:
        return None
    day, month, year = found.groups()
    value = _MONTHS.get(month.lower())
    if value is None:
        return None
    try:
        return date(int(year.replace(" ", "")), value, int(day))
    except ValueError:
        return None


def parse_list(body: bytes, page_url: str) -> LaPage:
    text = body.decode("utf-8", "replace")
    page = LaPage()
    rows: dict[str, LaRow] = {}
    for found in _LINK.finditer(text):
        label = _clean(found.group("label"))
        match = _NUMBER.search(label)
        if not match:
            continue
        number = f"{int(match.group(1)):02d}-{int(match.group(2)):03d}"
        title = _SEPARATOR.sub("", label[match.end() :]).strip()
        if not title:
            continue
        link = absolute(page_url, found.group("href"))
        rows.setdefault(number, LaRow(number, title, link, link))
    page.rows = list(rows.values())
    return page


def snap(row: LaRow, signed_on: date) -> OrderSnap:
    return OrderSnap(
        number=row.number,
        title=row.title,
        signed_on=signed_on,
        issued_by=None,
        status="in_effect",
        source_status=None,
        notes=None,
        published_on=None,
        citation=None,
        source_url=row.source_url,
        text_url=row.text_url,
    )


__all__ = ["LaPage", "LaRow", "parse_date", "parse_docx", "parse_list", "parse_text", "snap"]
