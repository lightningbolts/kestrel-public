"""North Carolina Governor's executive orders from the Governor's Office list (K-567).

The list is a Drupal table, twenty rows a page. The first cell holds "Executive Order No. 42:
..." and a link to the order's page; the second holds the signed date. The list also carries
Council of State concurrence documents, which are not orders; they are skipped and counted, not
stored (decision 0605). North Carolina prints no status column, so an order starts in effect.
The order's page is the official link and its full text is not read.
"""

from __future__ import annotations

import re
from datetime import datetime
from html.parser import HTMLParser

from kestrel_ingest.orders.links import absolute, next_page
from kestrel_ingest.orders.pdf import parse_pdf
from kestrel_ingest.orders.snapshot import (
    ListPage,
    OrderParseError,
    OrderSkipped,
    OrderSnap,
)


class _Rows(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict[str, str]] = []
        self._row: dict[str, str] | None = None
        self._depth = 0
        self._in_link = False
        self._in_time = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "tr":
            if self._row is None and "nc-doc-row" in a.get("class", "").split():
                self._row = {"link": "", "href": "", "date": ""}
                self._depth = 1
            elif self._row is not None:
                self._depth += 1
        elif self._row is not None:
            if tag == "a" and not self._row["href"]:
                self._row["href"] = a.get("href", "")
                self._in_link = True
            elif tag == "time":
                self._in_time = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._in_link = False
        elif tag == "time":
            self._in_time = False
        elif tag == "tr" and self._row is not None:
            self._depth -= 1
            if self._depth == 0:
                self.rows.append(self._row)
                self._row = None

    def handle_data(self, data: str) -> None:
        if self._row is None:
            return
        if self._in_link:
            self._row["link"] += data
        if self._in_time:
            self._row["date"] += data


_NUMBER = re.compile(r"Executive Order\s*(?:No\.?\s*)?(\d{1,3})", re.I)


def _row(row: dict[str, str], page_url: str) -> OrderSnap:
    text = " ".join(row["link"].split())
    if "concurrence" in text.lower():
        raise OrderSkipped("not_an_order")
    m = _NUMBER.search(text)
    if not m:
        raise OrderSkipped("no_number")
    title = text[m.end() :].lstrip(" \u00a0-:").strip() or text
    date_text = row["date"].strip()
    if not date_text:
        raise OrderSkipped("no_date")
    href = row["href"].strip()
    if not href:
        raise OrderParseError("a row without a link")
    try:
        signed = datetime.strptime(date_text, "%B %d, %Y").date()
    except ValueError as err:
        raise OrderSkipped("no_date") from err
    return OrderSnap(
        number=m.group(1),
        title=title,
        signed_on=signed,
        issued_by=None,
        status="in_effect",
        source_status=None,
        notes=None,
        published_on=None,
        citation=None,
        source_url=absolute(page_url, href),
        text_url=None,
    )


def parse_list(body: bytes, page_url: str) -> ListPage:
    text = body.decode("utf-8", "replace")
    rows = _Rows()
    rows.feed(text)
    rows.close()
    page = ListPage()
    for row in rows.rows:
        try:
            page.orders.append(_row(row, page_url))
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except OrderParseError as err:
            page.errors.append((row["link"].strip() or "?", str(err)))
    page.next_url = next_page(page_url, text)
    return page


__all__ = ["parse_list", "parse_pdf"]
