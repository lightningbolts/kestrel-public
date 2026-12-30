"""The recorded South Carolina payloads (tests/fixtures/sc_statehouse), and the earlier states the
tests need, made from them.

The site keeps no history of a report or a bill page, so the site "as of" a day is made from the
recorded files: a report keeps only the chosen bills, each with its action rows after the day
taken out, and lists a bill only when one of its remaining actions falls in the report's date
range; a bill page loses the versions printed after the day. Every bill in the recorded reports
carries its whole history, so a report for any range (a backfill month) can be made this way for
the chosen bills. A URL the site would not answer from these files fails the test (rule 14).
"""

from __future__ import annotations

import gzip
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from kestrel_ingest.adapters.sc_statehouse import parse
from kestrel_ingest.http import Response

from fast.kit import Unrecorded

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "sc_statehouse"
YEAR = 2025
RECORDED = "05-05-2026-05-07-2026"
# H 5641 (passed the House on May 7, 2026, and reached the Senate), S 26 (recommitted on May 7),
# H 4813 (the House concurred on May 7), H 5668 (a House resolution introduced and adopted on
# May 7), H 4086 (a concurrent resolution the Senate adopted on May 7), and S 1043 (reported on
# May 6, read a second time on May 7).
BILLS = ("H5641", "S26", "H4813", "H5668", "H4086", "S1043")


def raw(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


_ITEM = re.compile(r'<div class="bill-list-item"[^>]*data-bhmastkey="\d{3}(\d{4})"[^>]*>')
_ROW = re.compile(r'<tr class="actionrow.*?</tr>', re.S)
_DATE = re.compile(r'class="actiondate col0"[^>]*>(?:<span[^>]*>)?(\d\d/\d\d/\d\d)')
_VERSION = re.compile(r'<a href="[^"]*/prever/\d+_(\d{8})\.htm">[^<]*</a><br>')


def _split(page: str) -> tuple[str, list[str], str]:
    """The page before the first bill, each bill's html, and the page after the last."""
    starts = list(_ITEM.finditer(page))
    assert starts, "a recorded report with no bills"
    head = page[: starts[0].start()]
    items: list[str] = []
    for i, m in enumerate(starts):
        stop = starts[i + 1].start() if i + 1 < len(starts) else None
        chunk = page[m.start() : stop]
        if stop is None:
            end = chunk.index("</table></div>") + len("</table></div>")
            tail, chunk = chunk[end:], chunk[:end]
        items.append(chunk)
    return head, items, tail


def _letter_of(chunk: str) -> str:
    m = re.search(r'<span style="font-weight:bold;">([HS])[ *]', chunk)
    assert m is not None
    return m[1]


def _row_day(row: str) -> date:
    found = _DATE.search(row)
    assert found is not None
    return datetime.strptime(found[1], "%m/%d/%y").date()


def report(letter: str, begin: date, end: date, day: date, bills: tuple[str, ...]) -> bytes:
    page = parse.decode(raw(f"report-{letter}-{RECORDED}.html"))
    head, items, tail = _split(page)
    kept = []
    for chunk in items:
        item = _ITEM.match(chunk)
        assert item is not None
        code = f"{_letter_of(chunk)}{int(item[1])}"
        if code not in bills:
            continue
        dates = [_row_day(m[0]) for m in _ROW.finditer(chunk)]
        chunk = _ROW.sub(lambda m: m[0] if _row_day(m[0]) <= day else "", chunk)
        dates = [d for d in dates if d <= day]
        if any(begin <= d <= end for d in dates):
            kept.append(chunk)
    head = re.sub(r">\d+ bills found\.", f">{len(kept)} bills found.", head)
    return (head + "".join(kept) + tail).encode("cp1252")


def empty_report(letter: str) -> bytes:
    return raw(f"report-{letter}-11-25-2026-11-26-2026.html")


def page(code: str, day: date) -> bytes:
    body = raw(f"page-{code}.html").decode("cp1252")

    def cut(m: re.Match[str]) -> str:
        return m[0] if datetime.strptime(m[1], "%Y%m%d").date() <= day else ""

    return _VERSION.sub(cut, body).encode("cp1252")


@dataclass
class Site:
    """The site as it stood on `day`, for the chosen bills. `page_day`, when set, plays the bill
    pages as of another day (a version not yet listed). `fail` maps a URL to a status the site
    answers with instead (a 503)."""

    day: date
    bills: tuple[str, ...] = BILLS
    page_day: date | None = None
    fail: dict[str, int] = field(default_factory=dict)
    urls: list[str] = field(default_factory=list)

    def get(self, url: str, **_: object) -> Response:
        self.urls.append(url)
        if url in self.fail:
            return Response(url, self.fail[url], "text/html", b"Service Unavailable")
        parts = urlsplit(url)
        if parts.path == "/statusact.php":
            q = {k: v[0] for k, v in parse_qs(parts.query).items()}
            begin = datetime.strptime(q["begindate"], "%m/%d/%Y").date()
            end = datetime.strptime(q["end_date"], "%m/%d/%Y").date()
            letter = q["statustype"]
            if url != parse.report_url(YEAR, letter, begin, end):
                raise Unrecorded(url)
            body = report(letter, begin, end, self.day, self.bills)
            return Response(url, 200, "text/html", body)
        for code in self.bills:
            if url == parse.page_url(YEAR, parse.bill_ref(code)):
                return Response(url, 200, "text/html", page(code, self.page_day or self.day))
        raise Unrecorded(f"no recorded response for {url} (rule 14: never the live source)")
