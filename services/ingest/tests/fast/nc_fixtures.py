"""The recorded North Carolina payloads (tests/fixtures/nc_ncleg), and the earlier states the
tests need, made from them.

The site keeps no history of a bill page or a feed, so a bill "as of" a day is the recorded file
with later items taken out: history feed items dated after the day, and roll call rows on the
bill page dated after it. The editions and sponsors stay as recorded. A feed is cut to the bills
a test reads, so the replay never needs a bill that was not recorded.
"""

from __future__ import annotations

import gzip
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

from kestrel_ingest.adapters.nc_ncleg import parse

from fast.kit import Recorded, ReplayHttp

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "nc_ncleg"
YEAR = 2025
BILLS = ("H34", "H83", "S876")


def raw(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def ref(code: str) -> parse.BillRef:
    found = parse.bill_ref(f"/BillLookUp/{YEAR}/{code}")
    assert found is not None
    return found


def _day_of(pub: str) -> date:
    return parsedate_to_datetime(pub).date()


def _cut_rss(body: bytes, keep: object) -> bytes:
    root = ET.fromstring(body)
    channel = root.find("channel")
    assert channel is not None
    for item in list(channel.findall("item")):
        if not keep(item):  # type: ignore[operator]
            channel.remove(item)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def history_until(code: str, day: date) -> bytes:
    return _cut_rss(
        raw(f"history-{code}.xml"),
        lambda item: _day_of(item.findtext("pubDate") or "") <= day,
    )


_VOTE_ROW = re.compile(
    r'<div class="row(?: [^"]*)?">\s*<div class="col-5[^"]*fw-bold[^"]*">Date:</div>\s*'
    r'<div class="[^"]*">(?P<when>[^<]*)</div>(?:(?!<div class="row).)*?'
    r"RollCallVoteTranscript/\d{4}/[HS]/\d+\">[^<]*</a></div>\s*</div>",
    re.S,
)


def page_until(code: str, day: date) -> bytes:
    """The bill page with its roll call rows after `day` taken out, and the history table's
    links to those roll calls with them."""
    page = raw(f"page-{code}.html").decode()
    dropped: list[str] = []

    def drop(m: re.Match[str]) -> str:
        when = " ".join(m["when"].split())
        on = datetime.strptime(when.split(" ")[0], "%m/%d/%Y").date()
        if on <= day:
            return m[0]
        link = re.search(r"RollCallVoteTranscript/\d{4}/[HS]/\d+", m[0])
        assert link is not None
        dropped.append(link[0])
        return ""

    page = _VOTE_ROW.sub(drop, page)
    for link in dropped:
        page = re.sub(rf'<a href="/Legislation/Votes/{link}">[^<]*</a>', "None", page)
    return page.encode()


def feed(letter: str, begin: date, end: date, bills: tuple[str, ...] = BILLS) -> bytes:
    name = f"actions-{letter}-{begin:%m-%d-%Y}-{end:%m-%d-%Y}.xml"
    wanted = {f"/{YEAR}/{b}" for b in bills}
    return _cut_rss(
        raw(name),
        lambda item: any((item.findtext("link") or "").endswith(w) for w in wanted),
    )


def listing(bills: tuple[str, ...] = BILLS) -> bytes:
    wanted = {f"/{YEAR}/{b}" for b in bills}
    return _cut_rss(
        raw(f"listing-{YEAR}.xml"),
        lambda item: any((item.findtext("link") or "").endswith(w) for w in wanted),
    )


def site(
    day: date,
    feeds: tuple[tuple[date, date], ...],
    bills: tuple[str, ...] = BILLS,
) -> dict[str, Recorded]:
    """Every URL a run on `day` may read, as the site stood that day."""
    routes = {parse.listing_url(YEAR): Recorded(listing(bills), "application/rss+xml")}
    for begin, end in feeds:
        for letter in ("H", "S"):
            routes[parse.chamber_actions_url(YEAR, letter, begin, end)] = Recorded(
                feed(letter, begin, end, bills), "application/rss+xml"
            )
    for code in bills:
        bill = ref(code)
        routes[parse.history_url(YEAR, bill)] = Recorded(
            history_until(code, day), "application/rss+xml"
        )
        page = page_until(code, day)
        routes[parse.page_url(YEAR, bill)] = Recorded(page, "text/html")
        for row in parse.bill_page(page).votes:
            routes[parse.roll_call_url(YEAR, row.letter, row.number)] = Recorded(
                raw(f"roll-{row.letter}-{row.number}.html"), "text/html"
            )
    return routes


def replay(*args: object, **kw: object) -> ReplayHttp:
    return ReplayHttp(site(*args, **kw))  # type: ignore[arg-type]
