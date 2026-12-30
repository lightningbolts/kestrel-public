"""South Dakota executive orders from the Secretary of State's search list (K-169).

The one page has a table per year, each row with the order number, the date filed as YYYYMMDD,
and a title linking to the PDF. South Dakota prints no status column, so an order starts in
effect. The PDFs are scans with no text layer; their text is stored as none and the page links the
official copy (decision 0596). Some cells also link a set of orders the order rescinds; only the
first link is the order itself.
"""

from __future__ import annotations

import re
from datetime import datetime
from html.parser import HTMLParser
from typing import TypedDict

from kestrel_ingest.orders.links import absolute
from kestrel_ingest.orders.pdf import parse_pdf
from kestrel_ingest.orders.snapshot import (
    ListPage,
    OrderParseError,
    OrderSnap,
)


class _Cell(TypedDict):
    text: str
    href: str
    link: str  # the first link's own text: the order, not the sets it rescinds


class _Table(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[_Cell]] = []
        self._row: list[_Cell] | None = None
        self._cell: _Cell | None = None
        self._in_link = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "tr":
            self._row = []
        elif tag == "td" and self._row is not None:
            self._cell = {"text": "", "href": "", "link": ""}
            self._in_link = False
        elif tag == "a" and self._cell is not None and not self._cell["href"]:
            self._cell["href"] = a.get("href", "")
            self._in_link = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._in_link = False
        elif tag == "td" and self._row is not None and self._cell is not None:
            self._row.append(self._cell)
            self._cell = None
            self._in_link = False
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell["text"] += data
            if self._in_link:
                self._cell["link"] += data


_NUMBER = re.compile(r"\d{4}-\d{2}")


def _row(cells: list[_Cell], page_url: str) -> OrderSnap:
    number = cells[0]["text"].strip()
    date_text = cells[1]["text"].strip() if len(cells) > 1 else ""
    title = (cells[2]["link"] or cells[2]["text"]).strip() if len(cells) > 2 else ""
    href = cells[2]["href"] if len(cells) > 2 else ""
    if not number or not title or not date_text or not href:
        raise OrderParseError("a row without a number, title, date, or link")
    try:
        signed = datetime.strptime(date_text, "%Y%m%d").date()
    except ValueError as err:
        raise OrderParseError(f"bad date {date_text!r}") from err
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
        if not _NUMBER.fullmatch(first):
            continue
        try:
            page.orders.append(_row(cells, page_url))
        except OrderParseError as err:
            page.errors.append((first, str(err)))
    return page


__all__ = ["parse_list", "parse_pdf"]
