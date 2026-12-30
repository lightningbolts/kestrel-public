"""Virginia Governor's executive orders and executive directives (K-567).

The one-page list holds `p.eoselect` rows for executive orders and `p.edselect` rows for executive
directives; the same blocks appear twice on the page, so a row is stored once. Each row's link
text begins with the number ("EO-23", "ED-6") and its `em` holds the signed date. The link is the
order's PDF on the Governor's site, which is also its text. The number keeps its prefix so an
order and a directive with the same digits never collide (decision 0605).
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

_NUMBER = re.compile(r"(EO|ED)-(\d+)\s+(.*)", re.I)


class _Rows(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict[str, str]] = []
        self._row: dict[str, str] | None = None
        self._in_link = False
        self._in_em = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "p":
            classes = a.get("class", "").split()
            if self._row is None and ("eoselect" in classes or "edselect" in classes):
                self._row = {
                    "kind": "eo" if "eoselect" in classes else "ed",
                    "href": "",
                    "link": "",
                    "date": "",
                }
        elif self._row is not None:
            if tag == "a" and not self._row["href"]:
                self._row["href"] = a.get("href", "")
                self._in_link = True
            elif tag == "em":
                self._in_em = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._in_link = False
        elif tag == "em":
            self._in_em = False
        elif tag == "p" and self._row is not None:
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._row is None:
            return
        if self._in_link:
            self._row["link"] += data
        if self._in_em:
            self._row["date"] += data


def _row(row: dict[str, str], page_url: str) -> OrderSnap:
    text = " ".join(row["link"].split())
    m = _NUMBER.match(text)
    if not m:
        raise OrderSkipped("no_number")
    title = m.group(3).strip()
    date_text = row["date"].strip()
    href = row["href"].strip()
    if not title or not href:
        raise OrderParseError("a row without a title or link")
    if not date_text:
        raise OrderSkipped("no_date")
    try:
        signed = datetime.strptime(date_text, "%B %d, %Y").date()
    except ValueError as err:
        raise OrderSkipped("no_date") from err
    pdf = absolute(page_url, href)
    return OrderSnap(
        number=f"{m.group(1).upper()}-{m.group(2)}",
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
        order_type="executive_order" if row["kind"] == "eo" else "executive_directive",
    )


def parse_list(body: bytes, page_url: str) -> ListPage:
    text = body.decode("utf-8", "replace")
    rows = _Rows()
    rows.feed(text)
    rows.close()
    page = ListPage()
    seen: set[tuple[str, str]] = set()
    for row in rows.rows:
        try:
            snap = _row(row, page_url)
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except OrderParseError as err:
            page.errors.append((row["link"].strip() or "?", str(err)))
        else:
            key = (snap.order_type, snap.number)
            if key not in seen:
                seen.add(key)
                page.orders.append(snap)
    page.next_url = next_page(page_url, text)
    return page


__all__ = ["parse_list", "parse_pdf"]
