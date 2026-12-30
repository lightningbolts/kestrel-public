"""Utah Governor's executive orders from the Governor's Office list (K-571).

The one page groups orders under a heading for each year and lists them as
"May 15, 2026: Executive Order 2026-01 Title" or, when the office prints no number,
"May 21, 2026: Title". A date without a year ("July 22:") takes the year of its section. Some
rows put the number before the link and some inside it, so the parser reads the whole row. Rows
with no number are counted as `no_number`, as batch 1 counts Nebraska's unnumbered declarations;
the 2021 list is entirely unnumbered. The office mislabels its 2022 orders "2023-01" through
"2023-07", which collide with the real 2023 orders, so the first row for a number is kept and the
repeat counts as `duplicate_number` (decision 0609). Utah prints no status column, so an order
starts in effect. The PDF is both the official link and the text.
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
    OrderSkipped,
    OrderSnap,
)

_DATE = re.compile(r"^([A-Z][a-z]{2,8})\.?\s+(\d{1,2})(?:,\s*(\d{4}))?\s*:")
_NUMBER = re.compile(r"(?:Executive\s+Order|EO)\s*(\d{4})\s*[-\u2013.]\s*(\d{1,2})", re.I)
_PREFIX = re.compile(
    r"^(?:Executive\s+Order|EO)\s*\d{4}\s*[-\u2013.]\s*\d{1,2}\s*[:\-\u2013]?\s*", re.I
)


class _Rows(HTMLParser):
    """Collect each list item with the year heading it sits under."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict[str, str]] = []
        self._row: dict[str, str] | None = None
        self._year: str | None = None
        self._heading: list[str] = []
        self._in_heading = False
        self._in_link = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "h2":
            self._heading, self._in_heading = [], True
        elif tag == "li":
            self._row = {"year": self._year or "", "text": "", "link": "", "href": ""}
            self._in_link = False
        elif tag == "a" and self._row is not None and not self._row["href"]:
            self._row["href"] = a.get("href", "")
            self._in_link = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "h2":
            self._in_heading = False
            heading = " ".join("".join(self._heading).split())
            self._year = heading if re.fullmatch(r"\d{4}", heading) else None
        elif tag == "a":
            self._in_link = False
        elif tag == "li" and self._row is not None:
            if self._row["year"]:
                self.rows.append(self._row)
            self._row = None
            self._in_link = False

    def handle_data(self, data: str) -> None:
        if self._in_heading:
            self._heading.append(data)
        if self._row is not None:
            self._row["text"] += data
            if self._in_link:
                self._row["link"] += data


def _row(row: dict[str, str], page_url: str) -> OrderSnap:
    text = " ".join(row["text"].split())
    number = _NUMBER.search(text)
    if number is None:
        raise OrderSkipped("no_number")
    date_match = _DATE.match(text)
    if date_match is None:
        raise OrderSkipped("no_date")
    month, day, year = date_match.groups()
    if year is None:
        year = row["year"]
    if not year:
        raise OrderSkipped("no_date")
    try:
        signed = datetime.strptime(f"{month[:3].title()} {int(day)} {int(year)}", "%b %d %Y").date()
    except ValueError as err:
        raise OrderSkipped("no_date") from err
    title = _PREFIX.sub("", " ".join(row["link"].split())).strip(" \u00a0:-\u2013") or text
    title = re.sub(r"\.pdf$", "", title, flags=re.I).strip()
    if not title:
        raise OrderParseError("a row without a title")
    href = row["href"].strip()
    if not href:
        raise OrderParseError("a row without a link")
    pdf = absolute(page_url, href)
    return OrderSnap(
        number=f"{int(number.group(1))}-{int(number.group(2)):02d}",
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
    rows = _Rows()
    rows.feed(body.decode("utf-8", "replace"))
    rows.close()
    page = ListPage()
    seen: set[str] = set()
    for row in rows.rows:
        text = " ".join(row["text"].split())
        # Navigation and footer lists also use `li`; an order row starts with its date.
        if not _DATE.match(text):
            continue
        try:
            snap = _row(row, page_url)
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except OrderParseError as err:
            page.errors.append((" ".join(row["text"].split())[:80] or "?", str(err)))
        else:
            if snap.number in seen:
                page.skipped["duplicate_number"] = page.skipped.get("duplicate_number", 0) + 1
                continue
            seen.add(snap.number)
            page.orders.append(snap)
    page.next_url = None  # one page
    return page


__all__ = ["parse_list", "parse_pdf"]
