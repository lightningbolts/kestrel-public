"""Montana Governor's executive orders from the Governor's Office list (K-169).

The one-page list is a stack of Bootstrap cards. Each card's h2 links to the PDF and holds the
title, its h3 holds "Executive Order 11-2026", and its p holds the date. Montana prints no status
column, so an order starts in effect. One card misspells "Order" as "Ordcr"; the number still
reads (decision 0596).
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


class _Cards(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cards: list[dict[str, str]] = []
        self._card: dict[str, str] | None = None
        self._depth = 0
        self._field: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        classes = a.get("class", "").split()
        if tag == "div":
            if self._card is None and "card" in classes:
                self._card = {"title": "", "number": "", "date": "", "href": ""}
                self._depth = 1
            elif self._card is not None:
                self._depth += 1
        elif self._card is not None:
            if tag == "h2":
                self._field, self._text = "title", []
            elif tag == "h3":
                self._field, self._text = "number", []
            elif tag == "p" and not self._card["date"]:
                self._field, self._text = "date", []
            elif tag == "a" and self._field == "title":
                self._card["href"] = a.get("href", "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "div" and self._card is not None:
            self._depth -= 1
            if self._depth == 0:
                self.cards.append(self._card)
                self._card = None
        elif tag in ("h2", "h3", "p") and self._card is not None and self._field:
            self._card[self._field] = " ".join("".join(self._text).split())
            self._field = None

    def handle_data(self, data: str) -> None:
        if self._field:
            self._text.append(data)


_NUMBER = re.compile(r"(\d{1,2})\s*-\s*(\d{4})")


def _row(card: dict[str, str], page_url: str) -> OrderSnap:
    m = _NUMBER.search(card["number"])
    title = card["title"].strip()
    date_text = card["date"].strip()
    href = card["href"].strip()
    if not m or not title or not date_text or not href:
        raise OrderParseError("a card without a number, title, date, or link")
    try:
        signed = datetime.strptime(date_text, "%B %d, %Y").date()
    except ValueError as err:
        raise OrderParseError(f"bad date {date_text!r}") from err
    pdf = absolute(page_url, href)
    return OrderSnap(
        number=f"{int(m.group(1))}-{m.group(2)}",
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
    cards = _Cards()
    cards.feed(body.decode("utf-8", "replace"))
    cards.close()
    page = ListPage()
    for card in cards.cards:
        try:
            page.orders.append(_row(card, page_url))
        except OrderParseError as err:
            page.errors.append((card["number"] or "?", str(err)))
    return page


__all__ = ["parse_list", "parse_pdf"]
