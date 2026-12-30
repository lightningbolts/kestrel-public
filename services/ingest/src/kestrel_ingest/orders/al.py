"""Alabama Governor's executive orders from the newsroom category (K-568).

The WordPress list shows ten articles a page. The h2 is "Executive Order 746", the first excerpt
paragraph is the order's short title, the `time` holds the date, and both link to the article
that carries the order. Alabama prints no status column, so an order starts in effect. A row
such as "Amendment No. 1 to Executive Order 709" is not a new order: it is counted as
`no_number` rather than stored under 709 (decision 0606).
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

_ARTICLE = re.compile(r"<article\b[^>]*category-executive-orders[^>]*>(.*?)</article>", re.S | re.I)
_NUMBER = re.compile(r"Executive Order\s+(?:No\.?\s*)?(\d{1,4})\s*", re.I)
_H2 = re.compile(r'<h2 class="story-title">\s*<a\s+href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_EXCERPT = re.compile(r'<p class="excerpt">(.*?)</p>', re.S)
_DATE = re.compile(r'<time\b[^>]*datetime="([^"]+)"', re.I)
_NEXT = re.compile(r'<a\b[^>]*\brel="next"[^>]*\bhref="([^"]+)"', re.I)
_NEXT_BEFORE = re.compile(r'<a\b[^>]*\bhref="([^"]+)"[^>]*\brel="next"', re.I)


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _row(article: str, page_url: str) -> OrderSnap:
    h2 = _H2.search(article)
    if h2 is None:
        raise OrderParseError("an article without a title link")
    href, heading = h2.group(1), _text(h2.group(2))
    number = _NUMBER.fullmatch(heading)
    if number is None:
        raise OrderSkipped("no_number")
    excerpt = _EXCERPT.search(article)
    title = _text(excerpt.group(1)) if excerpt else ""
    stamp = _DATE.search(article)
    if stamp is None:
        raise OrderSkipped("no_date")
    try:
        signed = datetime.strptime(stamp.group(1)[:10], "%Y-%m-%d").date()
    except ValueError as err:
        raise OrderSkipped("no_date") from err
    detail = absolute(page_url, href)
    return OrderSnap(
        number=number.group(1),
        title=title or heading,
        signed_on=signed,
        issued_by=None,
        status="in_effect",
        source_status=None,
        notes=None,
        published_on=None,
        citation=None,
        source_url=detail,
        # The order lives on the article page, not in a file the text reader can parse.
        text_url=None,
    )


def parse_list(body: bytes, page_url: str) -> ListPage:
    text = body.decode("utf-8", "replace")
    page = ListPage()
    for article in _ARTICLE.findall(text):
        heading = _text(article)
        try:
            page.orders.append(_row(article, page_url))
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except OrderParseError as err:
            page.errors.append((heading[:80] or "?", str(err)))
    match = _NEXT.search(text) or _NEXT_BEFORE.search(text)
    if match:
        page.next_url = absolute(page_url, match.group(1))
    return page


__all__ = ["parse_list", "parse_pdf"]
