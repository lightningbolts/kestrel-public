"""West Virginia Governor's executive orders from the Governor's Office list (K-571).

The one page prints each order in a paragraph: "Executive Order 1-25: Establishing an economic
Backyard Brawl (1/14/2025)". The link to the order's PDF is on the West Virginia Secretary of
State's site (`readpdf.aspx?DocID=`), which is both the official link and the text. West Virginia
prints no status column, so an order starts in effect. The PDFs are scans, so the text reader
stores no text and the page links the official copy (decision 0609).
"""

from __future__ import annotations

import html
import re
from datetime import date

from kestrel_ingest.orders.links import absolute
from kestrel_ingest.orders.pdf import parse_pdf
from kestrel_ingest.orders.snapshot import (
    ListPage,
    OrderParseError,
    OrderSkipped,
    OrderSnap,
)

_PARAGRAPH = re.compile(r"<p\b[^>]*>(.*?)</p>", re.S | re.I)
_ANCHOR = re.compile(r"<a\b[^>]*href=\"([^\"]*)\"[^>]*>(.*?)</a>", re.S | re.I)
_NUMBER = re.compile(r"Executive Order\s*(\d{1,3})-(\d{2})", re.I)
_DATE = re.compile(r"\((\d{1,2})/(\d{1,2})/(\d{4})\)")


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _row(paragraph: str, page_url: str) -> OrderSnap:
    anchor = _ANCHOR.search(paragraph)
    if anchor is None:
        raise OrderSkipped("no_number")
    href = html.unescape(anchor.group(1))
    link = _text(anchor.group(2))
    full = _text(paragraph)
    number = _NUMBER.search(link) or _NUMBER.search(full)
    if number is None:
        raise OrderSkipped("no_number")
    date_match = _DATE.search(full)
    if date_match is None:
        raise OrderSkipped("no_date")
    month, day, year = (int(part) for part in date_match.groups())
    signed = date(year, month, day)
    if not href:
        raise OrderParseError("an order without a link")
    title = full.replace(link, "", 1)
    title = _DATE.sub("", title).strip(" \u00a0:-\u2013")
    if not title:
        title = link
    pdf = absolute(page_url, href)
    return OrderSnap(
        number=f"{int(number.group(1))}-{number.group(2)}",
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
    text = body.decode("utf-8", "replace")
    page = ListPage()
    for paragraph in _PARAGRAPH.findall(text):
        if "Executive Order" not in _text(paragraph):
            continue
        try:
            page.orders.append(_row(paragraph, page_url))
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except OrderParseError as err:
            page.errors.append((_text(paragraph)[:80] or "?", str(err)))
    page.next_url = None  # one page
    return page


__all__ = ["parse_list", "parse_pdf"]
