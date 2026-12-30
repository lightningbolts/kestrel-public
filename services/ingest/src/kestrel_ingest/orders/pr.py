"""Puerto Rico Governor's executive orders from estado.pr.gov (K-568).

The Webflow list shows 50 cards a page. Each card links the order's PDF on docs.pr.gov and
prints the number (OE-2026-056), the status in Spanish (Activa, Derogada, Enmendada), the date
(11/12/26), and the title. Puerto Rico is the only source in this batch with a status column:
Activa and Enmendada stay in effect, Derogada is rescinded, and the source's own word is kept
in `source_status` (decision 0606).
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
    Status,
)

_NUMBER = re.compile(r"OE-\d{4}-\d{3}")
_DATES = ("%m/%d/%y", "%m/%d/%Y")
# Puerto Rico's own status words. An amended order is still in effect, as amended.
_STATUS: dict[str, Status] = {
    "Activa": "in_effect",
    "Enmendada": "in_effect",
    "Derogada": "rescinded",
}


class _Cards(HTMLParser):
    """Collect one dict per `document-card-3 ordenes` block."""

    _FIELDS = {"name": "number", "status": "status", "titulo": "title"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cards: list[dict[str, str]] = []
        self._card: dict[str, str] | None = None
        self._depth = 0
        self._field: str | None = None
        self._field_depth = 0
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "div":
            classes = a.get("class", "").split()
            if self._card is None:
                if "document-card-3" in classes:
                    self._card = {"number": "", "status": "", "title": "", "date": "", "href": ""}
                    self._depth = 1
                return
            self._depth += 1
            if self._field is None:
                field = self._FIELDS.get(a.get("fs-cmsfilter-field", "").lower())
                if field is None and "fecha-3" in classes and not self._card["date"]:
                    field = "date"
                if field is not None:
                    self._field, self._field_depth, self._text = field, self._depth, []
        elif self._card is not None and tag == "a" and not self._card["href"]:
            self._card["href"] = a.get("href", "")

    def handle_endtag(self, tag: str) -> None:
        if self._card is None or tag != "div":
            return
        if self._field is not None and self._depth == self._field_depth:
            self._card[self._field] = " ".join("".join(self._text).split())
            self._field, self._text = None, []
        self._depth -= 1
        if self._depth == 0:
            self.cards.append(self._card)
            self._card = None

    def handle_data(self, data: str) -> None:
        if self._field is not None:
            self._text.append(data)


def _date(text: str) -> date:
    for fmt in _DATES:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise OrderSkipped("no_date")


def _row(card: dict[str, str], page_url: str) -> OrderSnap:
    number = card["number"].strip()
    title = card["title"].strip()
    href = card["href"].strip()
    status_word = card["status"].strip()
    if not _NUMBER.fullmatch(number):
        raise OrderSkipped("no_number")
    if not title or not href:
        raise OrderParseError("a card without a title or link")
    if status_word and status_word not in _STATUS:
        raise OrderParseError(f"unknown status {status_word!r}")
    signed = _date(card["date"].strip())
    pdf = absolute(page_url, href)
    return OrderSnap(
        number=number,
        title=title,
        signed_on=signed,
        issued_by=None,
        status=_STATUS.get(status_word, "in_effect"),
        source_status=status_word or None,
        notes=None,
        published_on=None,
        citation=None,
        source_url=pdf,
        text_url=pdf,
    )


class _Next(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.href: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "a" and "w-pagination-next" in a.get("class", "").split() and self.href is None:
            self.href = a.get("href", "")


def parse_list(body: bytes, page_url: str) -> ListPage:
    cards = _Cards()
    cards.feed(body.decode("utf-8", "replace"))
    cards.close()
    page = ListPage()
    for card in cards.cards:
        number = card["number"].strip()
        try:
            page.orders.append(_row(card, page_url))
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except OrderParseError as err:
            page.errors.append((number or "?", str(err)))
    nxt = _Next()
    nxt.feed(body.decode("utf-8", "replace"))
    nxt.close()
    if nxt.href:
        page.next_url = absolute(page_url, nxt.href)
    return page


__all__ = ["parse_list", "parse_pdf"]
