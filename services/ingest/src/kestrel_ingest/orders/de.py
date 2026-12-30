"""Delaware Governor's executive orders from the Governor's Office list (K-566).

The one-page list is a WordPress archive. Each order's li is marked with its year and holds a
link to the order's detail page ("Executive Order #29"), the title, the date signed, and a link
to the official PDF. Delaware prints no status column, so an order starts in effect. The archive
pager is followed to its end; the Governor's site lists the current and previous year, and older
orders are on the Public Archives site it links to.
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


class _List(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[dict[str, str]] = []
        self._item: dict[str, str] | None = None
        self._field: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        classes = a.get("class", "").split()
        if tag == "li" and "data-year" in a:
            self._item = {"number": "", "title": "", "date": "", "href": "", "pdf": ""}
            self._field = None
            return
        if self._item is None:
            return
        if tag == "a":
            href = a.get("href", "")
            if "text-primary" in classes and not self._item["number"]:
                self._field, self._text = "number", []
                self._item["href"] = href
            elif href.lower().endswith(".pdf") and not self._item["pdf"]:
                self._item["pdf"] = href
        elif tag == "div" and "my-1" in classes:
            self._field, self._text = "title", []
        elif tag == "span" and not self._item["date"] and self._field is None:
            self._field, self._text = "date", []

    def handle_endtag(self, tag: str) -> None:
        if self._item is None:
            return
        if tag == "li":
            self.items.append(self._item)
            self._item = None
            self._field = None
        elif tag in ("a", "div", "span") and self._field:
            self._item[self._field] = " ".join("".join(self._text).split())
            self._field = None

    def handle_data(self, data: str) -> None:
        if self._field:
            self._text.append(data)


_NUMBER = re.compile(r"#\s*(\d+)")


def _row(item: dict[str, str], page_url: str) -> OrderSnap:
    match = _NUMBER.search(item["number"])
    if not match:
        raise OrderSkipped("no_number")
    title = item["title"].strip()
    href = item["href"].strip()
    pdf = item["pdf"].strip()
    if not title or not href or not pdf:
        raise OrderParseError("a row without a title, detail page, or PDF")
    try:
        signed = datetime.strptime(item["date"].strip(), "%B %d, %Y").date()
    except ValueError as err:
        raise OrderSkipped("no_date") from err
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
        source_url=absolute(page_url, href),
        text_url=absolute(page_url, pdf),
    )


def parse_list(body: bytes, page_url: str) -> ListPage:
    html = body.decode("utf-8", "replace")
    listing = _List()
    listing.feed(html)
    listing.close()
    page = ListPage()
    for item in listing.items:
        try:
            page.orders.append(_row(item, page_url))
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except OrderParseError as err:
            page.errors.append((item["number"] or item["title"] or "?", str(err)))
    # WordPress prints a rel=next link in the head; page 2 has none, so the pager ends.
    found = re.search(r'<link[^>]+rel="next"[^>]+href="([^"]+)"', html)
    if found is None:
        found = re.search(r'<link[^>]+href="([^"]+)"[^>]+rel="next"', html)
    page.next_url = absolute(page_url, found.group(1)) if found else None
    return page


__all__ = ["parse_list", "parse_pdf"]
