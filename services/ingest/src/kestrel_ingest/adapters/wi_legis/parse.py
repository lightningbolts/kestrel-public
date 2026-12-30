"""Parse the Wisconsin Legislature's own pages (K-129, decision 0164).

Every page is HTML from `docs.legis.wisconsin.gov` (LTSB), except the committee schedule, which
is the print view of `committeeschedule.legis.wisconsin.gov`. robots.txt disallows `/feed/`,
`/frame/`, `/scroll/` and `/search` on `docs.`; nothing read here is under those paths. The
schedule host has no robots.txt.

* **Vote lists** (`/<year>/related/votes/assembly`, `/senate`): one row per roll call, newest
  last, each naming its bill (`/document/session/2025/REG/AB1`). A new row is a new roll call.
* **Floor calendar lists** (`/<year>/related/calendars/assembly`, `/senate`): one row per daily
  calendar, its date in its name (`assembly_calendar_26_02_19`, `senate_calendar_2026_03_17`,
  `assembly_calendar_lrb_cc_2_19_26`). A calendar's own page names its bills in its text
  ("Assembly Bill 604").
* **Committee schedule** (`/?StartDate=<day>&...&ViewType=listWeek&Print=true`): one table row
  per meeting of the week, with the bills it takes up (`SB628; SB929`).
* **Proposal lists** (`/<year>/proposals/reg/<asm|sen>/<bill|joint_resolution|resolution>`):
  every regular-session proposal with its status ("A - Education").
* **Proposal page** (`/<year>/proposals/ab1`): title, relating clause, the full history (date,
  house, action, journal page, a link to each floor roll call), and the text links.
* **Roll call page** (`/<year>/related/votes/<assembly|senate>/av0005`): the counts, each
  member's position, the date and the time.
* **Record of Committee Proceedings** (`/<year>/related/records/<assembly|senate|joint>/<committee>/
  1900584`, linked from the proposal page): each executive session's motions, with the members
  who voted aye and no by name (K-353, decision 0424).

The pages are the legislature's own and carry no stated format, so each parser checks the shape
it expects and raises `ShapeChanged` rather than write bad rows (decision 0149, section 1 rule 9).
"""

from __future__ import annotations

import html as htmllib
import re
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Literal
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.wi_legis.fiscal import fiscal_links
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastSnap,
    FiscalLinkSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "wi-legis"
SOURCE_LABEL = "Wisconsin State Legislature"
WI = "ocd-jurisdiction/country:us/state:wi/government"
TZ = "America/Chicago"
BASE = "https://docs.legis.wisconsin.gov"
SCHEDULE = "https://committeeschedule.legis.wisconsin.gov"

CHAMBERS = {"assembly": "wi-lower", "senate": "wi-upper"}
HOUSE_OF = {"A": "assembly", "S": "senate"}
# Proposal kinds: the site's code prefix after the house letter, its list path, its name.
KINDS = {
    "B": ("bill", "Bill"),
    "JR": ("joint_resolution", "Joint Resolution"),
    "R": ("resolution", "Resolution"),
}
SIMPLE_RESOLUTIONS = {"AR", "SR"}
LISTS = tuple((house, kind) for house in ("asm", "sen") for kind, _ in KINDS.values())


class ShapeChanged(ValueError):
    """A page no longer has the shape this parser reads."""


@dataclass(frozen=True, order=True)
class BillRef:
    bill_type: str  # 'AB', 'SB', 'AJR', 'SJR', 'AR', 'SR'
    number: int

    @property
    def code(self) -> str:  # the site's own id, lower case: 'ab604'
        return f"{self.bill_type.lower()}{self.number}"

    @property
    def chamber_id(self) -> str:
        return CHAMBERS[HOUSE_OF[self.bill_type[0]]]

    @property
    def identifier(self) -> str:
        return f"{self.bill_type} {self.number}"

    @property
    def base_number(self) -> int:
        return self.number


_CODE = re.compile(r"^(A|S)(B|JR|R)(\d{1,5})$", re.I)


def bill_ref(code: str) -> BillRef | None:
    """'ab604', 'AB604' or 'SJR 1' -> BillRef; None for anything else."""
    m = _CODE.match(code.replace(" ", ""))
    if m is None:
        return None
    return BillRef(f"{m[1]}{m[2]}".upper(), int(m[3]))


_NAMED = re.compile(r"\b(Assembly|Senate) (Bill|Joint Resolution|Resolution) (\d{1,5})\b")
_NAME_KIND = {"Bill": "B", "Joint Resolution": "JR", "Resolution": "R"}


def named_bills(text: str) -> set[BillRef]:
    """Every 'Assembly Bill 604' or 'Senate Joint Resolution 1' in a text."""
    return {BillRef(f"{h[0]}{_NAME_KIND[k]}", int(n)) for h, k, n in _NAMED.findall(text)}


def session_year(today: date) -> int:
    """The biennium's first (odd) year: 2025 for 2025 and 2026."""
    return today.year if today.year % 2 else today.year - 1


# --- URLs ----------------------------------------------------------------------------------------


def proposal_url(year: int, bill: BillRef) -> str:
    return f"{BASE}/{year}/proposals/{bill.code}"


def vote_list_url(year: int, house: str) -> str:
    return f"{BASE}/{year}/related/votes/{house}"


