"""Hawaii Governor's executive orders from the Newsroom category (K-569).

The WordPress category lists ten posts a page over three pages. Each post has an h3 link to the
order's PDF and a posted date. The title carries the number ("Executive Order 26-02", "EO 25-05",
"Land Executive Order 4695"); one early order's number is only in its PDF file name. A news
release about an order has no number and is counted as no_number. The list prints no signing
date, only the posted date, which Kestrel stores as the order's date (decision 0607). Hawaii has
no status column, so an order starts in effect.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from html.parser import HTMLParser

from kestrel_ingest.orders.links import absolute
from kestrel_ingest.orders.pdf import parse_pdf
from kestrel_ingest.orders.snapshot import (
    ListPage,
    OrderParseError,
    OrderSkipped,
    OrderSnap,
)

_NUMBER = re.compile(r"(?:Executive\s+Order|EO)\s*(?:No\.?|NO\.?)?\s*(\d{2}-\d{2}|\d{4})", re.I)
_FILE_NUMBER = re.compile(r"(?:Executive[-_ ]Order[-_ ]No\.?|EO)[-_ ]?(\d{2}-\d{2})", re.I)
_PAGE = re.compile(r"/page/(\d+)/")
_SEPARATOR = re.compile(r"^[:\-\u2013\u2014]\s*")


class _Posts(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[dict[str, str]] = []
        self._item: dict[str, str] | None = None
        self._field: str | None = None
        self._text: list[str] = []
        self._depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        classes = a.get("class", "").split()
        if tag == "div" and "post" in classes and self._item is None:
            self._item = {"title": "", "date": "", "href": ""}
            self._field = None
            self._depth = 1
        elif self._item is not None:
            if tag == "div":
                self._depth += 1
            elif tag == "h3":
                self._field, self._text = "title", []
            elif tag == "p" and "meta-info" in classes:
                self._field, self._text = "date", []
            elif tag == "a" and self._field == "title":
                self._item["href"] = a.get("href", "")

    def handle_endtag(self, tag: str) -> None:
        if self._item is None:
            return
        if tag == "div":
            self._depth -= 1
            if self._depth == 0:
                self.items.append(self._item)
                self._item = None
                self._field = None
        elif tag == "h3" and self._field == "title":
            self._item["title"] = " ".join("".join(self._text).split())
            self._field = None
        elif tag == "p" and self._field == "date":
            self._item["date"] = " ".join("".join(self._text).split())
            self._field = None

    def handle_data(self, data: str) -> None:
        if self._field is not None:
            self._text.append(data)


def _number(shown: str, href: str) -> tuple[str | None, str | None]:
    """The order's number and the title's text after it, from the title or the PDF file name."""
    match = _NUMBER.search(shown)
    if match is not None:
        rest = _SEPARATOR.sub("", shown[match.end() :].strip()).strip()
        return match.group(1), rest or None
    file = _FILE_NUMBER.search(href)
    if file is not None:
        return file.group(1), None
    return None, None


def _signed_on(text: str) -> date:
    match = re.search(r"Posted on ([A-Za-z]{3} \d{1,2}, \d{4})", text)
    if match is None:
        raise OrderSkipped("no_date")
    try:
        return datetime.strptime(match.group(1), "%b %d, %Y").date()
    except ValueError as err:
        raise OrderSkipped("no_date") from err


def _row(item: dict[str, str], page_url: str) -> OrderSnap:
    shown = item["title"].strip()
    href = item["href"].strip()
    if not shown or not href:
        raise OrderParseError("a post without a title or link")
    number, rest = _number(shown, href)
    if not number:
        raise OrderSkipped("no_number")
    date_text = item["date"].strip()
    if not date_text:
        raise OrderSkipped("no_date")
    signed = _signed_on(date_text)
    url = absolute(page_url, href).split("#", 1)[0]
    pdf = url.lower().split("?")[0].endswith(".pdf")
    return OrderSnap(
        number=number,
        title=rest or shown,
        signed_on=signed,
        issued_by=None,
        status="in_effect",
        source_status=None,
        notes=None,
        published_on=None,
        citation=None,
        source_url=url,
        text_url=url if pdf else None,
    )


def parse_list(body: bytes, page_url: str) -> ListPage:
    html = body.decode("utf-8", "replace")
    posts = _Posts()
    posts.feed(html)
    posts.close()
    page = ListPage()
    pages = [int(n) for n in _PAGE.findall(html)]
    page.last_page = max(pages, default=1)
    for item in posts.items:
        try:
            page.orders.append(_row(item, page_url))
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except OrderParseError as err:
            page.errors.append((item["title"] or "?", str(err)))
    return page


__all__ = ["parse_list", "parse_pdf"]
