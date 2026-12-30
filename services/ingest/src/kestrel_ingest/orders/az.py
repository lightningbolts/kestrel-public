"""Arizona Governor's executive orders from the Governor's Office list (K-566).

The one-page list is a stack of Drupal 7 nodes. Each node's h4 links to the order's detail page
and holds the title, its h3.category holds "Executive Order: 2026-03", and its div.date holds
the date signed. Arizona prints no status column, so an order starts in effect. The detail page
carries the order's text in its body field and links the official PDF, so the text is read from
the detail page rather than a tokenised download link. Arizona's robots.txt asks for a 10 second
crawl delay, which the shared fetcher honours.
"""

from __future__ import annotations

import re
from datetime import datetime
from html.parser import HTMLParser

from kestrel_ingest.orders.links import absolute
from kestrel_ingest.orders.pdf import MIN_TEXT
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
        self._date_depth: int | None = None
        self._field: str | None = None
        self._text: list[str] = []
        self._next: str | None = None
        self._want_next = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        classes = a.get("class", "").split()
        if tag == "li" and "pager-next" in classes:
            self._want_next = True
        elif tag == "a" and self._want_next:
            self._next = a.get("href", "")
            self._want_next = False
        if tag == "div":
            if self._card is None and "node-executive-order" in classes:
                self._card = {"title": "", "number": "", "date": "", "href": ""}
                self._depth = 1
                return
            if self._card is not None:
                self._depth += 1
                if "date" in classes and not self._card["date"] and self._field is None:
                    self._field, self._text = "date", []
                    self._date_depth = self._depth
                return
        if self._card is None:
            return
        if tag == "h4":
            self._field, self._text = "title", []
        elif tag == "h3" and "category" in classes:
            self._field, self._text = "number", []
        elif tag == "a" and self._field == "title":
            self._card["href"] = a.get("href", "")

    def handle_endtag(self, tag: str) -> None:
        if self._card is None:
            return
        if tag == "div":
            if self._field == "date" and self._depth == self._date_depth:
                self._card["date"] = " ".join("".join(self._text).split())
                self._field, self._date_depth = None, None
            self._depth -= 1
            if self._depth == 0:
                self.cards.append(self._card)
                self._card = None
        elif tag in ("h4", "h3") and self._field in ("title", "number"):
            self._card[self._field] = " ".join("".join(self._text).split())
            self._field = None

    def handle_data(self, data: str) -> None:
        if self._field:
            self._text.append(data)


class _Body(HTMLParser):
    """The text inside the detail page's field-name-body div, one paragraph per line."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._depth = 0
        self._on = False
        self._skip = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "div":
            if not self._on and "field-name-body" in a.get("class", "").split():
                self._on, self._depth = True, 1
                return
            if self._on:
                self._depth += 1
        if not self._on:
            return
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("p", "li", "br", "h1", "h2", "h3", "h4", "tr", "div"):
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if not self._on:
            return
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag in ("p", "li", "h1", "h2", "h3", "h4", "tr"):
            self._parts.append("\n")
        if tag == "div":
            self._depth -= 1
            if self._depth == 0:
                self._on = False

    def handle_data(self, data: str) -> None:
        if self._on and not self._skip:
            self._parts.append(data)


_NUMBER = re.compile(r"(\d{4}-\d{2,3})")


def _row(card: dict[str, str], page_url: str) -> OrderSnap:
    match = _NUMBER.search(card["number"])
    if not match:
        raise OrderSkipped("no_number")
    title = card["title"].strip()
    href = card["href"].strip()
    if not title or not href:
        raise OrderParseError("a row without a title or link")
    date_text = card["date"].strip()
    try:
        signed = datetime.strptime(date_text, "%B %d, %Y").date()
    except ValueError as err:
        raise OrderSkipped("no_date") from err
    detail = absolute(page_url, href)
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
        source_url=detail,
        text_url=detail,
    )


def parse_list(body: bytes, page_url: str) -> ListPage:
    cards = _Cards()
    cards.feed(body.decode("utf-8", "replace"))
    cards.close()
    page = ListPage()
    for card in cards.cards:
        try:
            page.orders.append(_row(card, page_url))
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except OrderParseError as err:
            page.errors.append((card["number"] or card["title"] or "?", str(err)))
    page.next_url = absolute(page_url, cards._next) if cards._next else None
    return page


def parse_text(body: bytes) -> str | None:
    """The order's text from its detail page, one paragraph per line. None when absent."""
    found = _Body()
    found.feed(body.decode("utf-8", "replace"))
    found.close()
    lines = [" ".join(line.split()) for line in "".join(found._parts).splitlines()]
    text = "\n\n".join(line for line in lines if line).strip()
    return text if len(text) >= MIN_TEXT else None


__all__ = ["parse_list", "parse_text"]