def vote_url(year: int, vote_id: str) -> str:
    return f"{BASE}/{year}/related/votes/{HOUSE_OF[vote_id[0].upper()]}/{vote_id}"


def calendar_list_url(year: int, house: str) -> str:
    return f"{BASE}/{year}/related/calendars/{house}"


def calendar_url(year: int, house: str, name: str) -> str:
    return f"{BASE}/{year}/related/calendars/{house}/{name}"


def listing_url(year: int, house: str, kind: str) -> str:
    return f"{BASE}/{year}/proposals/reg/{house}/{kind}"


def schedule_url(day: date) -> str:
    return (
        f"{SCHEDULE}/?StartDate={day.isoformat()}&CommitteeID=-1&CommItemVisibleName="
        "&TopicID=-1&ViewType=listWeek&Print=true"
    )


# --- shared helpers ------------------------------------------------------------------------------


def _text(fragment: str, sep: str = "") -> str:
    """Tags out, entities decoded, spaces collapsed. Inline tags (links) join their words as
    printed ('Wittke, Novak'); a block page (a calendar) passes `sep=" "`."""
    no_tags = re.sub(r"<br\s*/?>|</(?:p|div|td|tr|li|h\d)>", " ", fragment)
    no_tags = re.sub(r"<[^>]+>", sep, no_tags)
    return " ".join(htmllib.unescape(no_tags).split())


def _decode(body: bytes) -> str:
    return body.decode("utf-8", errors="replace")


def _between(page: str, start: str, end: str) -> str:
    i = page.find(start)
    if i < 0:
        return ""
    j = page.find(end, i + len(start))
    return page[i : j if j >= 0 else len(page)]


def _us_date(raw: str) -> date:  # '2/19/2025'
    m, d, y = (int(x) for x in raw.split("/"))
    return date(y, m, d)


# --- vote lists ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class VoteRow:
    vote_id: str  # 'av0285'
    number: int
    session: str  # 'REG', or a special session's code ('MY6')
    bill: BillRef | None  # None when the roll call is on no proposal
    question: str  # 'PASSAGE'


_VOTE_ROW = re.compile(
    r'<a href="/\d{4}/related/votes/(?:assembly|senate)/((?:av|sv)(\d+))">[^<]*</a></div>\s*'
    r'<div class="span3">(.*?)</div>\s*<div class="span6">(.*?)</div>',
    re.S,
)
_SESSION_DOC = re.compile(r"/document/session/\d{4}/(\w+)/(\w+)\"")


def vote_list(body: bytes) -> list[VoteRow]:
    page = _decode(body)
    if 'class="infoLinks"' not in page:
        raise ShapeChanged("a vote list with no infoLinks list")
    out = []
    for vote_id, number, item, question in _VOTE_ROW.findall(page):
        doc = _SESSION_DOC.search(item)
        out.append(
            VoteRow(
                vote_id=vote_id,
                number=int(number),
                session=doc[1].upper() if doc else "",
                bill=bill_ref(doc[2]) if doc else None,
                question=_text(question),
            )
        )
    return out


# --- floor calendars -----------------------------------------------------------------------------

_CAL_LINK = re.compile(r'href="/\d{4}/related/calendars/(assembly|senate)/([a-z0-9_]+)"')
_CAL_DATES = (
    (re.compile(r"_(\d{4})_(\d{2})_(\d{2})(?:_|$)"), ("y", "m", "d")),  # senate_calendar_2026_03_17
    (
        re.compile(r"_(\d{2})_(\d{2})_(\d{2})(?:_|$)"),
        ("yy", "m", "d"),
    ),  # assembly_calendar_26_02_19
)
_CAL_MDY = re.compile(r"_(\d{1,2})_(\d{1,2})_(\d{2})$")  # assembly_calendar_lrb_cc_2_19_26


def calendar_day(name: str) -> date | None:
    """The day a calendar is for, from its name. None when the name carries no date."""
    for pattern, order in _CAL_DATES:
        m = pattern.search(name)
        if m:
            parts = dict(zip(order, (int(x) for x in m.groups()), strict=True))
            year = parts.get("y") or 2000 + parts["yy"]
            try:
                return date(year, parts["m"], parts["d"])
            except ValueError:
                return None
    m = _CAL_MDY.search(name)
    if m:
        try:
            return date(2000 + int(m[3]), int(m[1]), int(m[2]))
        except ValueError:
            return None
    return None


def calendar_list(body: bytes) -> list[tuple[str, str]]:
    """(house, name) of every calendar on a calendar list, in page order, without repeats."""
    page = _decode(body)
    if 'class="infoLinks"' not in page and "related/calendars" not in page:
        raise ShapeChanged("a calendar list with no calendars section")
    seen: dict[tuple[str, str], None] = {}
    for house, name in _CAL_LINK.findall(page):
        seen.setdefault((house, name), None)
    return list(seen)


def calendar_bills(body: bytes) -> set[BillRef]:
    """The proposals a daily calendar names."""
    page = _decode(body)
    i = page.find('id="document"')
    if i < 0:
        raise ShapeChanged("a calendar page with no document")
    return named_bills(_text(page[i:], " "))


def document_part(body: bytes) -> str:
    """The calendar's own text, without the site's frame, for its revision."""
    page = _decode(body)
    i = page.find('id="document"')
    return _text(page[i:], " ") if i >= 0 else _text(page, " ")


