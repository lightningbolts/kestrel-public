"""Florida Governor's executive orders from the Executive Office of the Governor list (K-566).

The list is a Drupal views table, ten or more rows a page. Each row's first cell is a link whose
text is "#2026-258 calls for ..." and whose href is the order's PDF; the second cell is the date
signed. Florida prints no status column, so an order starts in effect. The pager is followed to
its end (about eleven pages), so the first run reads every order the site lists.
"""

from __future__ import annotations

import re
from datetime import datetime
from html.parser import HTMLParser

from kestrel_ingest.orders.links import absolute
from kestrel_ingest.orders.pdf import parse_pdf
from kestrel_ingest.orders.snapshot import (
    ListPage,
    OrderParseError,
    OrderSnap,
)


class _Cell:
    def __init__(self) -> None:
        self.text = ""
        self.href = ""
        self.document = False
        self.datetime = ""


class _Table(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[_Cell]] = []
        self._row: list[_Cell] | None = None
        self._cell: _Cell | None = None
        self._next: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "tr":
            self._row = []
        elif tag == "td" and self._row is not None:
            self._cell = _Cell()
            self._row.append(self._cell)
        elif tag == "a":
            classes = a.get("class", "").split()
            if self._cell is not None and "document" in classes:
                self._cell.document = True
                self._cell.href = a.get("href", "")
            if a.get("rel") == "next":
                self._next = a.get("href", "")
        elif tag == "time" and self._cell is not None:
            self._cell.datetime = a.get("datetime", "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "td":
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.text += data


_NUMBER = re.compile(r"#\s*(\d{4}-\d{2,4})")


def _row(cells: list[_Cell], page_url: str) -> OrderSnap:
    cell = next((c for c in cells if c.document), None)
    if cell is None:
        raise OrderParseError("a row without a document link")
    text = " ".join(cell.text.split())
    match = _NUMBER.search(text)
    if not match:
        raise OrderParseError("a row whose link has no order number")
    title = text[match.end() :].strip(" :-–")
    if not title:
        raise OrderParseError("a row without a title")
    dated = next((c for c in cells if c.datetime), None)
    date_text = dated.datetime[:10] if dated and dated.datetime else ""
    try:
        signed = datetime.strptime(date_text, "%Y-%m-%d").date()
    except ValueError as err:
        raise OrderParseError(f"bad date {date_text!r}") from err
    pdf = absolute(page_url, cell.href)
    return OrderSnap(
        number=match.group(1),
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
        if not any(c.document for c in cells):
            continue
        try:
            page.orders.append(_row(cells, page_url))
        except OrderParseError as err:
            where = next((c.text.strip() for c in cells if c.document), "?")
            page.errors.append((where[:80], str(err)))
    page.next_url = absolute(page_url, table._next) if table._next else None
    return page


__all__ = ["parse_list", "parse_pdf"]
