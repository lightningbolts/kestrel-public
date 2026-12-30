"""Wisconsin Governor's executive orders from the Governor's Office list (K-567).

The one-page list is a SharePoint view. Each row's first cells hold the order's title and number
("Gov. Evers Executive Order #308: ..."), a link to its PDF, and the date in M/D/YYYY. The table
also lists the COVID-19 emergency orders, which are not executive orders; they are skipped and
counted, not stored (decision 0605). Two rows carry the same number 269 (the older one's PDF is
EO268); the first is kept and the repeat is counted. Wisconsin prints no status column, so an
order starts in effect. The PDFs are scans with no text layer, so stored text stays null and the
page links the official copy.
"""

from __future__ import annotations

import re
from datetime import datetime
from html.parser import HTMLParser
from typing import TypedDict

from kestrel_ingest.orders.links import absolute, next_page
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


_NUMBER = re.compile(r"Executive Order\s*#?\s*(\d{1,3})", re.I)
_DATE = re.compile(r"\d{1,2}/\d{1,2}/\d{4}")


def _row(cells: list[_Cell], page_url: str) -> OrderSnap | None:
    href = next((c["href"] for c in cells if c["href"].lower().endswith(".pdf")), "")
    title = next(
        (" ".join(c["text"].split()) for c in cells if "Executive Order" in c["text"]),
        "",
    )
    if not title:
        # A list row that is not an order: the COVID-19 emergency orders live in this table.
        if any("Emergency Order" in c["text"] for c in cells):
            raise OrderSkipped("not_an_order")
        return None
    date_text = next((c["text"].strip() for c in cells if _DATE.fullmatch(c["text"].strip())), "")
    m = _NUMBER.search(title)
    if not m:
        raise OrderSkipped("no_number")
    if not href:
        raise OrderParseError("an order without a PDF")
    if not date_text:
        raise OrderSkipped("no_date")
    try:
        signed = datetime.strptime(date_text, "%m/%d/%Y").date()
    except ValueError as err:
        raise OrderSkipped("no_date") from err
    rest = title[m.end() :].lstrip(" \u00a0,:-").strip()
    pdf = absolute(page_url, href)
    return OrderSnap(
        number=m.group(1),
        title=rest or title,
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
    text = body.decode("utf-8", "replace")
    table = _Table()
    table.feed(text)
    table.close()
    page = ListPage()
    seen: set[str] = set()
    for cells in table.rows:
        try:
            snap = _row(cells, page_url)
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except OrderParseError as err:
            page.errors.append(("?", str(err)))
        else:
            if snap is None:
                continue
            if snap.number in seen:
                # The list labels two rows #269; the later one's PDF is EO268. Keep the first,
                # whose PDF matches its number, and count the repeat (decision 0605).
                page.skipped["duplicate_number"] = page.skipped.get("duplicate_number", 0) + 1
                continue
            seen.add(snap.number)
            page.orders.append(snap)
    page.next_url = next_page(page_url, text)
    return page


__all__ = ["parse_list", "parse_pdf"]