# --- committee schedule --------------------------------------------------------------------------


@dataclass(frozen=True)
class Meeting:
    day: date
    committee: str  # 'Senate - Natural Resources, Veteran and Military Affairs'
    notice: str  # 'Executive Session 10:00 AM 7 south'
    cancelled: bool
    bills: tuple[BillRef, ...]


_WEEK = re.compile(
    r'id="tblTitleDate"[^>]*>\s*(\w{3}) (\d{1,2}), (\d{4}) - (\w{3}) (\d{1,2}), (\d{4})'
)
_MEETING = re.compile(
    r'<td class="meetingDate"[^>]*>(.*?)</td>\s*<td class="meetingName">(.*?)</td>\s*'
    r'<td class="meetingNotice">(.*?)</td>\s*<td class="meetingItems">(.*?)</td>',
    re.S,
)
_MONTHS = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}


def schedule(body: bytes) -> list[Meeting]:
    """The meetings of the week the print view shows."""
    page = _decode(body)
    week = _WEEK.search(page)
    if week is None or 'id="printTable"' not in page:
        raise ShapeChanged("a committee schedule with no week title or table")
    first = date(int(week[3]), _MONTHS[week[1]], int(week[2]))
    last = date(int(week[6]), _MONTHS[week[4]], int(week[5]))
    out = []
    for raw_day, name, notice, items in _MEETING.findall(page):
        parts = _text(raw_day).split()  # ['Thu', 'Feb', '19']
        if len(parts) != 3 or parts[1] not in _MONTHS:
            raise ShapeChanged(f"a schedule date {raw_day!r}")
        month, day_n = _MONTHS[parts[1]], int(parts[2])
        day = next(
            (
                d
                for d in (date(y, month, day_n) for y in {first.year, last.year})
                if first <= d <= last
            ),
            None,
        )
        if day is None:
            raise ShapeChanged(f"a schedule date {raw_day!r} outside {first} to {last}")
        notice_text = _text(notice)
        bills = tuple(b for b in (bill_ref(t) for t in _text(items).split(";")) if b is not None)
        out.append(
            Meeting(
                day=day,
                committee=_text(name),
                notice=notice_text,
                cancelled=notice_text.upper().startswith("CANCELED")
                or notice_text.upper().startswith("CANCELLED"),
                bills=bills,
            )
        )
    return out


@dataclass(frozen=True)
class ScheduleMeeting:
    """One meeting on the print view, with what K-512 stores."""

    day: date
    committee: str  # 'Judiciary and Public Safety', without the chamber prefix
    chamber_id: str | None  # 'wi-upper', 'wi-lower', None for a joint meeting
    kind: str  # 'Public Hearing', 'Executive Session', '13.10 Meeting', ...
    starts_at: datetime  # aware, Central
    location: str | None
    status: str  # scheduled, changed, cancelled
    bills: tuple[BillRef, ...]


_CLOCK = re.compile(r"(\d{1,2}):(\d{2})\s*([AP])\.?M\.?", re.I)
_STATUS = re.compile(r"^\s*(REVISED|CANCELED|CANCELLED)\s*:?\s*", re.I)


def _chamber(committee: str) -> tuple[str | None, str]:
    for prefix, chamber in (("Senate - ", "wi-upper"), ("Assembly - ", "wi-lower")):
        if committee.startswith(prefix):
            return chamber, committee[len(prefix) :].strip()
    if committee.startswith("Joint - "):
        return None, committee[len("Joint - ") :].strip()
    return None, committee


def schedule_meetings(body: bytes) -> list[ScheduleMeeting]:
    """The week's meetings with their time, room, status and bills. A row the source marks
    CANCELED is cancelled; a REVISED row is changed. The source gives no held status."""
    page = _decode(body)
    week = _WEEK.search(page)
    if week is None or 'id="printTable"' not in page:
        raise ShapeChanged("a committee schedule with no week title or table")
    first = date(int(week[3]), _MONTHS[week[1]], int(week[2]))
    last = date(int(week[6]), _MONTHS[week[4]], int(week[5]))
    out: list[ScheduleMeeting] = []
    for raw_day, name, notice, items in _MEETING.findall(page):
        parts = _text(raw_day).split()
        if len(parts) != 3 or parts[1] not in _MONTHS:
            raise ShapeChanged(f"a schedule date {raw_day!r}")
        month, day_n = _MONTHS[parts[1]], int(parts[2])
        day = next(
            (
                d
                for d in (date(y, month, day_n) for y in {first.year, last.year})
                if first <= d <= last
            ),
            None,
        )
        if day is None:
            raise ShapeChanged(f"a schedule date {raw_day!r} outside {first} to {last}")
        notice_text = _text(notice)
        status = "scheduled"
        upper = notice_text.upper()
        if upper.startswith(("CANCELED", "CANCELLED")):
            status = "cancelled"
        elif upper.startswith("REVISED"):
            status = "changed"
        kind = _STATUS.sub("", notice_text).strip()
        at: time | None = None
        location = None
        clock = _CLOCK.search(kind)
        if clock is not None:
            hour, minute, half = int(clock[1]), int(clock[2]), clock[3].upper()
            if half == "P" and hour != 12:
                hour += 12
            if half == "A" and hour == 12:
                hour = 0
            at = time(hour, minute)
            after = kind[clock.end() :].strip()
            location = after or None
            kind = kind[: clock.start()].strip() or "Meeting"
        committee = _text(name)
        chamber_id, committee = _chamber(committee)
        starts_at = datetime.combine(day, at or time(0, 0), ZoneInfo(TZ))
        bills = tuple(b for b in (bill_ref(t) for t in _text(items).split(";")) if b is not None)
        out.append(
            ScheduleMeeting(
                day=day,
                committee=committee,
                chamber_id=chamber_id,
                kind=kind,
                starts_at=starts_at,
                location=location,
                status=status,
                bills=bills,
            )
        )
    return out


