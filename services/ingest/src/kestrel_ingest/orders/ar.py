"""Arkansas Governor's executive orders from the newsroom grid (K-568).

The Elementor grid shows ten posts a page. The press headline is the h4 title, the date is in
`div.dce-post-date`, and the number ("EO 26-16") is only in the first line of the post text.
Posts without an EO number, such as proclamations and flag notices, are counted as `no_number`
and not stored (decision 0606). Arkansas prints no status column, so an order starts in effect.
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

_ARTICLE = re.compile(r"<article\b[^>]*executive_orders[^>]*>(.*?)</article>", re.S | re.I)
_TITLE = re.compile(r'<h4 class="dce-post-title">\s*<a\s+href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_DATE = re.compile(r'<div class="dce-post-date">([^<]+)</div>', re.I)
_CONTENT = re.compile(r'<div class="dce-post-content">(.*?)</div>', re.S)
_NUMBER = re.compile(r"\bEO\s+(\d{1,2})-(\d{1,2})\b")
_NEXT = re.compile(r'<a\b[^>]*\brel="next"[^>]*\bhref="([^"]+)"', re.I)
_NEXT_BEFORE = re.compile(r'<a\b[^>]*\bhref="([^"]+)"[^>]*\brel="next"', re.I)


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _row(article: str, page_url: str) -> OrderSnap:
    title_match = _TITLE.search(article)
    if title_match is None:
        raise OrderParseError("an article without a title link")
    href, title = title_match.group(1), _text(title_match.group(2))
    content = _CONTENT.search(article)
    number = _NUMBER.search(_text(content.group(1)) if content else "")
    if number is None:
        raise OrderSkipped("no_number")
    stamp = _DATE.search(article)
    if stamp is None:
        raise OrderSkipped("no_date")
    try:
        signed = datetime.strptime(stamp.group(1).strip(), "%b %d, %Y").date()
    except ValueError as err:
        raise OrderSkipped("no_date") from err
    if not title:
        raise OrderParseError("an article without a title")
    detail = absolute(page_url, href)
    return OrderSnap(
        number=f"{int(number.group(1))}-{int(number.group(2))}",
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
            page.errors.append((_text(article)[:80] or "?", str(err)))
    match = _NEXT.search(text) or _NEXT_BEFORE.search(text)
    if match:
        page.next_url = absolute(page_url, match.group(1))
    return page


__all__ = ["parse_list", "parse_pdf"]
