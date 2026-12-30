"""Connecticut Governor's executive orders from the Governor's actions list (K-569).

The list is a stack of Sitecore articles, ten to a page (23 pages and 230 orders today, back to
1971). Each article has a date, a title link to the order's PDF, and a description. Before 2019
each governor restarted the numbering, and those titles name the governor ("Governor M. Jodi Rell
- Executive Order No. 14"), so the stored number carries the surname ("Rell-14") to keep the
(jurisdiction, number) key unique. Connecticut prints no status column, so an order starts in
effect (decision 0607).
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

_PAGE = re.compile(r"Page\s+\d+\s+of\s+(\d+)")
_DATES = ("%m/%d/%Y", "%m/%d/%y")
_NUMBER = re.compile(r"Executive\s+Order\s+No\.?\s*([A-Za-z0-9][A-Za-z0-9-]*)", re.I)
_GOVERNOR = re.compile(r"^\s*Governor\s+(.+?)\s*(?:[-\u2013]\s*)?Executive\s+Order", re.I)


class _List(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[dict[str, str]] = []
        self._item: dict[str, str] | None = None
        self._field: str | None = None
        self._text: list[str] = []
        self._depth = 0
        self._field_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        classes = a.get("class", "").split()
        if tag == "article" and "new-cg-c-press-rel__item" in classes:
            self._item = {"date": "", "title": "", "href": "", "desc": ""}
            self._field = None
            self._depth = 0
        elif self._item is not None:
            if tag == "div":
                self._depth += 1
                if self._field is None:
                    if "new-cg-c-press-rel__date" in classes:
                        self._field, self._text = "date", []
                    elif "new-cg-c-press-rel__title" in classes:
                        self._field, self._text = "title", []
                    elif "new-cg-c-press-rel__desc" in classes:
                        self._field, self._text = "desc", []
                    if self._field is not None:
                        self._field_depth = self._depth
            elif tag == "a" and self._field == "title":
                self._item["href"] = a.get("href", "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "article" and self._item is not None:
            self.items.append(self._item)
            self._item = None
            self._field = None
        elif tag == "div" and self._item is not None:
            if self._field is not None and self._depth == self._field_depth:
                self._item[self._field] = " ".join("".join(self._text).split())
                self._field = None
            self._depth -= 1

    def handle_data(self, data: str) -> None:
        if self._field is not None:
            self._text.append(data)


def _number(title: str) -> str | None:
    match = _NUMBER.search(title)
    if match is None:
        return None
    governor = _GOVERNOR.search(title)
    if governor is None:
        return match.group(1)
    # Each administration restarts at 1, so the same number appears under several governors.
    surname = re.split(r"\s+", governor.group(1).replace(".", "").strip())[-1]
    return f"{surname}-{match.group(1)}"


def _signed_on(text: str) -> date:
    for fmt in _DATES:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise OrderSkipped("no_date")


def _row(item: dict[str, str], page_url: str) -> OrderSnap:
    shown = item["title"].strip()
    number = _number(shown)
    if not number:
        raise OrderSkipped("no_number")
    date_text = item["date"].strip()
    if not date_text:
        raise OrderSkipped("no_date")
    signed = _signed_on(date_text)
    href = item["href"].strip()
    if not href:
        raise OrderParseError("an article without a link")
    url = absolute(page_url, href)
    pdf = url.lower().split("?")[0].endswith(".pdf")
    return OrderSnap(
        number=number,
        title=item["desc"].strip() or shown,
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
    listing = _List()
    listing.feed(html)
    listing.close()
    page = ListPage()
    last = _PAGE.search(html)
    if last is not None:
        page.last_page = int(last.group(1))
    for item in listing.items:
        try:
            page.orders.append(_row(item, page_url))
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except OrderParseError as err:
            page.errors.append((item["title"] or "?", str(err)))
    return page


__all__ = ["parse_list", "parse_pdf"]
