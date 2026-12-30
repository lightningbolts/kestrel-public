"""Nevada Governor's executive orders, one page per year (K-570).

Each year's page lists the orders newest first: an `<h2>Executive Order 2026-005</h2>` and one
link to the order's detail page, whose body holds the text and the signed date in the closing
"... this 17th day of September, in the year two thousand twenty-six." Nevada prints no status
column, so an order starts in effect. The date is not on the list, so a new order's detail page
is read once to learn its date and store its text; a stored order reuses its date on later runs
(decision 0608). The year navigation is followed from the current year back to 2023.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import date
from html.parser import HTMLParser

from kestrel_ingest.orders.links import absolute
from kestrel_ingest.orders.snapshot import OrderSnap

_LINK = re.compile(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_YEAR_LINK = re.compile(r'href="([^"]*/executive-orders/(\d{4})-executive-orders/)"')
_TAG = re.compile(r"<[^>]+>")
_SIGNED = re.compile(
    r"(?i)this\s+(\d{1,2})(?:st|nd|rd|th)?\s+day of\s+([A-Za-z]+),?\s*"
    r"(?:in the year\s+)?(two thousand(?:[\s-]+[a-z]+)*|\d{4})"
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
_ONES = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
}
_TENS = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}


@dataclass(frozen=True)
class NvRow:
    number: str
    title: str
    source_url: str
    text_url: str


@dataclass
class NvPage:
    rows: list[NvRow] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=dict)
    next_url: str | None = None


def _clean(value: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", value)).split())


def _year_from_words(value: str) -> int | None:
    total = 0
    for token in re.split(r"[\s-]+", value.lower()):
        token = token.strip(",")
        if not token or token == "and":
            continue
        if token == "thousand":
            total *= 1000
        elif token in _ONES:
            total += _ONES[token]
        elif token in _TENS:
            total += _TENS[token]
        else:
            return None
    return total if 1000 <= total <= 2999 else None


def parse_date(text: str | None) -> date | None:
    """The signed date from the detail page's closing line. None when absent."""
    if not text:
        return None
    found = _SIGNED.search(text)
    if not found:
        return None
    day, month, year = found.groups()
    value = _MONTHS.get(month.lower())
    if value is None:
        return None
    number = int(year) if year.isdigit() else _year_from_words(year)
    if number is None:
        return None
    try:
        return date(number, value, int(day))
    except ValueError:
        return None


class _Body(HTMLParser):
    """The readable text of the order's body div (`block full RichText`)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._on = False
        self._depth = 0
        self._skip = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        classes = a.get("class", "").split()
        if tag == "div":
            if not self._on and "RichText" in classes and "full" in classes:
                self._on, self._depth = True, 1
                return
            if self._on:
                self._depth += 1
        if not self._on:
            return
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("p", "li", "br", "h1", "h2", "h3", "h4", "tr", "div"):
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if not self._on:
            return
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag in ("p", "li", "h1", "h2", "h3", "h4", "tr"):
            self._parts.append("\n")
        if tag == "div":
            self._depth -= 1
            if self._depth == 0:
                self._on = False

    def handle_data(self, data: str) -> None:
        if self._on and not self._skip:
            self._parts.append(data)


def parse_text(body: bytes) -> str | None:
    """The order's text from its detail page. None when absent."""
    found = _Body()
    found.feed(body.decode("utf-8", "replace"))
    found.close()
    lines = [" ".join(line.split()) for line in "".join(found._parts).splitlines()]
    text = "\n\n".join(line for line in lines if line).strip()
    return text if len(text) >= 200 else None


def parse_list(body: bytes, page_url: str) -> NvPage:
    text = body.decode("utf-8", "replace")
    page = NvPage()
    for match in re.finditer(
        r"<h2>\s*Executive Order\s+(\d{4}-\d{3})\s*</h2>(.*?)(?=<h2>\s*Executive Order|\Z)",
        text,
        re.S,
    ):
        number, block = match.groups()
        link = _LINK.search(block)
        if not link:
            page.skipped["no_number"] = page.skipped.get("no_number", 0) + 1
            continue
        title = _clean(link.group(2))
        title = re.sub(r"^EO\s*\d{4}-\d{3}\s*[-–—]\s*", "", title).strip()
        if not title:
            page.errors.append((number, "a row without a title"))
            continue
        detail = absolute(page_url, link.group(1))
        page.rows.append(NvRow(number, title, detail, detail))

    this_year = re.search(r"/(\d{4})-executive-orders/?$", page_url)
    chosen: tuple[int, str] | None = None
    if this_year:
        current = int(this_year.group(1))
        for href, year_text in _YEAR_LINK.findall(text):
            year = int(year_text)
            if year < current and (chosen is None or year > chosen[0]):
                chosen = (year, href)
    page.next_url = absolute(page_url, chosen[1]) if chosen else None
    return page


def snap(row: NvRow, signed_on: date) -> OrderSnap:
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


__all__ = ["NvPage", "NvRow", "parse_date", "parse_list", "parse_text", "snap"]
