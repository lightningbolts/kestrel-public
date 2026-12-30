"""New York Governor's executive orders from the Governor's Office list (K-567).

The list is a Drupal view, ten orders a page. Each card has the title ("No. 65.2: ..."), the
signed date and time, a link to the order's page, and a link to its PDF. New York prints no status
column, so an order starts in effect. The PDF is the text URL; the order's page is the official
link. The PDFs are image scans, so the stored text stays null and the page links the official copy
(decision 0605).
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
        if tag == "article":
            if self._card is None and "node--type-executive-order" in classes:
                self._card = {"title": "", "date": "", "page": "", "pdf": ""}
                self._depth = 1
            elif self._card is not None:
                self._depth += 1
        elif self._card is not None:
            if tag == "h3":
                self._field, self._text = "title", []
            elif tag == "div" and "content-dates" in classes:
                self._field, self._text = "date", []
            elif tag == "div" and "content-document" in classes:
                self._field, self._text = "document", []
            elif tag == "a":
                if self._field == "title" and not self._card["page"]:
                    self._card["page"] = a.get("href", "")
                elif self._field == "document" and not self._card["pdf"]:
                    self._card["pdf"] = a.get("href", "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "article" and self._card is not None:
            self._depth -= 1
            if self._depth == 0:
                self.cards.append(self._card)
                self._card = None
        elif self._card is not None and self._field in ("title", "date"):
            if (tag == "h3" and self._field == "title") or (tag == "div" and self._field == "date"):
                self._card[self._field] = " ".join("".join(self._text).split())
                self._field = None
        elif tag == "div" and self._field == "document":
            self._field = None

    def handle_data(self, data: str) -> None:
        if self._field in ("title", "date"):
            self._text.append(data)


_NUMBER = re.compile(r"No\.?\s*(\d+(?:\.\d+)?)\s*:?\s*(.*)", re.I)
_DATE = re.compile(r"[A-Z][a-z]{2}\s+\d{1,2},\s+\d{4}")


def _row(card: dict[str, str], page_url: str) -> OrderSnap:
    m = _NUMBER.search(card["title"])
    if not m:
        raise OrderSkipped("no_number")
    date_text = _DATE.search(card["date"])
    if date_text is None:
        raise OrderSkipped("no_date")
    title = m.group(2).strip() or card["title"].strip()
    page = card["page"].strip()
    if not title or not page:
        raise OrderParseError("a card without a title or link")
    try:
        signed = datetime.strptime(date_text.group(0), "%b %d, %Y").date()
    except ValueError as err:
        raise OrderSkipped("no_date") from err
    source = absolute(page_url, page)
    pdf = absolute(page_url, card["pdf"]) if card["pdf"].strip() else None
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
        source_url=source,
        text_url=pdf,
    )


def parse_list(body: bytes, page_url: str) -> ListPage:
    text = body.decode("utf-8", "replace")
    cards = _Cards()
    cards.feed(text)
    cards.close()
    page = ListPage()
    for card in cards.cards:
        try:
            page.orders.append(_row(card, page_url))
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except OrderParseError as err:
            page.errors.append((card["title"] or "?", str(err)))
    page.next_url = next_page(page_url, text)
    return page


__all__ = ["parse_list", "parse_pdf"]
