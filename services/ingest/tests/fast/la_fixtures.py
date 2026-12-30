"""The recorded Louisiana fixtures (tests/fixtures/la_legis/README.md), and the cuts the tests
make of them.

The site keeps no history: a bill page shows its history as it stands today. The tests replay
May 2026 by cutting each recorded page to a day, the way the page looked that evening: history
rows dated after the day are taken out, and so are the menu links of floor votes taken after it.
Text versions and authors carry no dates and stay as recorded.
"""

from __future__ import annotations

import gzip
import json
import re
from datetime import date
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.la_legis import endpoints
from kestrel_ingest.adapters.la_legis.parse import parse_vote_pdf

from fast.kit import Recorded

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "la_legis"
CODE = "26RS"
SESSION = "2026"
# The bills the cut bill list names: HB 1 to 5, HCR 1, SB 1 and 2, SR 1.
BILLS = ["HB1", "HB2", "HB3", "HB4", "HB5", "HCR1", "SB1", "SB2", "SR1"]
CUT_TYPES = {"HB": 5, "HCR": 1, "SB": 2, "SR": 1}


def manifest() -> dict[str, Any]:
    files: dict[str, Any] = json.loads((FIXTURES / "manifest.json").read_text())["files"]
    return files


def body(name: str) -> bytes:
    data = (FIXTURES / name).read_bytes()
    return gzip.decompress(data) if name.endswith(".gz") else data


def page(bill: str) -> bytes:
    return body(f"page-{CODE}-{bill}.html.gz")


def votes() -> dict[str, bytes]:
    """Every recorded floor vote PDF, by URL."""
    return {f["url"]: body(n) for n, f in manifest().items() if n.startswith("vote-")}


def vote_dates() -> dict[str, date]:
    return {doc: parse_vote_pdf(pdf).voted_at.date() for doc, pdf in _vote_docs().items()}


def _vote_docs() -> dict[str, bytes]:
    return {url.rsplit("d=", 1)[1]: pdf for url, pdf in votes().items()}


def search_cut() -> bytes:
    """The bill search form with each type's highest number cut to the fixture bills, and the
    types with no fixture bill left out."""
    text = body(f"search-{CODE}.html.gz").decode()
    found = re.findall(r'<option[^>]*value="([HS][A-Z]*)-(\d+)"[^>]*>[^<]*</option>', text)
    assert len(found) >= 7, "the recorded form lists every bill type"

    def cut(m: re.Match[str]) -> str:
        kind = m[1]
        return (
            m[0].replace(f"{kind}-{m[2]}", f"{kind}-{CUT_TYPES[kind]}") if kind in CUT_TYPES else ""
        )

    return re.sub(r'<option[^>]*value="([HS][A-Z]*)-(\d+)"[^>]*>[^<]*</option>', cut, text).encode()


def page_as_of(bill: str, day: date) -> bytes:
    """The bill page as it stood on the evening of `day`."""
    text = page(bill).decode()
    dates = vote_dates()

    def row(m: re.Match[str]) -> str:
        month, dd = (int(x) for x in m[1].split("/"))
        return "" if date(day.year, month, dd) > day else m[0]

    text = re.sub(r'<tr valign="top"[^>]*>\s*<td>(\d\d/\d\d)</td>.*?</tr>', row, text, flags=re.S)

    def link(m: re.Match[str]) -> str:
        voted = dates.get(m[1])
        return "" if voted is not None and voted > day else m[0]

    text = re.sub(r'<a [^>]*href="ViewDocument\.aspx\?d=(\d+)"[^>]*>[^<]*</a>', link, text)
    return text.encode()


def daily(chamber: str, day: date) -> Recorded:
    name = f"daily-{CODE}-{chamber}{day:%m%d}.pdf"
    f = manifest()[name]
    return Recorded(body(name), "application/pdf", f["etag"], f["last_modified"])


def routes(day: date, *, posted: tuple[str, ...] = ()) -> dict[str, Recorded]:
    """What the site served on the evening of `day`: the cut bill list, every fixture page as
    of that day, every vote PDF, and the daily PDFs in `posted` ('h0512') of the day before, the
    day and the day after. A daily PDF not posted yet answers 404, as the site does."""
    out = {endpoints.bill_search(CODE): Recorded(search_cut(), "text/html")}
    for bill in BILLS:
        out[endpoints.bill_info(CODE, bill)] = Recorded(page_as_of(bill, day), "text/html")
    for url, pdf in votes().items():
        out[url] = Recorded(pdf, "application/pdf")
    # A run on the next day asks for that day's PDFs too.
    for d in (date.fromordinal(day.toordinal() + n) for n in (-1, 0, 1)):
        for chamber in ("h", "s"):
            url = endpoints.daily_actions(CODE, chamber, d)
            key = f"{chamber}{d:%m%d}"
            out[url] = (
                daily(chamber, d) if key in posted else Recorded(b"", "text/html", status=404)
            )
    return out
