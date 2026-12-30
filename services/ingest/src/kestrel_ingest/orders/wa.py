"""Washington Governor's executive orders: the list table and each order's PDF.

The table at governor.wa.gov has one row per order: number, date signed (MM/DD/YYYY), title with
a link to the PDF, status, and governor. The status cell reads 'Active', 'Active - Supersedes
13-02', 'Expired', 'Superseded', 'Rescinded', or, for orders from before 1950, 'Terminated'.
Kestrel keeps the cell's words in source_status and maps the first word (decision 0071):
Active is in effect, and Terminated, which the site's own status filter does not offer, counts
as expired: the order ended, and the table does not say that a later order ended it.
"""

from __future__ import annotations

import html
import re
from datetime import date, datetime
from html.parser import HTMLParser
from urllib.parse import urljoin

from kestrel_ingest.orders.pdf import parse_pdf
from kestrel_ingest.orders.snapshot import (
    ListPage,
    OrderParseError,
    OrderSkipped,
    OrderSnap,
    Status,
)

STATUS_WORDS: dict[str, Status] = {
    "active": "in_effect",
    "expired": "expired",
    "superseded": "superseded",
    "rescinded": "rescinded",
    "terminated": "expired",
}

# The table's cells, by the class Drupal gives each column.
_FIELDS = {
    "views-field-field-eo-number": "number",
    "views-field-field-date": "date",
    "views-field-field-executive-order-title": "title",
    "views-field-field-eo-status": "status",
    "views-field-field-governor": "governor",
}


class _Table(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict[str, str]] = []
        self.pages: list[int] = []
        self._row: dict[str, str] | None = None
        self._cell: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "tr":
            self._row = {}
        elif tag == "td" and self._row is not None:
            classes = a.get("class", "").split()
            self._cell = next((_FIELDS[c] for c in classes if c in _FIELDS), None)
            self._text = []
        elif tag == "a":
            href = a.get("href", "")
            if self._row is not None and self._cell == "title":
                self._row["href"] = href
            m = re.search(r"[?&]page=(\d+)", href)
            if m and "page-link" in a.get("class", ""):
                self.pages.append(int(m.group(1)))

    def handle_endtag(self, tag: str) -> None:
        if tag == "td" and self._row is not None and self._cell:
            self._row[self._cell] = " ".join("".join(self._text).split())
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if "number" in self._row:
                self.rows.append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._cell:
            self._text.append(data)


# Older rows name what later orders did to this one: 'Amended by 84-08, Superseded by 84-16 and
# Rescinded by 97-04 (PDF)s'. The strongest action decides (decision 0268): rescinded or
# abolished ends it, then superseded (the site also spells it 'Superceded'). An order that was
# only amended, modified, supplemented or corrected stays in effect, as with a federal order's
# "Amended by" note (decision 0071).
_ENDED = re.compile(r"\b(rescinded|abolished)\b", re.I)
_REPLACED = re.compile(r"\bsuperc?s?eded\b", re.I)
_CHANGED = {"amended", "modified", "supplemented", "corrected"}


def status_of(cell: str) -> Status:
    text = cell.strip()
    if not text:
        # Five orders from 1963 to 1983 have an empty cell. Kestrel does not guess a status.
        raise OrderSkipped("no_status")
    word = re.split(r"[\s\-–]+", text, maxsplit=1)[0].lower()
    if word == "active":
        return "in_effect"  # 'Active - Supersedes 13-02' names the order this one replaced
    if _ENDED.search(text):
        return "rescinded"
    if word in STATUS_WORDS:
        return STATUS_WORDS[word]
    if _REPLACED.search(text):
        return "superseded"
    if word in _CHANGED:
        return "in_effect"
    raise OrderParseError(f"unknown status {cell!r}")


def _row(row: dict[str, str], page_url: str) -> OrderSnap:
    number = row.get("number", "").strip()
    title = row.get("title", "").strip()
    href = row.get("href", "").strip()
    if not number or not title or not href:
        raise OrderParseError("a row without a number, title, or link")
    try:
        signed = datetime.strptime(row.get("date", ""), "%m/%d/%Y").date()
    except ValueError as err:
        raise OrderParseError(f"bad date {row.get('date')!r}") from err
    status_cell = row.get("status", "")
    pdf = urljoin(page_url, html.unescape(href))
    return OrderSnap(
        number=number,
        title=title,
        signed_on=signed,
        issued_by=row.get("governor") or None,
        status=status_of(status_cell),
        source_status=status_cell or None,
        notes=None,
        published_on=None,
        citation=None,
        source_url=pdf,
        text_url=pdf,
    )


def parse_list(body: bytes, page_url: str) -> ListPage:
    table = _Table()
    table.feed(body.decode("utf-8", "replace"))
    table.close()
    page = ListPage(last_page=max(table.pages, default=0))
    for row in table.rows:
        try:
            page.orders.append(_row(row, page_url))
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except OrderParseError as err:
            page.errors.append((row.get("number") or "?", str(err)))
    return page


__all__ = ["parse_list", "parse_pdf", "status_of", "date"]
