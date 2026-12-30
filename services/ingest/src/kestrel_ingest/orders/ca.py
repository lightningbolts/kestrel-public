"""California Governor's executive orders from the site's WordPress JSON (K-568).

Decision 0071 proposed the category's RSS feed, but neither the feed nor the archive list prints
the order number: it is in the post body (N-9-26), and the linked PDF's name often carries it
too. The adapter therefore reads the same site's WP REST list for category 27, 100 posts a
request (decision 0606). A post in the Proclamations category is a `proclamation`; the rest are
`executive_order`. Posts with no number in the body are counted as `no_number`, so press
releases and emergency proclamations without an order number are not stored as orders.

The first PDF a post links becomes `text_url`, so the shared text reader can store the signed
order's text. California prints no status column, so an order starts in effect.
"""

from __future__ import annotations

import html
import json
import re
from datetime import datetime
from urllib.parse import parse_qsl, urlsplit

from kestrel_ingest.orders.pdf import parse_pdf
from kestrel_ingest.orders.snapshot import (
    ListPage,
    OrderParseError,
    OrderSkipped,
    OrderSnap,
    OrderType,
)
from kestrel_ingest.orders.sources import ca_list_url

_NUMBER = re.compile(r"\bN-\d{1,3}-\d{2}\b")
_PDF = re.compile(r'https?://[^"\'<>\s]+\.pdf', re.I)
# The Proclamations category in the same WordPress site.
_PROCLAMATIONS = 47


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _row(item: dict[str, object], page_url: str) -> OrderSnap:
    date_text = str(item.get("date") or "")
    try:
        signed = datetime.strptime(date_text[:10], "%Y-%m-%d").date()
    except ValueError as err:
        raise OrderSkipped("no_date") from err
    content = item.get("content")
    body = content.get("rendered", "") if isinstance(content, dict) else ""
    body = str(body)
    number = _NUMBER.search(body)
    if number is None:
        raise OrderSkipped("no_number")
    title = item.get("title")
    headline = _text(title.get("rendered", "") if isinstance(title, dict) else "")
    if not headline:
        raise OrderParseError("a post without a title")
    pdfs = [html.unescape(u) for u in _PDF.findall(body)]
    categories: list[int] = []
    raw_categories = item.get("categories")
    if isinstance(raw_categories, list):
        categories = [c for c in raw_categories if isinstance(c, int)]
    order_type: OrderType = "proclamation" if _PROCLAMATIONS in categories else "executive_order"
    return OrderSnap(
        number=number.group(0),
        title=headline,
        signed_on=signed,
        issued_by=None,
        status="in_effect",
        source_status=None,
        notes=None,
        published_on=None,
        citation=None,
        source_url=str(item.get("link") or page_url),
        text_url=pdfs[0] if pdfs else None,
        order_type=order_type,
    )


def parse_list(body: bytes, page_url: str) -> ListPage:
    try:
        items = json.loads(body)
    except json.JSONDecodeError as err:
        raise OrderParseError(f"not JSON: {err}") from err
    if not isinstance(items, list):
        raise OrderParseError("the list is not a JSON array")
    page = ListPage()
    for item in items:
        if not isinstance(item, dict):
            page.errors.append(("?", "a list item that is not an object"))
            continue
        date_text = str(item.get("date") or "")
        try:
            page.orders.append(_row(item, page_url))
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except OrderParseError as err:
            page.errors.append((date_text[:10] or "?", str(err)))
    query = dict(parse_qsl(urlsplit(page_url).query))
    per_page = int(query.get("per_page", "100"))
    number = int(query.get("page", "1"))
    if len(items) == per_page:
        page.next_url = ca_list_url(number + 1, per_page)
    return page


__all__ = ["parse_list", "parse_pdf"]
