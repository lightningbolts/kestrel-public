"""The recorded Delaware fixtures (fixtures/de_legis/README.md), and the earlier states the tests
need, made from them.

The site keeps no history: a bill's page and its JSON show the bill as it is now. A test that
plays a day in January 2026 therefore cuts each recorded answer back to that day, the way the
K-106 tests cut the House floor file:

* the actions and roll call lists keep the rows of that day and before;
* a bill page loses its link to a substitute introduced later, and the line that says the General
  Assembly has ended;
* the All Legislation page names the 153rd General Assembly, the current one in January 2026;
* the 153rd General Assembly's list holds, on one page, every recorded bill introduced by that
  day (the recorded first page lists only bills from June 2026, which did not exist yet).
"""

from __future__ import annotations

import gzip
import json
import re
from datetime import date
from functools import cache
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.de_legis import parse
from kestrel_ingest.http import Response

from .kit import Recorded, ReplayHttp

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "de_legis"


@cache
def index() -> dict[str, dict[str, Any]]:
    return json.loads((FIXTURES / "index.json").read_text())  # type: ignore[no-any-return]


def body(method: str, url: str) -> bytes:
    return gzip.decompress((FIXTURES / index()[f"{method} {url}"]["file"]).read_bytes())


class ReplaySite(ReplayHttp):
    """ReplayHttp with the site's POST reads: each POST sends the same empty form, so its URL
    alone names the answer."""

    def post(self, url: str, data: bytes, content_type: str) -> Response:
        assert data == parse.KENDO_FORM and content_type == parse.FORM_TYPE
        return self.get(url)


def _introduced(legislation_id: int) -> date | None:
    page = parse.parse_bill_page(legislation_id, body("GET", parse.bill_url(legislation_id)))
    return page.introduced_on


@cache
def _pages() -> list[parse.BillPage]:
    prefix = f"GET {parse.BASE}/BillDetail?LegislationId="
    return [
        parse.parse_bill_page(int(k[len(prefix) :]), body("GET", k.split(" ", 1)[1]))
        for k in index()
        if k.startswith(prefix)
    ]


def _bills_by(day: date) -> list[tuple[parse.BillPage, str]]:
    """Every recorded bill of the 153rd General Assembly (no substitutes, no amendments)
    introduced by `day`, with its code ('SB 27')."""
    out: list[tuple[parse.BillPage, str]] = []
    for page in _pages():
        if page.ga != 153 or page.is_amendment or page.parent_ids:
            continue
        if page.introduced_on is None or page.introduced_on > day:
            continue
        out.append((page, parse._heading_code(page.heading).identifier))
    return sorted(out, key=lambda b: b[0].legislation_id)


def _cut(method: str, url: str, raw: bytes, day: date) -> bytes:
    if url == parse.ALL_PAGE:
        return re.sub(rb'(id="SelectedGeneralAssemblyId"[^>]*value=")154"', rb'\g<1>153"', raw)
    if url == parse.all_legislation_url(153, 1):
        doc = json.loads(raw)
        doc["Data"] = [
            {
                **doc["Data"][0],
                "LegislationId": page.legislation_id,
                "LegislationDisplayCode": code,
                "LegislationNumber": code,
            }
            for page, code in _bills_by(day)
        ]
        doc["Total"] = min(len(doc["Data"]), parse.PAGE_SIZE)  # one page: no page 2 to replay
        return json.dumps(doc).encode()
    if "GetRecentReportsByLegislationId" in url and raw.strip():
        doc = json.loads(raw)
        doc["Data"] = [r for r in doc["Data"] if parse.parse_us_date(r["OccuredAtDateTime"]) <= day]
        doc["Total"] = len(doc["Data"])
        return json.dumps(doc).encode()
    if "GetVotingReportsByLegislationId" in url and raw.strip():
        doc = json.loads(raw)
        doc["Data"] = [
            r
            for r in doc["Data"]
            if parse.ms_time(r["TakenAtDateTime"]).astimezone(parse.ZONE).date() <= day
        ]
        doc["Total"] = len(doc["Data"])
        return json.dumps(doc).encode()
    if url.startswith(f"{parse.BASE}/BillDetail?"):
        out = raw.replace(b"The General Assembly has ended", b"")
        for sid in re.findall(rb'href="/BillDetail/(\d+)"', raw):
            key = f"GET {parse.bill_url(int(sid))}"
            if key in index():
                introduced = _introduced(int(sid))
                if introduced is not None and introduced > day:
                    out = out.replace(b'href="/BillDetail/' + sid + b'"', b'href="#"')
        return out
    return raw


def site(day: date | None = None) -> ReplaySite:
    """Every recorded answer; with `day`, as the site stood at the end of that day."""
    routes: dict[str, Recorded] = {}
    for key, held in index().items():
        method, url = key.split(" ", 1)
        raw = body(method, url)
        if day is not None:
            raw = _cut(method, url, raw, day)
        routes[url] = Recorded(raw, held["media_type"] or "", status=held["status"])
    return ReplaySite(routes)
