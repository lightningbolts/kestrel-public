"""The recorded Wisconsin payloads (tests/fixtures/wi_legis), and the earlier states the tests
need, made from them.

The site keeps no history of a page, so a page "as of" a day is the recorded file with later
items taken out: history rows dated after the day, vote list rows past a roll call number, and
calendars dated after the day. Each list is cut to the bills that were recorded, so the replay
never needs a page that was not recorded. The titles, statuses, text links and sponsors stay as
recorded on 2026-11-26.

The day played is Thursday, February 19, 2026: the Assembly's 9:30 PM special order calendar
(`assembly_calendar_26_02_19_2`: AB 604, AB 670, AB 759, AB 905, AR 15 and SB 439; roll calls
av0285 and av0286), and two of that day's committee meetings (Senate Natural Resources on SB 628
and SB 929, Assembly Agriculture on AB 493). AB 3 and SB 18 had nothing that day and stand for
the rotation.
"""

from __future__ import annotations

import gzip
import re
from datetime import date
from pathlib import Path

from kestrel_ingest.adapters.wi_legis import parse

from fast.kit import Recorded, ReplayHttp

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "wi_legis"
YEAR = 2025
DAY = date(2026, 2, 19)
BEFORE = date(2026, 2, 18)
CALENDAR = "assembly_calendar_26_02_19_2"
MEETINGS = ("Senate - Natural Resources, Veteran and Military Affairs", "Assembly - Agriculture")
BILLS = (
    "ab3",
    "ab493",
    "ab604",
    "ab670",
    "ab759",
    "ab905",
    "ar15",
    "sb18",
    "sb439",
    "sb628",
    "sb929",
)
NEW_ON_DAY = ("ar15",)  # introduced on the day: not listed before it
LAST_VOTE = {"assembly": 286, "senate": 220}  # the vote lists the night of the day
LAST_VOTE_BEFORE = {"assembly": 284, "senate": 220}


def raw(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def ref(code: str) -> parse.BillRef:
    found = parse.bill_ref(code)
    assert found is not None
    return found


def _html(body: str) -> Recorded:
    return Recorded(body.encode(), "text/html")


_HISTORY_ROW = re.compile(
    r'<tr class="historyRow"><td class="date">(\d{1,2}/\d{1,2}/\d{4}).*?</tr>', re.S
)


def page_until(code: str, day: date) -> str:
    def keep(m: re.Match[str]) -> str:
        mo, d, y = (int(x) for x in m[1].split("/"))
        return m[0] if date(y, mo, d) <= day else ""

    return _HISTORY_ROW.sub(keep, raw(f"{code}.html").decode())


_LIST_ROW = re.compile(r'<li class="(?:odd|even)">.*?</li>', re.S)


def votes_until(house: str, last: int) -> str:
    def keep(m: re.Match[str]) -> str:
        n = re.search(r"/related/votes/\w+/[as]v(\d+)\"", m[0])
        return m[0] if n is not None and int(n[1]) <= last else ""

    return _LIST_ROW.sub(keep, raw(f"votes-{house}.html").decode())


def listing_of(house: str, kind: str, codes: tuple[str, ...]) -> str:
    def keep(m: re.Match[str]) -> str:
        n = re.search(r'/proposals/reg/\w+/\w+/([a-z]+\d+)"', m[0])
        return m[0] if n is not None and n[1] in codes else ""

    return _LIST_ROW.sub(keep, raw(f"list-{house}-{kind}.html").decode())


_CAL_ROW = re.compile(r"<li><p>\s*<span class=\"hasPdfLink\".*?</p></li>", re.S)


def calendars_until(house: str, day: date, today: tuple[str, ...]) -> str:
    """Calendars dated before `day`, and on `day` only those named in `today`."""

    def keep(m: re.Match[str]) -> str:
        name = re.search(r'<a href="/\d{4}/related/calendars/\w+/([a-z0-9_]+)">', m[0])
        if name is None:
            return m[0]
        on = parse.calendar_day(name[1])
        if on is None or on < day or (on == day and name[1] in today):
            return m[0]
        return ""

    return _CAL_ROW.sub(keep, raw(f"calendars-{house}.html").decode())


_MEETING_ROW = re.compile(r"<tr>\s*<td class=\"meetingDate\".*?</tr>", re.S)


def schedule_of(committees: tuple[str, ...]) -> str:
    def keep(m: re.Match[str]) -> str:
        name = re.search(r'<td class="meetingName">([^<]*)</td>', m[0])
        on_day = "Thu Feb 19" in m[0]
        return m[0] if name is not None and name[1] in committees and on_day else ""

    return _MEETING_ROW.sub(keep, raw(f"schedule-{DAY.isoformat()}.html").decode())


def site(
    day: date,
    *,
    last_vote: dict[str, int],
    calendars: tuple[str, ...] = (CALENDAR,),
    meetings: tuple[str, ...] = MEETINGS,
) -> dict[str, Recorded]:
    """Every URL a run may read, as the site stood the night of `day`."""
    listed = tuple(c for c in BILLS if day >= DAY or c not in NEW_ON_DAY)
    routes: dict[str, Recorded] = {}
    for house in ("assembly", "senate"):
        routes[parse.vote_list_url(YEAR, house)] = _html(votes_until(house, last_vote[house]))
        routes[parse.calendar_list_url(YEAR, house)] = _html(calendars_until(house, day, calendars))
    routes[parse.calendar_url(YEAR, "assembly", CALENDAR)] = Recorded(
        raw(f"calendar-{CALENDAR}.html"), "text/html"
    )
    for house, kind in parse.LISTS:
        routes[parse.listing_url(YEAR, house, kind)] = _html(listing_of(house, kind, listed))
    routes[parse.schedule_url(DAY)] = _html(schedule_of(meetings))
    for code in listed:
        routes[parse.proposal_url(YEAR, ref(code))] = _html(page_until(code, day))
    for path in FIXTURES.glob("roll-*.html.gz"):
        vote_id = path.name.removeprefix("roll-").removesuffix(".html.gz")
        routes[parse.vote_url(YEAR, vote_id)] = Recorded(raw(f"roll-{vote_id}.html"), "text/html")
    # The committee records each page links (K-353), as recorded on 2026-12-01. A motion the
    # page's history does not report yet is not read, so later sessions in them change nothing.
    for code in listed:
        for link in parse.proposal_page(raw(f"{code}.html"), ref(code)).records:
            body = raw(f"rocp-{link.doc_id}.html")
            routes[parse.record_url(link)] = Recorded(body, "text/html")
    return routes


def replay(day: date, **kw: object) -> ReplayHttp:
    return ReplayHttp(site(day, **kw))  # type: ignore[arg-type]
