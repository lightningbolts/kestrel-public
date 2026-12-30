"""Maryland Governor's executive orders from the Governor's listing (K-570).

The listing is a stack of `li.maryland-listing-item` cards. Each card's title span reads
"Title (EO# 01.01.2026.22)" or "EO 01.01.2026.22 Title"; the number is the state's
year.month.day.sequence and the card's date is the signed date. The link is the order's PDF.
Maryland prints no status column, so an order starts in effect. A handful of older cards carry
no number; they are skipped as `no_number` (decision 0608). The pager is followed by its
`rel="next"` link, with the opaque `instance_overrides_key` the page itself gives.
"""

from __future__ import annotations

import html
import re
from datetime import datetime

from kestrel_ingest.orders.links import absolute
from kestrel_ingest.orders.pdf import parse_pdf
from kestrel_ingest.orders.snapshot import ListPage, OrderSnap

_NUMBER = re.compile(r"EO\s*#?\s*(\d{2}\.\d{2}\.\d{4}\.\d{2})")
_PARENTHESISED = re.compile(r"\(\s*EO\s*#?\s*\d{2}\.\d{2}\.\d{4}\.\d{2}\s*\)")
_TAG = re.compile(r"<[^>]+>")
_TITLE = re.compile(r'<span class="maryland-link__document-title">(?P<title>.*?)</span>', re.S)
_HREF = re.compile(r'<a class="maryland-listing-item__title" href="(?P<href>[^"]+)"')
_DATE = re.compile(r'<div class="maryland-listing-item__date">(?P<date>.*?)</div>', re.S)
_NEXT = re.compile(r'<a\b[^>]*href="(?P<href>[^"]+)"[^>]*rel="next"', re.S)


def _clean(value: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", value)).split())


def _row(block: str, page_url: str) -> OrderSnap:
    title_html = _TITLE.search(block)
    href_html = _HREF.search(block)
    date_html = _DATE.search(block)
    if not title_html or not href_html or not date_html:
        raise ValueError("a card without a title, link, or date")
    title = _clean(title_html.group("title"))
    match = _NUMBER.search(title)
    if not match:
        raise LookupError("no_number")
    title = _PARENTHESISED.sub("", title)
    title = re.sub(r"^EO\s*#?\s*\d{2}\.\d{2}\.\d{4}\.\d{2}\s*[-–—]?\s*", "", title)
    title = title.strip(" -–—")
    if not title:
        raise ValueError("a card without a title")
    try:
        signed = datetime.strptime(_clean(date_html.group("date")), "%B %d, %Y").date()
    except ValueError as err:
        raise ValueError("a card without a usable date") from err
    pdf = absolute(page_url, href_html.group("href"))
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
        source_url=pdf,
        text_url=pdf,
    )


def parse_list(body: bytes, page_url: str) -> ListPage:
    text = body.decode("utf-8", "replace")
    page = ListPage()
    for block in text.split('<li class="maryland-listing-item">')[1:]:
        try:
            page.orders.append(_row(block, page_url))
        except LookupError:
            page.skipped["no_number"] = page.skipped.get("no_number", 0) + 1
        except ValueError as err:
            page.errors.append((_clean(block)[:40] or "?", str(err)))
    next_link = _NEXT.search(text)
    page.next_url = absolute(page_url, next_link.group("href")) if next_link else None
    return page


__all__ = ["parse_list", "parse_pdf"]
