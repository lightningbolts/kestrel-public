"""Nebraska Governor's executive orders from the Nebraska Library Commission index (K-169).

The one-page table has three columns: number, description, and date. The number and the
description both link to the order's PDF. A few older rows are prose declarations with no number
or no link, and a few are numbered but undated; Kestrel skips those (decision 0596). Most rows
have no status column, so an order starts in effect.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from html.parser import HTMLParser
from typing import TypedDict

from kestrel_ingest.orders.links import absolute
from kestrel_ingest.orders.pdf import parse_pdf
from kestrel_ingest.orders.snapshot import (
    ListPage,
    OrderParseError,
    OrderSkipped,
    OrderSnap,
)


class _Cell(TypedDict):
    text: str
    href: str


class _Table(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[_Cell]] = []
        self._row: list[_Cell] | None = None
        self._cell: _Cell | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "tr":
            self._row = []
        elif tag == "td" and self._row is not None:
            self._cell = {"text": "", "href": ""}
        elif tag == "a" and self._cell is not None and not self._cell["href"]:
            self._cell["href"] = a.get("href", "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "td" and self._row is not None and self._cell is not None:
            self._row.append(self._cell)
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell["text"] += data


_NUMBER = re.compile(r"\d{1,2}-\d{1,2}")
_DATES = ("%m/%d/%y", "%m-%d-%y", "%m/%d/%Y", "%m-%d-%Y", "%B %d, %Y", "%b %d, %Y")


def _date(text: str) -> date:
    for fmt in _DATES:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise OrderSkipped("no_date")


def _row(cells: list[_Cell], page_url: str) -> OrderSnap:
    number = cells[0]["text"].strip()
    title = cells[1]["text"].strip() if len(cells) > 1 else ""
    href = cells[0]["href"] or (cells[1]["href"] if len(cells) > 1 else "")
    if not title or not href:
        raise OrderParseError("a row without a title or link")
    signed = _date(cells[2]["text"].strip() if len(cells) > 2 else "")
    pdf = absolute(page_url, href)
    return OrderSnap(
        number=number,
        title=title,
        signed_on=signed,
        issued_by=None,
        status="in_effect",
        source_status=None,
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
    page = ListPage()
    for cells in table.rows:
        if not cells:
            continue
        first = cells[0]["text"].strip()
        if not first or first.lower() == "date filed":
            continue
        if not _NUMBER.fullmatch(first):
            # An older prose declaration with no number and no link.
            if len(cells) >= 3 and not cells[0]["href"] and not cells[2]["text"].strip():
                page.skipped["no_number"] = page.skipped.get("no_number", 0) + 1
            continue
        try:
            page.orders.append(_row(cells, page_url))
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except OrderParseError as err:
            page.errors.append((first, str(err)))
    return page


__all__ = ["parse_list", "parse_pdf"]