# --- proposal lists ------------------------------------------------------------------------------

_LISTED = re.compile(
    r'<a href="/\d{4}/proposals/reg/(?:asm|sen)/\w+/([a-z]+\d+)">[^<]*</a></div>\s*'
    r'<div class="span3">(.*?)</div>',
    re.S,
)


def listing(body: bytes) -> dict[str, str]:
    """Each regular-session proposal on a list page -> its status ('A - Education')."""
    page = _decode(body)
    if 'class="infoLinks"' not in page:
        raise ShapeChanged("a proposal list with no infoLinks list")
    out = {}
    for code, status in _LISTED.findall(page):
        ref = bill_ref(code)
        if ref is not None:
            out[ref.code] = _text(status)
    return out


# --- the proposal page ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HistoryRow:
    acted_on: date
    house: str | None  # 'assembly', 'senate', or None
    description: str
    votes: tuple[str, ...]  # roll call ids the row links: ('av0005',)


@dataclass(frozen=True)
class Page:
    bill: BillRef
    title: str  # the relating clause, without 'Relating to: '
    description: str | None  # the full 'An Act to ...' sentence
    status: str | None
    history: tuple[HistoryRow, ...]
    versions: tuple[tuple[str, str, str], ...]  # (key, label, url)
    act: str | None  # '2025 Wisconsin Act 12'
    sponsors: tuple[tuple[str, str | None, bool, str | None], ...]  # name, id, primary, house
    records: tuple[RecordLink, ...] = ()  # the committee records the page links
    fiscal: tuple[FiscalLinkSnap, ...] = ()  # its fiscal estimates list (decision 0529)


@dataclass(frozen=True)
class RecordLink:
    """A Record of Committee Proceedings the proposal page links."""

    path: str  # '/2025/related/records/assembly/education/1900584'
    house: str  # 'assembly', 'senate', or 'joint'
    doc_id: str  # '1900584'
    label: str  # 'AB3 ROCP for Committee on Education On 2/17/2025'
    reported_on: date | None  # the date in the label: the day the committee reported


_RECORD_LINK = re.compile(
    r'<a href="(/\d{4}/related/records/(assembly|senate|joint)/\w+/(\d+))">([^<]+)</a>'
)
_REPORTED_ON = re.compile(r"\bOn (\d{1,2}/\d{1,2}/\d{4})\s*$")


def record_links(links_html: str) -> tuple[RecordLink, ...]:
    out: dict[str, RecordLink] = {}
    for path, house, doc_id, label in _RECORD_LINK.findall(links_html):
        text = _text(label)
        on = _REPORTED_ON.search(text)
        out.setdefault(
            doc_id, RecordLink(path, house, doc_id, text, _us_date(on[1]) if on else None)
        )
    return tuple(out.values())


def record_url(link: RecordLink) -> str:
    return f"{BASE}{link.path}"


_H1 = re.compile(r'<div class="proposalTitle">\s*<h1>(.*?)</h1>', re.S)
_ROW = re.compile(
    r'<tr class="historyRow"><td class="date">(\d{1,2}/\d{1,2}/\d{4})\s*(.*?)</td>'
    r'<td class="entry">(.*?)</td>',
    re.S,
)
_HOUSE = re.compile(r'title="(Assembly|Senate)"')
_VOTE_LINK = re.compile(r'href="/document/votes/\d{4}/((?:av|sv)\d+)"')
_DOC_LINK = re.compile(
    r'<a href="(/document/(proposaltext|enrolledbills|vetoedenrolledbills)/\d{4}/REG/\w+)">'
    r"([^<]+)</a>"
)
_ACT_LINK = re.compile(r'<a href="/document/acts/(\d{4})/(\d+)">')
_LEGISLATOR = re.compile(r'<a rel="legislator/\d{4}/(\d+)"[^>]*>([^<]+)</a>')


def _sponsors(entry: str) -> tuple[tuple[str, str | None, bool, str | None], ...]:
    """'Introduced by Representatives A, B and C; cosponsored by Senators D and E', or
    'Introduced by Committee on Assembly Organization'."""
    text = _text(entry)
    if not text.startswith("Introduced by"):
        return ()
    authors, _, cosponsors = entry.partition("cosponsored by")
    out: list[tuple[str, str | None, bool, str | None]] = []
    for fragment, primary in ((authors, True), (cosponsors, False)):
        words = _text(fragment)
        house = (
            "wi-lower" if "Representative" in words else "wi-upper" if "Senator" in words else None
        )
        for member, name in _LEGISLATOR.findall(fragment):
            out.append((htmllib.unescape(name).strip(), member, primary, house))
    if not out:  # a committee or a council introduced it
        name = text.removeprefix("Introduced by").split(";")[0].strip(" .")
        if name:
            out.append((name, None, True, None))
    return tuple(out)


