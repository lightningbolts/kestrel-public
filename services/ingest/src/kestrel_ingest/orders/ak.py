"""Alaska Governor's administrative orders from gov.alaska.gov (K-568).

Alaska calls them Administrative Orders, so `order_type` is `administrative_order`. The Divi list
shows 50 articles a page; the h3 holds "Administrative Order No. 364", the published span holds
the date, and the first paragraph of the post is the only title-like text on the list. Alaska
prints no status column, so an order starts in effect. The order itself lives on its article page,
which the adapter links but does not read into `full_text` (decision 0606).
"""

from __future__ import annotations

import html
import re
from datetime import datetime

from kestrel_ingest.orders.links import absolute
from kestrel_ingest.orders.pdf import parse_pdf
from kestrel_ingest.orders.snapshot import (
    ListPage,
    OrderParseError,
    OrderSkipped,
    OrderSnap,
)

_ARTICLE = re.compile(r"<article\b[^>]*admin-orders[^>]*>(.*?)</article>", re.S | re.I)
_H3 = re.compile(r'<h3 class="entry-title">\s*<a\s+href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_NUMBER = re.compile(r"Administrative Order\s+No\.?\s*(\d{1,4})", re.I)
_EXCERPT = re.compile(r'<div class="post-content-inner">(.*?)</div>', re.S)
_PUBLISHED = re.compile(r'<span class="published">([^<]+)</span>', re.I)
_NEXT = re.compile(r'<a\s+[^>]*href="([^"]+)"[^>]*>&laquo;\s*Older Entries</a>', re.I)


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _row(article: str, page_url: str) -> OrderSnap:
    h3 = _H3.search(article)
    if h3 is None:
        raise OrderParseError("an article without a title link")
    href, heading = h3.group(1), _text(h3.group(2))
    number = _NUMBER.search(heading)
    if number is None:
        raise OrderSkipped("no_number")
    published = _PUBLISHED.search(article)
    if published is None:
        raise OrderSkipped("no_date")
    try:
        signed = datetime.strptime(published.group(1).strip(), "%b %d, %Y").date()
    except ValueError as err:
        raise OrderSkipped("no_date") from err
    excerpt = _EXCERPT.search(article)
    title = _text(excerpt.group(1)) if excerpt else ""
    if not title:
        raise OrderParseError("an article without a title")
    detail = absolute(page_url, href)
    return OrderSnap(
        number=number.group(1),
        title=title,
        signed_on=signed,
        issued_by=None,
        status="in_effect",
        source_status=None,
        notes=None,
        published_on=None,
        citation=None,
        source_url=detail,
        # The order itself is the article body, not a PDF the text reader can parse.
        text_url=None,
        order_type="administrative_order",
    )


def parse_list(body: bytes, page_url: str) -> ListPage:
    text = body.decode("utf-8", "replace")
    page = ListPage()
    for article in _ARTICLE.findall(text):
        try:
            page.orders.append(_row(article, page_url))
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except OrderParseError as err:
            heading = _text(article)[:80]
            page.errors.append((heading or "?", str(err)))
    match = _NEXT.search(text)
    if match:
        page.next_url = absolute(page_url, match.group(1))
    return page


__all__ = ["parse_list", "parse_pdf"]
