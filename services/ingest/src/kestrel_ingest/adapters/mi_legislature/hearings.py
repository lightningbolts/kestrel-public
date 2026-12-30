"""Michigan committee meetings into core.hearings (K-511, decision 0561).

The Legislature's own committee meeting pages are the only source: the calendar at
`/Committees/Meetings?sortBy=CalendarTime` lists every meeting of the current week and ahead, and
each meeting page `/Committees/Meeting?meetingID=<id>` gives its committee, chamber, date, time,
room, status and agenda.

* **Live** (`step`), called from the fast adapter's own run after its bills: one calendar read,
  then a meeting page for each meeting the calendar marks new or updated, and for each item the
  small committee meeting RSS feed names. A meeting still ahead that leaves the calendar is
  marked cancelled by the shared helper. A past meeting keeps its row.
* **Backfill** (`hearings_backfill`): the meeting ids are sequential, so it walks them from the
  first January 2025 id to the newest calendar id, reading each meeting page once. It is
  resumable and writes no events (rule 5).

The source shows no "held": a past meeting keeps the status it had, `scheduled`, unless the
Legislature printed "Cancelled".

Every payload is stored raw before it is parsed (rule 3). Times are Eastern (rule 7). Bills on an
agenda are linked by identity (rule 6); a measure Kestrel does not hold keeps its printed line.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.mi_legislature.parse import MI, TZ, biennium_of
from kestrel_ingest.fast.live import RunContext, part_of
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

SOURCE = "mi-legislature"
PREFIX = f"{SOURCE}:meeting:"
CALENDAR_URL = "https://www.legislature.mi.gov/Committees/Meetings?sortBy=CalendarTime"
FEED_URL = "https://www.legislature.mi.gov/documents/publications/RssFeeds/comschedule.xml"
MEETING_URL = "https://www.legislature.mi.gov/Committees/Meeting?meetingID={id}"
EASTERN = ZoneInfo(TZ)
FIRST_ID = 4716  # the first meeting page the Legislature still publishes for January 2025
DETAILS_PER_LIVE = 40  # meeting pages a live step reads at most
BACKFILL_CHUNK = 25

# The agenda line's link is /Search/ExecuteSearch?docTypes=House Bill&number=6311.
_DOC_TYPES = {"House Bill": "HB", "Senate Bill": "SB"}
_BILL_LINK = re.compile(
    r'<a href="/Search/ExecuteSearch\?[^"]*docTypes=(?P<type>[^&"]+)[^"]*number=(?P<n>\d+)"'
    r"[^>]*>(?P<label>[^<]+)</a>(?P<after>[^<]*)"
)
_DAY = re.compile(r"<div style=\"font-weight:bold;\">\s*(\d{2})/(\d{2})/(\d{4})")
_UPDATED = re.compile(r"updated\s+(\d{2}/\d{2}/\d{4})", re.I)
_MEETING_ID = re.compile(r"meetingID=(\d+)")
_DATE = re.compile(r"(\d{1,2})\s*/\s*(\d{1,2})/(\d{4})")
_TIME = re.compile(r"(\d{1,2}):(\d{2})\s*([AP])\.?M\.?", re.I)


class ShapeChanged(ValueError):
    """A page without the rows this adapter reads: stop rather than write a bad hearing."""


@dataclass(frozen=True)
class Bill:
    bill_type: str
    base_number: int
    identifier: str


@dataclass(frozen=True)
class Item:
    bill: Bill | None
    item_kind: str
    description: str
    removed: bool = False


@dataclass(frozen=True)
class Meeting:
    id: int
    chamber_id: str | None
    committee_code: str | None
    committee_name: str | None
    kind: str
    starts_at: datetime
    location: str | None
    status: str
    agenda_url: str | None
    title: str
    items: tuple[Item, ...]

    @property
    def source_key(self) -> str:
        return f"{PREFIX}{self.id}"

    @property
    def session_identifier(self) -> str:
        return biennium_of(self.starts_at.year)

    @property
    def committee_source_key(self) -> str | None:
        return None if self.committee_code is None else f"{SOURCE}/{self.committee_code}"


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _row(body: str, label: str) -> str:
    """The right-hand cell of one form row, e.g. Date or Location."""
    m = re.search(
        rf'<div class="formLeft">{re.escape(label)}</div>\s*'
        rf'<div class="formRight">([\s\S]*?)</div>',
        body,
    )
    if not m:
        raise ShapeChanged(f"meeting page without a {label} row")
    return m.group(1)


def _when(body: str) -> tuple[date, time, bool]:
    raw = _text(_row(body, "Date"))
    found = _DATE.search(raw)
    if not found:
        raise ShapeChanged(f"meeting page without a date: {raw!r}")
    day = date(int(found[3]), int(found[1]), int(found[2]))
    clock = time(0)
    timed = _TIME.search(_text(_row(body, "Time")))
    if timed:
        hour = int(timed[1]) % 12 + (12 if timed[3].upper() == "P" else 0)
        clock = time(hour, int(timed[2]))
    return day, clock, bool(re.search(r"cancell?ed", raw, re.I))


def _committee(body: str) -> tuple[str | None, str | None]:
    cell = _row(body, "Committee(s)")
    m = re.search(r'href="(?P<url>https?://[^"]+)"[^>]*>(?P<name>[^<]+)</a>', cell)
    if not m:
        return None, None
    name = _text(m["name"])
    host = urlparse(m["url"]).netloc.lower()
    chamber = "mi-lower" if "house" in host else ("mi-upper" if "senate" in host else None)
    code = urlparse(m["url"]).path.strip("/").split("/")[-1].lower()
    if not code:
        code = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return chamber, code or None


def _bill(body: str, match: re.Match[str]) -> Bill | None:
    btype = _DOC_TYPES.get(match["type"].strip())
    if btype is None:
        return None
    number = int(match["n"])
    return Bill(btype, number, f"{btype} {number}")


def parse_meeting(body: bytes, meeting_id: int) -> Meeting:
    text = body.decode("utf-8", "replace")
    if 'id="main"' not in text or "Committee Meeting" not in text:
        raise ShapeChanged(f"meeting {meeting_id} page changed shape")
    day, clock, cancelled = _when(text)
    chamber, code = _committee(text)
    location = _text(_row(text, "Location")) or None
    committee = _text(_row(text, "Committee(s)")) or None
    agenda = _row(text, "Agenda")
    items: list[Item] = []
    for m in _BILL_LINK.finditer(agenda):
        bill = _bill(text, m)
        description = _text(f"{m['label']}{m['after']}") or m["label"]
        items.append(Item(bill, "public_hearing", description))
    meeting = Meeting(
        id=meeting_id,
        chamber_id=chamber,
        committee_code=code,
        committee_name=committee,
        kind="committee",
        starts_at=datetime.combine(day, clock, EASTERN),
        location=location,
        status="cancelled" if cancelled else "scheduled",
        agenda_url=MEETING_URL.format(id=meeting_id),
        title=f"{committee or 'Committee'} meeting",
        items=tuple(items),
    )
    return meeting


def parse_calendar(body: bytes) -> dict[int, str]:
    """Upcoming meeting ids and the day their page last changed, from the calendar page."""
    text = body.decode("utf-8", "replace")
    if "<title>Committee Meetings" not in text:
        raise ShapeChanged("the committee meeting calendar changed shape")
    out: dict[int, str] = {}
    for block in re.split(r'<div class="row" style="padding-top:15px;">', text)[-1:]:
        for part in re.split(r"<div>", block):
            ids = _MEETING_ID.findall(part)
            if not ids:
                continue
            updated = _UPDATED.search(_text(part))
            for meeting_id in ids:
                out[int(meeting_id)] = updated[1] if updated else ""
    return out


def parse_feed(body: bytes) -> dict[int, str]:
    """Meeting ids the RSS feed lists, with the line that says cancelled or updated."""
    text = body.decode("utf-8", "replace")
    out: dict[int, str] = {}
    for item in re.findall(r"<item>([\s\S]*?)</item>", text):
        ids = _MEETING_ID.findall(item)
        found = re.search(r"<description>([\s\S]*?)</description>", item)
        description = _text(found.group(1) if found else "")
        for meeting_id in ids:
            out[int(meeting_id)] = description
    return out


class Work:
    """One run's hearing work, with its own cursor."""

    def __init__(self, ctx: RunContext, *, live: bool, force: bool = False) -> None:
        self.ctx = ctx
        self.live = live
        self.force = force
        self.cursor_key = f"{SOURCE}:hearings" if live else f"{SOURCE}:hearings-backfill"
        self.value: dict[str, Any] = dict(load_cursor(ctx.conn, self.cursor_key, MI).value)
        self.calendar: dict[str, str] = dict(self.value.get("calendar") or {})
        self.horizon: str | None = self.value.get("horizon")

    def save(self) -> None:
        self.value["calendar"] = self.calendar
        self.value["horizon"] = self.horizon
        self.value["checked_at"] = self.ctx.now.isoformat()
        save_cursor(self.ctx.conn, self.cursor_key, MI, Cursor(self.value))
        self.ctx.conn.commit()

    def commit(self, meeting: Meeting, raw_id: int) -> None:
        from kestrel_ingest.adapters.mi_legislature.live import ensure_mi

        ensure_mi(self.ctx.conn, meeting.session_identifier)
        counts = commit_meeting(
            self.ctx.conn.cursor(),
            meeting,
            jurisdiction_id=MI,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=raw_id,
            run_id=self.ctx.run_id,
            live=self.live and meeting.starts_at > self.ctx.now,
        )
        for name, n in counts.items():
            self.ctx.counts[name] += n
        self.ctx.conn.commit()

    def read(self, meeting_id: int) -> bool:
        key = f"meeting/{meeting_id}"
        try:
            part = self.ctx.client.get(MEETING_URL.format(id=meeting_id))
        except Exception as e:  # one bad page must not stop the others
            self.ctx.errors.append({"ref": key, "error": f"{type(e).__name__}: {e}"})
            return False
        if part.status == 400:
            return False  # an id with no meeting page
        if part.status != 200:
            self.ctx.errors.append({"ref": key, "error": f"HTTP {part.status}"})
            return False
        raw_id = self.ctx.sink(RawObject(RawRef(SOURCE, key), (part_of("meeting", part),)))[
            "meeting"
        ]
        try:
            meeting = parse_meeting(part.body, meeting_id)
        except ShapeChanged as e:
            self.ctx.errors.append({"ref": key, "error": str(e)})
            return False
        self.commit(meeting, raw_id)
        return True