def proposal_page(body: bytes, bill: BillRef) -> Page:
    page = _decode(body)
    h1 = _H1.search(page)
    if h1 is None or 'class="propHistory"' not in page:
        raise ShapeChanged(f"{bill.code}: a proposal page with no title or history")
    named = named_bills(_text(h1[1]))
    if named != {bill}:
        raise ShapeChanged(f"{bill.code}: the page is for {_text(h1[1])!r}")
    after_title = page[h1.end() :]
    first_p = re.search(r"<p>(.*?)</p>", after_title, re.S)
    sentence = _text(first_p[1]) if first_p else ""
    act_part, _, relating = sentence.partition("Relating to:")
    title = relating.strip() if relating else sentence
    status_m = re.search(r'<div class="propStatus">\s*<h2>Status:\s*(.*?)</h2>', page, re.S)
    history_html = _between(page, 'class="propHistory"', "</table>")
    rows = []
    sponsors: tuple[tuple[str, str | None, bool, str | None], ...] = ()
    for raw_date, house_html, entry in _ROW.findall(history_html):
        house = _HOUSE.search(house_html)
        if not sponsors:
            sponsors = _sponsors(entry)
        rows.append(
            HistoryRow(
                acted_on=_us_date(raw_date),
                house=house[1].lower() if house else None,
                description=_text(entry),
                votes=tuple(dict.fromkeys(_VOTE_LINK.findall(entry))),
            )
        )
    if not rows:
        raise ShapeChanged(f"{bill.code}: a proposal page with an empty history")
    links = _between(page, 'class="propLinks', 'class="propHistory"')
    versions = tuple(
        dict.fromkeys(
            (path, _text(label), f"{BASE}{path}.pdf") for path, _, label in _DOC_LINK.findall(links)
        )
    )
    act = _ACT_LINK.search(links)
    return Page(
        bill=bill,
        title=title or bill.identifier,
        description=sentence if act_part.strip() and relating else None,
        status=_text(status_m[1]) if status_m else None,
        history=tuple(rows),
        versions=versions,
        act=f"{act[1]} Wisconsin Act {act[2]}" if act else None,
        sponsors=sponsors,
        records=record_links(links),
        fiscal=fiscal_links(body),
    )


# --- actions -------------------------------------------------------------------------------------

# The history's own words -> Open Civic Data classes. Read in order; the first match wins.
_CLASS_WORDS: tuple[tuple[str, tuple[ActionClass, ...]], ...] = (
    (r"^introduced by", ("introduction", "filing")),
    (r"^read first time and referred to", ("reading-1", "referral-committee")),
    (r"^read first time", ("reading-1",)),
    (r"^(re-?)?referred to (joint )?committee on", ("referral-committee",)),
    (r"^received from (the )?(assembly|senate)", ("receipt",)),
    (
        r"^(assembly|senate) (substitute )?amendment \d+.* offered by",
        ("amendment-introduction",),
    ),
    (r"^(assembly|senate) (substitute )?amendment \d+.* adopted", ("amendment-passage",)),
    (
        r"^(assembly|senate) (substitute )?amendment \d+.* (rejected|laid on the table)",
        ("amendment-failure",),
    ),
    (r"^(assembly|senate) (substitute )?amendment \d+.* withdrawn", ("amendment-withdrawal",)),
    # A committee's report on an amendment is not its report on the bill.
    (r"^report (adoption of |rejection of )?(assembly|senate) (substitute )?amendment", ()),
    (
        r"^report .*(not recommended|rejection recommended|nonconcurrence recommended)",
        ("committee-passage-unfavorable",),
    ),
    (r"^report .*recommended by", ("committee-passage-favorable",)),
    (r"^read a second time", ("reading-2",)),
    (r"notwithstanding the objections of the governor", ()),  # set below
    (r"^read a third time and (passed|concurred in|adopted)", ("reading-3", "passage")),
    (r"^(passed|concurred in|adopted)\b", ("passage",)),
    (r"^read a third time", ("reading-3",)),
    (
        r"^failed (to pass|of passage|to concur|to adopt|of adoption|of concurrence)",
        ("failure",),
    ),
    (r"^nonconcurred in", ("failure",)),
    (r"^presented to the governor", ("executive-receipt",)),
    (r"^report (partial veto|partially vetoed)", ("executive-veto-line-item",)),
    (r"^report vetoed by the governor", ("executive-veto",)),
    (r"^report approved by the governor", ("executive-signature",)),
    (r"^published", ("became-law",)),
    (r"^withdrawn (by|from)", ()),
)
_CLASSES = tuple((re.compile(p, re.I), c) for p, c in _CLASS_WORDS)
_OVERRIDE = re.compile(r"notwithstanding the objections of the governor", re.I)


def classify(description: str) -> tuple[ActionClass, ...]:
    if _OVERRIDE.search(description):
        failed = re.match(r"^failed", description, re.I) is not None
        return ("veto-override-failure",) if failed else ("veto-override-passage",)
    for pattern, classes in _CLASSES:
        if pattern.search(description):
            return classes
    return ()


