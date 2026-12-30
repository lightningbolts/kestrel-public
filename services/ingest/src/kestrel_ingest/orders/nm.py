"""New Mexico Governor's executive orders from the Governor's list and its archive (K-570).

The list is server-rendered markdown: each entry is `<p class="eo-entry"><a href="...pdf">Executive
Order 2026-050</a></p>` followed by a `<p>` holding the title. The page lists 2025 and 2026 and
links a separate archive page for 2019 to 2024, which the loader reads too. New Mexico prints no
date on the list, so a new order's PDF is read once to learn its signed date from the closing
"DONE AT THE EXECUTIVE OFFICE THIS 29TH DAY OF JUNE 2026" and to store its text; a stored order
reuses its date on later runs. Many of the PDFs are scans with no text layer; those rows are
skipped as `no_date` (decision 0608).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import date

from kestrel_ingest.orders.links import absolute
from kestrel_ingest.orders.pdf import parse_pdf
from kestrel_ingest.orders.snapshot import OrderSnap

_ENTRY = re.compile(
    r'<p class="eo-entry">\s*<a\b[^>]*href="(?P<href>[^"]+)"[^>]*>(?P<number>[^<]+)</a>\s*</p>'
    r"\s*<p>(?P<title>.*?)</p>",
    re.S,
)
_NUMBER = re.compile(r"Executive Order\s+(\d{4}-\d{3})", re.I)
_ARCHIVE = re.compile(
    r'<a\b[^>]*href="(?P<href>[^"]*executive-orders-archive[^"]*)"[^>]*>\s*'
    r"Executive Order Archive\s*</a>",
    re.S,
)
_TAG = re.compile(r"<[^>]+>")
_SIGNED = re.compile(r"(?i)this\s+(\d{1,2})(?:st|nd|rd|th)?\s+day of\s+([A-Za-z]+),?\s*(\d{4})")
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
class NmRow:
    number: str
    title: str
    source_url: str
    text_url: str


@dataclass
class NmPage:
    rows: list[NmRow] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=dict)
    next_url: str | None = None


def _clean(value: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", value)).split())


def parse_date(text: str | None) -> date | None:
    """The signed date from the order's closing line. None when absent."""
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
        return date(int(year), value, int(day))
    except ValueError:
        return None


def parse_list(body: bytes, page_url: str) -> NmPage:
    text = body.decode("utf-8", "replace")
    page = NmPage()
    for found in _ENTRY.finditer(text):
        match = _NUMBER.search(_clean(found.group("number")))
        if not match:
            page.skipped["no_number"] = page.skipped.get("no_number", 0) + 1
            continue
        title = _clean(found.group("title"))
        if not title:
            page.errors.append((match.group(1), "a row without a title"))
            continue
        pdf = absolute(page_url, found.group("href"))
        page.rows.append(NmRow(match.group(1), title, pdf, pdf))
    if "executive-orders-archive" not in page_url:
        archive = _ARCHIVE.search(text)
        if archive:
            page.next_url = absolute(page_url, archive.group("href"))
    return page


def snap(row: NmRow, signed_on: date) -> OrderSnap:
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


__all__ = ["NmPage", "NmRow", "parse_date", "parse_list", "parse_pdf", "snap"]
