"""Vermont Governor's executive orders from the Governor's Office list (K-571).

The list is a Drupal view, ten documents a page. Each card holds the number in its heading
("EXECUTIVE ORDER NO. 06-26"), the signed date in `div.field--name-field-date`, and a link to
the document's page. Some cards print a title between the date and the "Read more" link; on the
others the title lives only in the page's slug ("eo-06-26-local-media-considerations-..."), so
the parser reads the slug and, when the slug has no words beyond the number, keeps the heading.
The document's page is the official link; it is HTML, so `text_url` stays empty and the page
links the official copy (decision 0609). Vermont prints no status column, so an order starts in
effect.
"""

from __future__ import annotations

import html
import re
from datetime import datetime

from kestrel_ingest.orders.links import absolute, next_page
from kestrel_ingest.orders.pdf import parse_pdf
from kestrel_ingest.orders.snapshot import (
    ListPage,
    OrderParseError,
    OrderSkipped,
    OrderSnap,
)

_ARTICLE = re.compile(r'<article\b[^>]*about="([^"]+)"[^>]*>(.*?)</article>', re.S | re.I)
_HEADING = re.compile(r"<h2[^>]*>.*?<span>(.*?)</span>", re.S | re.I)
_DATE = re.compile(r"field--name-field-date[^>]*>([^<]+)<", re.I)
_NUMBER = re.compile(r"NO\.?\s*(\d{1,2}-\d{2})", re.I)
_SLUG_PREFIX = re.compile(r"^(?:eo|executive-order-no)[-_]\d{1,2}-\d{2}[-_]?", re.I)


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _title(about: str, body: str, heading: str, date_text: str) -> str:
    text = _text(body)
    if heading:
        text = text.replace(heading, " ", 1)
    text = re.sub(r"Executive Orders", " ", text, count=1, flags=re.I)
    if date_text:
        text = text.replace(date_text, " ", 1)
    text = re.split(r"Read more about", text, flags=re.I)[0]
    text = " ".join(text.split()).strip(" \u00a0-:|")
    if text:
        return text
    slug = about.rsplit("/", 1)[-1]
    slug = _SLUG_PREFIX.sub("", slug).replace("-", " ").replace("_", " ").strip()
    if slug:
        return slug[:1].upper() + slug[1:]
    return heading or about


def _row(about: str, body: str, page_url: str) -> OrderSnap:
    heading_match = _HEADING.search(body)
    heading = _text(heading_match.group(1)) if heading_match else ""
    number = _NUMBER.search(heading)
    if number is None:
        raise OrderSkipped("no_number")
    date_match = _DATE.search(body)
    if date_match is None:
        raise OrderSkipped("no_date")
    date_text = _text(date_match.group(1))
    try:
        signed = datetime.strptime(date_text, "%B %d, %Y").date()
    except ValueError as err:
        raise OrderSkipped("no_date") from err
    title = _title(about, body, heading, date_text)
    if not title:
        raise OrderParseError("a card without a title")
    page = absolute(page_url, about)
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
        source_url=page,
        text_url=None,
    )


def parse_list(body: bytes, page_url: str) -> ListPage:
    text = body.decode("utf-8", "replace")
    page = ListPage()
    seen: set[str] = set()
    for about, article in _ARTICLE.findall(text):
        try:
            snap = _row(html.unescape(about), article, page_url)
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except OrderParseError as err:
            page.errors.append((_text(article)[:80] or "?", str(err)))
        else:
            if snap.number in seen:
                # The list carries several documents under one order number (the 2023 addenda
                # are all "03-23"); the first is the order and the rest count as repeats.
                page.skipped["duplicate_number"] = page.skipped.get("duplicate_number", 0) + 1
                continue
            seen.add(snap.number)
            page.orders.append(snap)
    page.next_url = next_page(page_url, text)
    return page


__all__ = ["parse_list", "parse_pdf"]
