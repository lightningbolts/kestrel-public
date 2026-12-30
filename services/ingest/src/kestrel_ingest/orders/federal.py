"""Federal Register executive orders: the list JSON and each order's plain-text file.

Status comes from the order's own disposition notes, which the Federal Register keeps up to date
on the older order: a line "Revoked by: EO 14437, October 19, 2026" makes it rescinded, and
"Superseded by:" superseded. "Revoked in part by" and "Amended by" leave it in effect
(decision 0071). The API does not say when an order expires, so no federal order is 'expired'.
"""

from __future__ import annotations

import html
import json
import re
from collections import Counter
from datetime import date
from typing import Any

from kestrel_ingest.orders.snapshot import (
    ListPage,
    OrderParseError,
    OrderSkipped,
    OrderSnap,
    Status,
)


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text or None


def notes_status(notes: str | None) -> Status:
    for line in (notes or "").splitlines():
        head = line.strip().lower()
        if head.startswith("revoked by:"):
            return "rescinded"
        if head.startswith("superseded by:"):
            return "superseded"
    return "in_effect"


def _notes(value: Any) -> str | None:
    """The notes with one entry per line and the source's trailing spaces removed."""
    if not value:
        return None
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in str(value).splitlines()]
    return "\n".join(ln for ln in lines if ln) or None


# A correction ('C1-2016-26070') or other republished document: it fixes an order, it is not one.
_CORRECTION = re.compile(r"^[A-Z]\d+-")


def parse_order(doc: dict[str, Any]) -> OrderSnap:
    number = _clean(doc.get("executive_order_number"))
    if not number:
        # The list also returns corrections and a few presidential orders the Federal Register
        # never numbered, such as the acquisition orders ("Regarding the Acquisition of ...").
        # Kestrel tracks numbered orders only (decision 0268).
        if _CORRECTION.match(str(doc.get("document_number") or "")):
            raise OrderSkipped("correction")
        raise OrderSkipped("unnumbered")
    title = _clean(doc.get("title"))
    if not title:
        raise OrderParseError("no title")
    published = doc.get("publication_date")
    signed = doc.get("signing_date") or published
    if not signed:
        raise OrderParseError("no signing or publication date")
    notes = _notes(doc.get("executive_order_notes"))
    president = doc.get("president") or {}
    url = _clean(doc.get("html_url"))
    if not url:
        raise OrderParseError("no Federal Register page")
    return OrderSnap(
        number=number,
        title=title,
        signed_on=date.fromisoformat(str(signed)),
        issued_by=_clean(president.get("name")) if isinstance(president, dict) else None,
        status=notes_status(notes),
        source_status=None,
        notes=notes,
        published_on=date.fromisoformat(str(published)) if published else None,
        citation=_clean(doc.get("citation")),
        source_url=url,
        text_url=_clean(doc.get("raw_text_url")),
    )


def parse_list(body: bytes) -> ListPage:
    data = json.loads(body)
    page = ListPage(next_url=data.get("next_page_url") or None)
    for doc in data.get("results") or []:
        where = str(doc.get("document_number") or doc.get("executive_order_number") or "?")
        try:
            page.orders.append(parse_order(doc))
        except OrderSkipped as skip:
            page.skipped[skip.reason] = page.skipped.get(skip.reason, 0) + 1
        except (OrderParseError, ValueError) as err:
            page.errors.append((where, f"{type(err).__name__}: {err}"))
    return page


_START = re.compile(r"^\s*Executive Order \d+ of ", re.M)
_END = re.compile(r"^\s*\[FR Doc\.", re.M)
_DROP = re.compile(r"^\s*(\[\[Page \d+\]\]|<GRAPHIC.*>|\(Presidential Sig\.\))\s*$")


def parse_text(body: bytes) -> str | None:
    """The order's text from its Federal Register text file: from "Executive Order N of" to the
    filing line, page markers and image notes removed, wrapped lines joined into paragraphs.
    A wrapped line keeps the body's indent (the most common one); a deeper indent or a blank line
    starts a new paragraph."""
    raw = html.unescape(re.sub(r"<[^>]+>", "", body.decode("utf-8", "replace")))
    start = _START.search(raw)
    if not start:
        return None
    end = _END.search(raw, start.start())
    lines = raw[start.start() : end.start() if end else len(raw)].splitlines()
    lines = [ln.rstrip() for ln in lines if not _DROP.match(ln)]
    indents = [len(ln) - len(ln.lstrip()) for ln in lines if ln.strip()]
    if not indents:
        return None
    base = Counter(indents).most_common(1)[0][0]  # the body's indent
    paragraphs: list[str] = []
    current: list[str] = []
    for ln in lines:
        text = ln.strip()
        if not text:
            if current:
                paragraphs.append(" ".join(current))
                current = []
            continue
        if current and len(ln) - len(ln.lstrip()) > base:
            paragraphs.append(" ".join(current))
            current = []
        current.append(text)
    if current:
        paragraphs.append(" ".join(current))
    out = "\n\n".join(re.sub(r" {2,}", " ", p) for p in paragraphs).strip()
    return out or None