def step(ctx: RunContext, *, live: bool, force: bool = False) -> None:
    """Read the calendar and the meetings that need a new page. The caller's run is open."""
    work = Work(ctx, live=live, force=force)
    part = ctx.client.get(CALENDAR_URL)
    if part.status != 200:
        ctx.errors.append({"ref": "calendar", "error": f"HTTP {part.status}"})
        return
    ctx.sink(RawObject(RawRef(SOURCE, "calendar"), (part_of("calendar", part),)))
    try:
        found = parse_calendar(part.body)
    except ShapeChanged as e:
        ctx.errors.append({"ref": "calendar", "error": str(e)})
        return
    if _DAY.search(part.body.decode("utf-8", "replace")):
        last = _DAY.findall(part.body.decode("utf-8", "replace"))[-1]
        work.horizon = f"{last[2]}-{last[0]}-{last[1]}"
    feed: dict[int, str] = {}
    if live:
        try:
            rss = ctx.client.get(FEED_URL)
            if rss.status == 200:
                ctx.sink(RawObject(RawRef(SOURCE, "feed"), (part_of("feed", rss),)))
                feed = parse_feed(rss.body)
        except Exception as e:
            ctx.errors.append({"ref": "feed", "error": f"{type(e).__name__}: {e}"})
    wanted = {
        meeting_id
        for meeting_id in found
        if force
        or "cancel" in feed.get(meeting_id, "").lower()
        or work.calendar.get(str(meeting_id)) != found[meeting_id]
    }
    if not live:
        wanted = set(found)  # a first run reads the whole calendar as a silent backfill
    wanted |= {i for i in feed if i in found} if live else set()
    for i, meeting_id in enumerate(sorted(wanted)):
        if live and i >= DETAILS_PER_LIVE:
            break
        work.read(meeting_id)
    ctx.counts["hearings_seen"] += len(found)
    ctx.counts["hearings_read"] += len(wanted)
    work.calendar = {str(k): v for k, v in found.items()}
    if live and found:
        # A meeting still ahead that left the calendar was cancelled. Do not cancel a stored
        # meeting beyond the calendar's printed horizon: it simply is not listed yet.
        cur = ctx.conn.cursor()
        cur.execute(
            "select max(starts_at) from core.hearings where source_key like %s and starts_at > %s",
            (f"{PREFIX}%", ctx.now),
        )
        latest = cur.fetchone()[0]
        ctx.conn.commit()
        within = (
            latest is None
            or work.horizon is None
            or latest.date() <= date.fromisoformat(work.horizon)
        )
        if within:
            counts = cancel_missing_meetings(
                cur,
                prefix=PREFIX,
                present={f"{PREFIX}{i}" for i in found},
                now=ctx.now,
                timezone=TZ,
                source=SOURCE,
                raw_object_id=None,
                run_id=ctx.run_id,
                live=live,
            )
            for name, n in counts.items():
                ctx.counts[name] += n
            ctx.conn.commit()
    work.save()
