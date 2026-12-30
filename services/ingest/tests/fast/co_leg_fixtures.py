"""The recorded leg.colorado.gov pages (fixtures/co_leg/README.md), by URL."""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime
from functools import cache
from pathlib import Path

from kestrel_ingest.adapters.co_leg.parse import bill_links, parse_bill_id
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "co_leg"
MEMORIAL = (("measures[]", "Memorial"),)  # the recorded search: the 2026 memorials


@cache
def manifest() -> dict[str, str]:
    return dict(json.loads((FIXTURES / "manifest.json").read_text()))


def body(url: str) -> bytes:
    return gzip.decompress((FIXTURES / manifest()[url]).read_bytes())


def bill_url(bill_id: str) -> str:
    return parse_bill_id(bill_id).url


def raw_bill(bill_id: str, page: bytes | None = None) -> RawObject:
    """A bill's raw object as the adapter fetches it, from the recorded pages."""
    url = bill_url(bill_id)
    page = body(url) if page is None else page
    links = bill_links(page)
    at = datetime(2026, 11, 26, tzinfo=UTC)
    parts = [RawPart("bill", url, at, 200, "text/html", page)]
    for prefix, urls in (("floor", links.floor_votes), ("committee", links.committee_votes)):
        for u in urls:
            parts.append(
                RawPart(f"{prefix}:{u.rsplit('/', 1)[1]}", u, at, 200, "text/html", body(u))
            )
    return RawObject(RawRef("co-leg", parse_bill_id(bill_id).raw), tuple(parts))


def recorded_bills() -> list[str]:
    return sorted(
        u.rsplit("/", 1)[1] for u in manifest() if "/bills/" in u and "bill-search" not in u
    )
