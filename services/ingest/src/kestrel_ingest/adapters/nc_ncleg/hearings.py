"""North Carolina committee meetings into core.hearings (K-511, decision 0561).

The General Assembly's Legislative Calendar is the official committee meeting schedule. Its
current page (`/LegislativeCalendar/`) lists the meetings ahead, and its month pages
(`/LegislativeCalendar/<month>/<year>`) keep every past meeting back to 2006. Each row gives the
day, time, chamber, committee, room, status ("CANCELLED", "UPDATED", an "Ended" badge), a notice
document, and the bills on the agenda linked to `/BillLookUp/<year>/<H|S><n>`.

* **Live** (`step`) is a budgeted extra step of the fast adapter's run: one current calendar
  read, then a commit only of the rows whose fields moved. A meeting still ahead that leaves the
  calendar is marked cancelled. A past meeting keeps its row.
* **Backfill** (`hearings_backfill`) reads each month from January 2025, one request a month, as
  a silent backfill (rule 5), resumable through its cursor.

The calendar prints a House or Senate measure only as `H2`/`S13`; the number is unique in its
chamber, so the stored bill's own `bill_type` is read from core (`HB 2`, `HR 1`) before the
meeting is committed. An agenda line for a bill Kestrel does not hold keeps its text.

Times are Eastern (rule 7). Every payload is stored raw before parsing (rule 3).
"""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.nc_ncleg.parse import NC, TZ, session_year
from kestrel_ingest.fast.live import RunContext, part_of
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

SOURCE = "nc-ncleg"
PREFIX = f"{SOURCE}:calendar:"
WWW = "https://www.ncleg.gov"
CURRENT_URL = f"{WWW}/LegislativeCalendar/"
MONTH_URL = f"{WWW}/LegislativeCalendar/{{month}}/{{year}}"
EASTERN = ZoneInfo(TZ)

_GROUP = re.compile(r'<div class="row cal-event-day">')
_DATE_LINE = re.compile(r'<div class="col-12 cal-event-day-full">\s*([^<]+?)\s*</div>')
_BLOCK = re.compile(r'<div class="cal-event row">([\s\S]*?)(?=<div class="cal-event row">|$)')
_CLOCK = re.compile(r"(\d{1,2}):(\d{2})\s*([AP])M", re.I)
_CHAMBER = re.compile(r'<span class="text-dark fw-bold">\s*(House|Senate):\s*</span>')
_COMMITTEE = re.compile(
    r'<a href="(/Committees/CommitteeInfo/(House|Senate)/(\d+))"[^>]*>([^<]+)</a>'
)
_NOTICE = re.compile(r'href="(/Committees/NoticeDocument/(\d+)/[^"]*)"')
_BILL = re.compile(r'<a href="/BillLookUp/(\d{4})/([HS])(\d+)"[^>]*>([^<]+)</a>')
_LOCATION = re.compile(r'<div class="col-12 offset-sm-3[^"]*">([\s\S]*?)</div>')

CHAMBER = {"House": "nc-lower", "Senate": "nc-upper"}


class ShapeChanged(ValueError):
    """The calendar no longer has the rows this adapter reads."""


@dataclass(frozen=True)
class Bill:
    letter: str  # 'H' or 'S'
    base_number: int
    bill_type: str = ""  # filled from core before commit: 'HB', 'HR', ...
    identifier: str = ""

    @property
    def number(self) -> int:
        return self.base_number


@dataclass(frozen=True)
class Item:
    bill: Bill | None
    item_kind: str
    description: str
    removed: bool = False


@dataclass(frozen=True)
class Meeting:
    key: str
    chamber_id: str
    committee_code: str
    committee_name: str
    kind: str
    starts_at: datetime
    location: str | None
    status: str
    agenda_url: str | None
    title: str
    items: tuple[Item, ...]

    @property
    def source_key(self) -> str:
        return f"{PREFIX}{self.key}"

    @property
    def session_identifier(self) -> str:
        return str(session_year(self.starts_at.date()))

    @property
    def committee_source_key(self) -> str:
        return f"{SOURCE}/{self.committee_code}"


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _day(line: str) -> date:
    m = re.search(r"([A-Z][a-z]+)\s+(\d{1,2}),\s*(\d{4})", line)
    if not m:
        raise ShapeChanged(f"calendar day without a date: {line!r}")
    return date(int(m[3]), datetime.strptime(m[1][:3], "%b").month, int(m[2]))


def _status(block: str, name: str) -> str:
    said = f"{name} {_text(block)}".upper()
    if "CANCELLED" in said:
        return "cancelled"
    if re.search(r"\bEnded\b", block):
        return "held"
    if "UPDATED" in said:
        return "changed"
    return "scheduled"


