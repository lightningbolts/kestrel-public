"""Missouri Governor's executive orders from the Governor's Office list (K-567).

The list is a Drupal view, fifteen rows a page. Each row holds the signed date as both a
`<time>` and the date the page prints, the order number and its official page on the Secretary of
State's site, and a description. The description of one order sometimes says a later order
rescinds it ("Executive Order 26-19 is rescinded"), so a row is marked rescinded when another row
on the same page names it (decision 0605). Missouri prints no status column; every other order
starts in effect. The order's full text is on the Secretary of State's HTML page, so `text_url`
stays empty and the page links the official copy.
"""

from __future__ import annotations

import re
from dataclasses import replace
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
        if tag == "div":
            if self._row is None and "views-row" in a.get("class", "").split():
                self._row = {"text": "", "href": "", "link": "", "time": ""}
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
        elif tag == "div" and self._row is not None:
            self._depth -= 1
            if self._depth == 0:
                self.rows.append(self._row)
                self._row = None

    def handle_data(self, data: str) -> None:
        if self._row is None:
            return
        self._row["text"] += data
        if self._in_link:
            self._row["link"] += data
        if self._in_time:
            self._row["time"] += data


_NUMBER = re.compile(r"Executive Order\s+(\d{1,2}-\d{1,2})", re.I)
_RESCINDED = re.compile(r"Executive Order\s+(\d{1,2}-\d{1,2})\s+is\s+rescinded", re.I)


def _title(text: str, link: str) -> str:
    full = " ".join(text.split())
    label = " ".join(link.split())
    rest = full.split(label, 1)[1] if label and label in full else ""
    return rest.lstrip(" \u00a0\u2013\u2014-:").strip()


def _row(row: dict[str, str], page_url: str) -> OrderSnap:
    text = " ".join(row["text"].split())
    m = _NUMBER.search(row["link"] or text)
    if not m:
        raise OrderSkipped("no_number")
    href = row["href"].strip()
    title = _title(row["text"], row["link"])
    date_text = row["time"].strip()
    if not href or not title:
        raise OrderParseError("a row without a title or link")
    if not date_text:
        raise OrderSkipped("no_date")
    try:
        signed = datetime.strptime(date_text, "%m/%d/%Y").date()
    except ValueError as err:
        raise OrderSkipped("no_date") from err
    page = absolute(page_url, href)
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
        source_url=page,
        text_url=None,
    )


def parse_list(body: bytes, page_url: str) -> ListPage:
    text = body.decode("utf-8", "replace")
    rows = _Rows()
    rows.feed(text)
    rows.close()
    page = ListPage()
    descriptions: dict[str, str] = {}
    for row in rows.rows:
        try:
            snap = _row(row, page_url)
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except OrderParseError as err:
            page.errors.append((row["link"].strip() or "?", str(err)))
        else:
            page.orders.append(snap)
            descriptions[snap.number] = " ".join(row["text"].split())
    # A row that names another order as rescinded changes that order's status (decision 0605).
    for description in descriptions.values():
        for m in _RESCINDED.finditer(description):
            for i, order in enumerate(page.orders):
                if order.number == m.group(1):
                    page.orders[i] = replace(
                        order,
                        status="rescinded",
                        source_status=f"Executive Order {m.group(1)} is rescinded",
                    )
    page.next_url = next_page(page_url, text)
    return page


__all__ = ["parse_list", "parse_pdf"]