_COMMITTEE = re.compile(
    r"(?:referred to|recommended by) (?:joint )?committee on (.+?)(?:,|$| pursuant| and | by )",
    re.I,
)


def committee_named(description: str) -> str | None:
    """The committee an action refers a bill to or reports it from: 'Education'."""
    m = _COMMITTEE.search(description)
    return m[1].strip(" .") if m else None


def action_snap(row: HistoryRow) -> ActionSnap:
    classes = classify(row.description)
    chamber = CHAMBERS[row.house] if row.house else None
    executive = bool(
        {"executive-signature", "executive-veto", "executive-veto-line-item"} & set(classes)
    )
    committee = (
        "committee-passage-favorable" in classes or "committee-passage-unfavorable" in classes
    )
    actor: Literal["chamber", "committee", "executive", "other"] = (
        "executive"
        if executive
        else "committee"
        if committee
        else "chamber"
        if chamber
        else "other"
    )
    return ActionSnap(
        acted_on=row.acted_on,
        chamber_id=chamber,
        actor=actor,
        description=row.description,
        classification=classes,
        committee_ref=committee_named(row.description),
    )


# --- roll calls ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class RollCall:
    vote_id: str
    chamber_id: str
    bill: BillRef | None
    question: str
    counts: dict[str, int]
    casts: tuple[tuple[str, str], ...]  # (name, 'aye' | 'nay' | 'not_voting')
    voted_on: date
    voted_at: datetime | None


_COUNT = re.compile(r"(AYES|NAYS|NOT VOTING|PAIRED)\s*-\s*(\d+)")
_WHEN = re.compile(
    r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), (\w+ \d{1,2}, \d{4})"
    r"\s*(?:<br>\s*)?(\d{1,2}:\d{2} [AP]M)?"
)
_A_ROW = re.compile(
    r"<tr>\s*<td>(Y?)</td>\s*<td>(N?)</td>\s*<td>([^<]*)</td>\s*<td class=\"name\">([^<]+)</td>",
    re.S,
)
_A_PAIRED = re.compile(r">\s*PAIRED (AYE|NAY):\s*([^<]*)</p>")
_LABELS = {"AYES": "aye", "NAYS": "nay", "NOT VOTING": "not voting", "PAIRED": "paired"}


def roll_call(vote_id: str, body: bytes) -> RollCall:
    page = _decode(body)
    i = page.find('<div id="document" class="votes">')
    if i < 0:
        raise ShapeChanged(f"{vote_id}: a roll call page with no votes document")
    doc = page[i:]
    house = HOUSE_OF[vote_id[0].upper()]
    head = re.search(r'<b style="font-size: 1.2em">([^<]*)</b>(.*?)</p>', doc, re.S)
    bill = None
    question = ""
    if head:
        bill = bill_ref(_text(head[1]))
        bold = re.findall(r"<b>(.*?)</b>", head[2], re.S)
        question = _text(bold[-1]) if bold else ""
    counts: dict[str, int] = {}
    for label, n in _COUNT.findall(_text(doc)):
        counts.setdefault(_LABELS[label], int(n))
    if "aye" not in counts or "nay" not in counts:
        raise ShapeChanged(f"{vote_id}: a roll call with no AYES and NAYS counts")
    casts: list[tuple[str, str]] = []
    if house == "assembly":
        for aye, nay, nv, name in _A_ROW.findall(doc):
            position = "aye" if aye else "nay" if nay else "not_voting" if nv.strip() else None
            if position is None:
                raise ShapeChanged(f"{vote_id}: {name.strip()} has no position")
            casts.append((htmllib.unescape(name).strip(), position))
        # A pair is printed below the table, not in it: "PAIRED AYE: TITTL" and "PAIRED NAY:
        # RIVERA-WAGNER", one paragraph each (K-371, decision 0441).
        for side, names in _A_PAIRED.findall(doc):
            for name in htmllib.unescape(names).split(","):
                if name.strip():
                    casts.append((name.strip(), f"paired_{side.lower()}"))
    else:
        for label, block in re.findall(
            r'<td class="vote-count">\s*(AYES|NAYS|NOT VOTING|PAIRED)\s*-\s*\d+\s*</td>\s*<td>'
            r"(.*?)</table>",
            doc,
            re.S,
        ):
            position = {"AYES": "aye", "NAYS": "nay"}.get(label, "not_voting")
            for name in re.findall(r"<td>([^<]+)</td>", block):
                if name.strip():
                    casts.append((htmllib.unescape(name).strip(), position))
    when = _WHEN.search(_text(doc).replace(" ,", ","))
    if when is None:
        raise ShapeChanged(f"{vote_id}: a roll call with no date")
    voted_on = datetime.strptime(when[1], "%B %d, %Y").date()
    voted_at = None
    if when[2]:
        local = datetime.strptime(f"{when[1]} {when[2]}", "%B %d, %Y %I:%M %p")
        voted_at = local.replace(tzinfo=ZoneInfo(TZ))
    return RollCall(
        vote_id=vote_id,
        chamber_id=CHAMBERS[house],
        bill=bill,
        question=question,
        counts=counts,
        casts=tuple(casts),
        voted_on=voted_on,
        voted_at=voted_at,
    )


