"""Georgia Governor's executive orders, one page per year (K-566).

Georgia lists orders in a Drupal views table, one page per year from 2019 to the current year,
with no pager inside a year. Each row's first cell links the order's PDF and prints its number
as MM.DD.YY.seq ("11.30.26.01"); the number gives the date signed. The second cell is the title.
The year navigation is followed to the earliest year the site lists. Older orders (2011-2019) are
on former Governor Nathan Deal's separate site, which the archive page links to and this adapter
does not read.
"""

from __future__ import annotations

import re
from datetime import date
from html.parser import HTMLParser

from kestrel_ingest.orders.links import absolute
from kestrel_ingest.orders.pdf import parse_pdf
from kestrel_ingest.orders.snapshot import (
    ListPage,
    OrderParseError,
    OrderSkipped,
    OrderSnap,
)


class _Cell:
    def __init__(self) -> None:
        self.text = ""
        self.href = ""


class _Table(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[_Cell]] = []
        self.years: dict[int, str] = {}
        self._row: list[_Cell] | None = None
        self._cell: _Cell | None = None
        self._year_link: str | None = None
        self._year_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        classes = a.get("class", "").split()
        if tag == "tr":
            self._row = []
        elif tag == "td" and self._row is not None:
            self._cell = _Cell()
            self._row.append(self._cell)
        elif tag == "a":
            if self._cell is not None and not self._cell.href and "/document/" in a.get("href", ""):
                self._cell.href = a.get("href", "")
            if "side-nav__link" in classes:
                self._year_link = a.get("href", "")
                self._year_text = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "td":
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None
        elif tag == "a" and self._year_link is not None:
            text = " ".join("".join(self._year_text).split())
            if (
                re.fullmatch(r"\d{4}", text)
                and "/executive-action/executive-orders/" in self._year_link
            ):
                self.years[int(text)] = self._year_link
            self._year_link = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.text += data
        if self._year_link is not None:
            self._year_text.append(data)


_NUMBER = re.compile(r"(\d{2})\.(\d{2})\.(\d{2})\.(\d+)")


def _row(cells: list[_Cell], page_url: str) -> OrderSnap:
    first = cells[0] if cells else _Cell()
    match = _NUMBER.search(first.text)
    if not match or not first.href:
        raise OrderSkipped("no_number")
    title = " ".join(cells[1].text.split()) if len(cells) > 1 else ""
    if not title:
        raise OrderParseError("a row without a title")
    month, day, year = (int(x) for x in match.group(1, 2, 3))
    try:
        signed = date(2000 + year, month, day)
    except ValueError as err:
        raise OrderSkipped("no_date") from err
    pdf = absolute(page_url, first.href)
    return OrderSnap(
        number=match.group(0),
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


def _current_year(page_url: str, years: dict[int, str]) -> int | None:
    found = re.search(r"/executive-orders/(\d{4})", page_url)
    if found:
        return int(found.group(1))
    return max(years) if years else None


def parse_list(body: bytes, page_url: str) -> ListPage:
    table = _Table()
    table.feed(body.decode("utf-8", "replace"))
    table.close()
    page = ListPage()
    for cells in table.rows:
        if not cells or not any("/document/" in c.href for c in cells):
            continue
        try:
            page.orders.append(_row(cells, page_url))
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except OrderParseError as err:
            where = " ".join(cells[0].text.split()) if cells else "?"
            page.errors.append((where[:80], str(err)))
    current = _current_year(page_url, table.years)
    earlier = [year for year in table.years if current is not None and year < current]
    page.next_url = absolute(page_url, table.years[max(earlier)]) if earlier else None
    return page


__all__ = ["parse_list", "parse_pdf"]
