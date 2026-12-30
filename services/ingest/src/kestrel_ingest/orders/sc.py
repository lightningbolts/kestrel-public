"""South Carolina Governor's executive orders from the Governor's Office list (K-571).

The one page lists every order as "2026-30 Official (PDF) | Text Alternative (PDF) - title".
Some rows sit inside one paragraph and are separated by `<br>`, so the parser walks the order
anchors rather than paragraphs. The number is the link text, the signed date is the YYYY-MM-DD
prefix in the official PDF's path, and the title is the note after the two links. Older rows
(2017-2021) print no date in the path; batch 1's rule counts them as `no_date` instead of
guessing (decision 0609). South Carolina prints no status column, so an order starts in effect.
The official PDFs are scans, so the text reader stores no text and the page links the official
copy.
"""

from __future__ import annotations

import html
import re
from datetime import date
from urllib.parse import unquote, urlsplit

from kestrel_ingest.orders.links import absolute, next_page
from kestrel_ingest.orders.pdf import parse_pdf
from kestrel_ingest.orders.snapshot import (
    ListPage,
    OrderParseError,
    OrderSkipped,
    OrderSnap,
)

_ANCHOR = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.S | re.I)
_HREF = re.compile(r'\bhref="([^"]*)"', re.I)
_NUMBER = re.compile(r"(\d{4}-\d{1,3})")
_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_END = re.compile(r"<br|</p>|</div>", re.I)
_STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}[\s_-]+")
_PREFIX = re.compile(
    r"^(?:FILED|FINAL)[\s_-]+|^Executive[\s_-]+Order[\s_-]+(?:No\.?[\s_-]*)?\d{4}-\d{1,3}[\s_-]+",
    re.I,
)


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _title_from_link(href: str, number: str) -> str:
    """The title a PDF's file name carries, for a row whose note is empty."""
    name = unquote(urlsplit(html.unescape(href)).path.rsplit("/", 1)[-1])
    name = re.sub(r"\.pdf$", "", name, flags=re.I)
    name = _STAMP.sub("", name)
    name = _PREFIX.sub("", name)
    name = re.sub(r"[-_]+", " ", name).strip()
    if name.lower() in ("", "scanned from a xerox multifunction printer"):
        return f"Executive Order {number}"
    return name


def _row(link: str, href: str, title: str, page_url: str) -> OrderSnap:
    number_match = _NUMBER.search(link)
    if number_match is None:
        raise OrderSkipped("no_number")
    number = number_match.group(1)
    date_match = _DATE.search(href)
    if date_match is None:
        raise OrderSkipped("no_date")
    year, month, day = (int(part) for part in date_match.groups())
    signed = date(year, month, day)
    if not href:
        raise OrderParseError("an order without a link")
    title = title or _title_from_link(href, number)
    pdf = absolute(page_url, href)
    return OrderSnap(
        number=number,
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
    anchors = list(_ANCHOR.finditer(text))
    page = ListPage()
    for i, anchor in enumerate(anchors):
        link = _text(anchor.group(2))
        if "official (pdf)" not in link.lower():
            continue
        href_match = _HREF.search(anchor.group(1))
        href = html.unescape(href_match.group(1)) if href_match else ""
        # The title is the text after the Text Alternative link, up to this row's end.
        end = len(text)
        for later in anchors[i + 1 :]:
            if "official (pdf)" in _text(later.group(2)).lower():
                end = later.start()
                break
        rest = text[anchor.end() : end]
        alt = re.search(r"</a>", rest, re.I)
        if alt:
            rest = rest[alt.end() :]
        rest = _END.split(rest, maxsplit=1)[0]
        title = _text(rest).strip(" \u00a0-:|")
        try:
            page.orders.append(_row(link, href, title, page_url))
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except OrderParseError as err:
            page.errors.append((link or "?", str(err)))
    page.next_url = next_page(page_url, text)
    return page


__all__ = ["parse_list", "parse_pdf"]