# --- committee records ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Motion:
    """One motion an executive session voted on, with the members by name."""

    ayes: int
    noes: int
    aye_names: tuple[str, ...] | None  # None when the names do not add up to the count
    no_names: tuple[str, ...] | None
    result: str  # 'PASSAGE RECOMMENDED'


@dataclass(frozen=True)
class CommitteeRecord:
    doc_id: str
    committee: str  # 'Committee on Education', 'Joint Committee on Finance'
    motions: tuple[Motion, ...]


_RECORD_HEAD = re.compile(
    r"Record of Committee Proceedings ((?:[A-Z][a-z]+ )*Committee on .+?|[A-Z][^.]*?"
    r"Committee) (?:Assembly|Senate) (?:Bill|Joint Resolution|Resolution) \d+"
)
# "Moved by Representative Penterman, seconded by Representative Duchow that Assembly Bill 3 be
# recommended for passage. Ayes: (8) Representative Kitchens; Representatives Mursau, ... and
# Brill. Noes: (5) Representatives Goeben, ... and Sheehan. PASSAGE RECOMMENDED, Ayes 8, Noes 5"
_MOTION = re.compile(
    r"Ayes: \((\d+)\) (.*?)\. Noes: \((\d+)\) (.*?)\. "
    r"([A-Z][A-Z0-9 ,'()-]*?), Ayes (\d+), Noes (\d+)"
)
_TITLE = re.compile(r"^(?:Representatives?|Senators?|Rep\.|Sen\.)\s+")


def _names(listed: str, count: int) -> tuple[str, ...] | None:
    """'Representative Kitchens; Representatives Mursau, Duchow and Brill' -> the family names
    as printed. 'None' is no one. None when the names do not add up to `count`."""
    out: list[str] = []
    if listed.strip() != "None":
        for group in listed.split(";"):
            group = _TITLE.sub("", group.strip())
            out.extend(n.strip() for n in re.split(r",\s*|\s+and\s+", group) if n.strip())
    return tuple(out) if len(out) == count else None


def committee_record(doc_id: str, body: bytes) -> CommitteeRecord:
    page = _decode(body)
    i = page.find('id="document"')
    text = _text(page[i:], " ") if i >= 0 else ""
    if "Record of Committee Proceedings" not in text:
        raise ShapeChanged(f"rocp {doc_id}: a committee record with no document")
    head = _RECORD_HEAD.search(text)
    if head is None:
        raise ShapeChanged(f"rocp {doc_id}: a committee record that names no committee")
    motions = []
    for ayes, aye_list, noes, no_list, result, ayes_n, noes_n in _MOTION.findall(text):
        # The tally after the result is the one the history prints. When the counts before the
        # names say otherwise, the names are left out and the vote fails the count check.
        agree = (int(ayes), int(noes)) == (int(ayes_n), int(noes_n))
        motions.append(
            Motion(
                ayes=int(ayes_n),
                noes=int(noes_n),
                aye_names=_names(aye_list, int(ayes_n)) if agree else None,
                no_names=_names(no_list, int(noes_n)) if agree else None,
                result=result.strip(),
            )
        )
    return CommitteeRecord(doc_id=doc_id, committee=head[1], motions=tuple(motions))


_ROW_TALLY = re.compile(r",?\s*Ayes (\d+), Noes (\d+)\s*$")


def _names_committee(description: str, committee: str) -> bool:
    """Whether a history row is this committee's: 'recommended by Committee on Education,'
    names the Assembly or Senate committee, not the Joint Committee on Education."""
    d, c = description.lower(), committee.lower()
    at = d.find(c)
    while at >= 0:
        joint_before = d[max(0, at - 6) : at] == "joint "
        if (c.startswith("joint ") or not joint_before) and d[at + len(c) : at + len(c) + 1] in (
            ",",
            "",
            " ",
        ):
            return True
        at = d.find(c, at + 1)
    return False


def committee_votes(page: Page, records: dict[str, bytes]) -> dict[int, tuple[str, VoteSnap]]:
    """The committee roll calls the bill history reports, by history row index: each motion of
    the page's committee records matched, in order, to the first history row of that committee
    with the same ayes and noes and no floor roll call (decision 0424). A motion the history
    does not report is left out, and so is a record not read."""
    rows = page.history
    used: dict[int, tuple[str, VoteSnap]] = {}
    for link in page.records:
        body = records.get(link.doc_id)
        if body is None:
            continue
        record = committee_record(link.doc_id, body)
        for n, motion in enumerate(record.motions, start=1):
            for i, row in enumerate(rows):
                if i in used or row.votes or row.house is None:
                    continue
                if link.house != "joint" and row.house != link.house:
                    continue
                tally = _ROW_TALLY.search(row.description)
                if tally is None or (int(tally[1]), int(tally[2])) != (motion.ayes, motion.noes):
                    continue
                if not _names_committee(row.description, record.committee):
                    continue
                used[i] = (
                    f"rocp{link.doc_id}.{n}",
                    _committee_vote(f"rocp{link.doc_id}.{n}", row, motion, record.committee),
                )
                break
    return used