def _meeting(block: str, day: date) -> Meeting | None:
    committee = _COMMITTEE.search(block)
    if committee is None:
        return None  # a session, a press conference, or a commission: not a committee meeting
    chamber = CHAMBER[committee[2]]
    raw_name = _text(committee[4])
    name = re.sub(r"\s*--\s*(CANCELLED|UPDATED)\s*$", "", raw_name, flags=re.I).strip()
    clock = _CLOCK.search(block)
    at = time(0)
    if clock:
        hour = int(clock[1]) % 12 + (12 if clock[3].upper() == "P" else 0)
        at = time(hour, int(clock[2]))
    notice = _NOTICE.search(block)
    key = notice[2] if notice else f"{day.isoformat()}:{committee[3]}"
    location = None
    place = _LOCATION.search(block)
    if place:
        location = _text(re.sub(r'<span class="badge[\s\S]*?</span>', "", place[1])) or None
    items: list[Item] = []
    for m in _BILL.finditer(block):
        bill = Bill(m[2].upper(), int(m[3]))
        items.append(Item(bill, "public_hearing", _text(m[4])))
    return Meeting(
        key=key,
        chamber_id=chamber,
        committee_code=f"{committee[2].lower()}-{committee[3]}",
        committee_name=name,
        kind="committee",
        starts_at=datetime.combine(day, at, EASTERN),
        location=location,
        status=_status(block, raw_name),
        agenda_url=f"{WWW}{notice[1]}" if notice else None,
        title=f"{name} meeting",
        items=tuple(items),
    )


def parse_calendar(body: bytes) -> list[Meeting]:
    text = body.decode("utf-8", "replace")
    if "Legislative Calendar" not in text:
        raise ShapeChanged("the legislative calendar changed shape")
    out: list[Meeting] = []
    for group in _GROUP.split(text)[1:]:
        line = _DATE_LINE.search(group)
        if line is None:
            continue
        day = _day(_text(line[1]))
        for block in _BLOCK.findall(group):
            meeting = _meeting(block, day)
            if meeting is not None:
                out.append(meeting)
    return out


def month_url(month: int, year: int) -> str:
    return MONTH_URL.format(month=month, year=year)


def _digest(meeting: Meeting) -> str:
    body = "|".join(
        [
            meeting.chamber_id,
            meeting.committee_code,
            meeting.starts_at.isoformat(),
            meeting.status,
            meeting.location or "",
            ",".join(f"{i.bill.letter}{i.bill.base_number}" for i in meeting.items if i.bill),
        ]
    )
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def resolve(conn: Any, meeting: Meeting) -> Meeting:
    """Give each House/Senate number the stored bill's real type (HB, HR, HJR, ...)."""
    numbers = sorted({i.bill.base_number for i in meeting.items if i.bill})
    if not numbers:
        return meeting
    cur = conn.cursor()
    cur.execute(
        "select b.base_number, b.bill_type, b.identifier from core.bills b"
        " join core.sessions s on s.id = b.session_id where b.jurisdiction_id = %s"
        " and s.identifier = %s and b.origin_chamber_id = %s and b.base_number = any(%s)",
        (NC, meeting.session_identifier, meeting.chamber_id, numbers),
    )
    found = {int(r[0]): (str(r[1]), str(r[2])) for r in cur.fetchall()}
    conn.commit()
    if not found:
        return meeting
    items = tuple(
        replace(
            item,
            bill=replace(
                item.bill,
                bill_type=found[item.bill.base_number][0],
                identifier=found[item.bill.base_number][1],
            ),
        )
        if item.bill and item.bill.base_number in found
        else item
        for item in meeting.items
    )
    return replace(meeting, items=items)


def _commit(ctx: RunContext, meeting: Meeting, raw_id: int, *, live: bool) -> None:
    meeting = resolve(ctx.conn, meeting)
    counts = commit_meeting(
        ctx.conn.cursor(),
        meeting,
        jurisdiction_id=NC,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_id,
        run_id=ctx.run_id,
        live=live and meeting.starts_at > ctx.now,
    )
    for name, n in counts.items():
        ctx.counts[name] += n
    ctx.conn.commit()


def _get(ctx: RunContext, url: str, key: str) -> Any:
    try:
        part = ctx.client.get(url)
    except Exception as e:
        ctx.errors.append({"ref": key, "error": f"{type(e).__name__}: {e}"})
        return None
    if part.status != 200:
        ctx.errors.append({"ref": key, "error": f"HTTP {part.status}"})
        return None
    return part


def step(ctx: RunContext, *, live: bool, force: bool = False) -> None:
    """Read the current calendar and commit the rows that changed. The caller's run is open."""
    cursor_key = f"{SOURCE}:hearings"
    value = dict(load_cursor(ctx.conn, cursor_key, NC).value)
    seen: dict[str, str] = dict(value.get("seen") or {})
    part = _get(ctx, CURRENT_URL, "calendar")
    if part is None:
        return
    raw_id = ctx.sink(RawObject(RawRef(SOURCE, "calendar/current"), (part_of("calendar", part),)))[
        "calendar"
    ]
    try:
        meetings = parse_calendar(part.body)
    except ShapeChanged as e:
        ctx.errors.append({"ref": "calendar", "error": str(e)})
        return
    present = {m.source_key for m in meetings}
    for meeting in meetings:
        digest = _digest(meeting)
        if not force and seen.get(meeting.source_key) == digest:
            continue
        _commit(ctx, meeting, raw_id, live=live)
        seen[meeting.source_key] = digest
    ctx.counts["hearings_seen"] += len(meetings)
    if live and meetings:
        counts = cancel_missing_meetings(
            ctx.conn.cursor(),
            prefix=PREFIX,
            present=present,
            now=ctx.now,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=raw_id,
            run_id=ctx.run_id,
            live=live,
        )
        for name, n in counts.items():
            ctx.counts[name] += n
        ctx.conn.commit()
    value["seen"] = seen
    value["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, cursor_key, NC, Cursor(value))
    ctx.conn.commit()
