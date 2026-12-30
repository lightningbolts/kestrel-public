"""Michigan Governor's executive orders from the Legislature's archive (K-566).

The Legislature's Legislative Council publishes the orders, one table page per year from 1993 to
the current year (the Governor's own page loads its list with JavaScript). Each row's first cell
links the order's PDF and prints "E.O. NO. 2026-1"; the second cell is the description. The table
has no date column, so the adapter reads the order's own PDF and takes the date signed from its
"Date:" line. A PDF with no text layer, or no date line, is skipped as `no_date` (decision 0604).
The year menu is followed to 1993, so the first run reads every page the site lists.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from html.parser import HTMLParser

from kestrel_ingest.orders.links import absolute
from kestrel_ingest.orders.pdf import parse_pdf
from kestrel_ingest.orders.snapshot import OrderSnap


@dataclass(frozen=True)
class MiRow:
    number: str
    title: str
    source_url: str
    text_url: str


@dataclass
class MiPage:
    rows: list[MiRow] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=dict)
    next_url: str | None = None


class _Cell:
    def __init__(self) -> None:
        self.text = ""
        self.href = ""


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
            self._cell = _Cell()
            self._row.append(self._cell)
        elif tag == "a" and self._cell is not None and "/Home/GetObject" in a.get("href", ""):
            self._cell.href = a.get("href", "")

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


_NUMBER = re.compile(r"E\.O\.\s*NO\.\s*(\d{4}-\d+)", re.I)
_DATE = re.compile(r"\bDate:\s*([A-Z][a-z]+ \d{1,2}, \d{4})", re.I)
_YEAR = re.compile(r'<option value="(\d{4})"( selected="selected")?>')


def parse_list(body: bytes, page_url: str) -> MiPage:
    text = body.decode("utf-8", "replace")
    table = _Table()
    table.feed(text)
    table.close()
    page = MiPage()
    for cells in table.rows:
        if not cells:
            continue
        first = cells[0]
        match = _NUMBER.search(" ".join(first.text.split()))
        title = " ".join(cells[1].text.split()) if len(cells) > 1 else ""
        if not match or not first.href:
            page.skipped["no_number"] = page.skipped.get("no_number", 0) + 1
            continue
        if not title:
            page.errors.append((match.group(1), "a row without a title"))
            continue
        pdf = absolute(page_url, first.href)
        page.rows.append(MiRow(number=match.group(1), title=title, source_url=pdf, text_url=pdf))
    current = _current_year(text, page_url)
    if current is None:
        page.next_url = None
    else:
        years, this_year = current
        earlier = [year for year, _chosen in years if year < this_year]
        page.next_url = absolute(page_url, f"?year={max(earlier)}") if earlier else None
    return page


def _current_year(html: str, page_url: str) -> tuple[list[tuple[int, bool]], int] | None:
    menu = re.search(r"<select name=\"year\"[\s\S]*?</select>", html)
    years: list[tuple[int, bool]] = []
    if menu:
        years = [(int(y), bool(selected)) for y, selected in _YEAR.findall(menu.group(0))]
    found = re.search(r"[?&]year=(\d{4})", page_url)
    if found:
        return years, int(found.group(1))
    selected = next((year for year, chosen in years if chosen), None)
    if selected is not None:
        return years, selected
    return (years, max(year for year, _ in years)) if years else None


def parse_date(text: str | None) -> date | None:
    """The order's signed date from its own text ("Date: March 8, 2026"). None when absent."""
    if not text:
        return None
    found = _DATE.search(text)
    if not found:
        return None
    try:
        return datetime.strptime(found.group(1), "%B %d, %Y").date()
    except ValueError:
        return None


def snap(row: MiRow, signed_on: date) -> OrderSnap:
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


__all__ = ["MiPage", "MiRow", "parse_date", "parse_list", "parse_pdf", "snap"]