def _committee_vote(key: str, row: HistoryRow, motion: Motion, committee: str) -> VoteSnap:
    counted = motion.aye_names is not None and motion.no_names is not None
    casts = (
        tuple(CastSnap(name_raw=n, position="aye") for n in motion.aye_names or ())
        + tuple(CastSnap(name_raw=n, position="nay") for n in motion.no_names or ())
        if counted
        else ()
    )
    return VoteSnap(
        source_key=key,
        chamber_id=CHAMBERS[row.house or ""],
        # The day the history and the journal print the report with its tally, which is the
        # day another source dates the same roll call (decision 0424).
        voted_on=row.acted_on,
        motion=_ROW_TALLY.sub("", row.description).strip(),
        committee_ref=committee,
        motion_kind="committee",
        threshold="majority_committee",
        result="pass" if motion.ayes > motion.noes else "fail",
        reported_counts={"aye": motion.ayes, "nay": motion.noes},
        casts=casts,
        count_failed=not counted,
    )


def motion_kind(description: str) -> str:
    d = description.lower()
    if "notwithstanding the objections" in d:
        return "override"
    if "reconsider" in d:
        return "reconsider"
    if re.match(r"^(assembly|senate) (substitute )?amendment", d):
        return "amendment"
    if re.search(
        r"\b(passed|concurred in|adopted|failed to pass|failed to concur|failed of|"
        r"failed to adopt|nonconcurred in)\b",
        d,
    ):
        return "passage"
    if re.search(r"\b(table|tabled|rules suspended|decision of the chair|refer|refused)\b", d):
        return "procedural"
    return "other"


def _result(description: str, roll: RollCall) -> Literal["pass", "fail"] | None:
    d = description.lower()
    if re.search(r"\b(failed|nonconcurred|rejected|refused|not adopted)\b", d):
        return "fail"
    if re.search(r"\b(passed|concurred in|adopted|suspended|ordered|laid on the table)\b", d):
        return "pass"
    return None


def vote_snap(row: HistoryRow, roll: RollCall) -> VoteSnap:
    # The motion is the history's words for the vote, without the counts: "Read a third time
    # and passed".
    motion = re.sub(r",?\s*Ayes \d+, Noes \d+.*$", "", row.description).strip() or roll.question
    kind = motion_kind(row.description)
    paired = roll.counts.get("paired", 0)
    reported = {k: v for k, v in roll.counts.items() if k != "paired" or paired}
    return VoteSnap(
        source_key=f"{roll.vote_id}",
        day_seq=int(roll.vote_id[2:]),
        chamber_id=roll.chamber_id,
        voted_on=roll.voted_on,
        # A roll call past midnight prints its time as PM ("Friday, February 20, 2026 12:23 PM"
        # for a vote on the night of February 19), so the time is kept only when the roll
        # call's date is the history row's (decision 0164).
        voted_at=roll.voted_at if roll.voted_on == row.acted_on else None,
        motion=motion,
        motion_kind=kind,  # type: ignore[arg-type]
        threshold="two_thirds_present" if kind == "override" else "majority_voting",
        result=_result(row.description, roll),
        reported_counts=reported,
        casts=tuple(CastSnap(name_raw=n, position=p) for n, p in roll.casts),  # type: ignore[arg-type]
    )


# --- the snapshot --------------------------------------------------------------------------------


def snapshot(
    year: int, page: Page, rolls: dict[str, bytes], records: dict[str, bytes] | None = None
) -> BillSnapshot:
    """One bill from its page, the roll call pages it links (by vote id), and the committee
    records it links (by document id)."""
    bill = page.bill
    actions = tuple(action_snap(r) for r in page.history)
    sponsors: list[SponsorSnap] = []
    ordinals = {True: 0, False: 0}
    for name, member, primary, house in page.sponsors:
        ordinals[primary] += 1
        sponsors.append(
            SponsorSnap(
                name_raw=name,
                kind="primary" if primary else "cosponsor",
                ordinal=ordinals[primary],
                source_member_id=member,
                chamber_id=house,
            )
        )
    votes = []
    seen: set[str] = set()
    committee = committee_votes(page, records or {})
    for i, row in enumerate(page.history):
        if i in committee:
            votes.append(committee[i][1])
        for vote_id in row.votes:
            if vote_id in seen:
                continue
            seen.add(vote_id)
            body = rolls.get(vote_id)
            if body is None:
                raise ShapeChanged(f"{bill.code}: roll call {vote_id} was not read")
            roll = roll_call(vote_id, body)
            if roll.bill is not None and roll.bill != bill:
                raise ShapeChanged(f"{vote_id} is on {roll.bill.identifier}, not {bill.identifier}")
            votes.append(vote_snap(row, roll))
    introduced = next((a.acted_on for a in actions if "introduction" in a.classification), None)
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{year}/{bill.code}",
        jurisdiction_id=WI,
        session_identifier=str(year),
        bill_type=bill.bill_type,
        base_number=bill.number,
        identifier=bill.identifier,
        origin_chamber_id=bill.chamber_id,
        title=page.title,
        description=page.description,
        introduced_on=introduced or (actions[0].acted_on if actions else None),
        session_law_cite=page.act,
        actions=actions,
        versions=tuple(
            VersionSnap(
                source_version_key=key, version_label=label, url=url, media_type="application/pdf"
            )
            for key, label, url in page.versions
        ),
        sponsors=tuple(sponsors),
        votes=tuple(votes),
        simple_resolution=bill.bill_type in SIMPLE_RESOLUTIONS,
        fiscal_links=page.fiscal,
    )
