"""Iowa Governor's executive orders from the Governor's one-page list (K-570).

The list is a single ``ul`` of prose entries. Each entry's link says "Executive Order No. N"
and points at the order's PDF (or, for one order, the press release that links the PDF), then a
dash, a short summary, and the date signed in the prose ("... on Jan. 29, 2018."). Iowa prints no
status column, so an order starts in effect. A few recent entries give no date at all; they are
skipped as `no_date` (decision 0608).
"""

from __future__ import annotations

import html
import re
from datetime import date, datetime
from html.parser import HTMLParser

from kestrel_ingest.orders.links import absolute
from kestrel_ingest.orders.pdf import parse_pdf
from kestrel_ingest.orders.snapshot import ListPage, OrderSnap

_MONTHS = (
    "January|February|March|April|May|June|July|August|September|October|November|December|"
    "Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec"
)
_DATE = re.compile(rf"\b({_MONTHS})\.?\s+(\d{{1,2}}),\s+(\d{{4}})")
_NUMBER = re.compile(r"Executive Order No\.\s*(\d+)")
_SEPARATOR = re.compile(r"[–—]|(?<=\s)-(?=\s)")
_TAG = re.compile(r"<[^>]+>")


def _clean(value: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", value)).split())


def _date(text: str) -> date | None:
    found = list(_DATE.finditer(text))
    if not found:
        return None
    month, day, year = found[-1].groups()
    month = month.rstrip(".")
    for fmt in ("%B %d %Y", "%b %d %Y"):
        try:
            return datetime.strptime(f"{month} {day} {year}", fmt).date()
        except ValueError:
            continue
    return None


class _Html(HTMLParser):
    """The page's anchors, so a text URL can be read from an HTML page as well as a PDF."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr"):
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag in ("p", "div", "li", "h1", "h2", "h3", "h4", "tr"):
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self._parts.append(data)


def parse_text(body: bytes) -> str | None:
    """An order's text: the PDF when the link is a PDF, else the page's readable words."""
    if body[:4] == b"%PDF":
        try:
            return parse_pdf(body)
        except Exception:  # noqa: BLE001 - a broken or encrypted PDF is no text, not a failed run
            return None
    page = _Html()
    page.feed(body.decode("utf-8", "replace"))
    page.close()
    lines = [" ".join(line.split()) for line in "".join(page._parts).splitlines()]
    text = "\n\n".join(line for line in lines if line).strip()
    return text if len(text) >= 200 else None


def _row(item: str, page_url: str) -> OrderSnap:
    text = _clean(item)
    match = _NUMBER.search(text)
    if not match:
        raise ValueError("an entry without an order number")
    signed = _date(text)
    if signed is None:
        raise LookupError("no_date")
    rest = text[match.end() :]
    sep = _SEPARATOR.search(rest)
    if sep:
        rest = rest[sep.end() :]
    dates = list(_DATE.finditer(rest))
    if dates:
        rest = rest[: dates[-1].start()]
    title = re.sub(r"\s+on\s*$", "", rest).strip(" -–—")
    if not title:
        raise ValueError("an entry without a title")

    anchors = re.findall(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', item, re.S)
    chosen = ""
    for href, _label in anchors:
        if "/download" in href or href.lower().endswith(".pdf"):
            chosen = href
            break
    if not chosen:
        for href, label in anchors:
            if "Executive Order No." in _clean(label):
                chosen = href
                break
    if not chosen and anchors:
        chosen = anchors[0][0]
    if not chosen:
        raise ValueError("an entry without a link")
    link = absolute(page_url, chosen)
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
        source_url=link,
        text_url=link,
    )


def parse_list(body: bytes, page_url: str) -> ListPage:
    text = body.decode("utf-8", "replace")
    page = ListPage()
    for item in re.findall(r"<li[^>]*>(.*?)</li>", text, re.S):
        if "Executive Order No." not in _clean(item):
            continue
        try:
            page.orders.append(_row(item, page_url))
        except LookupError:
            page.skipped["no_date"] = page.skipped.get("no_date", 0) + 1
        except ValueError as err:
            page.errors.append((_clean(item)[:40] or "?", str(err)))
    return page


__all__ = ["parse_list", "parse_text"]
