"""Nebraska committee hearings into core.hearings (K-515, decision 0565).

The Legislature's own hearing schedule is the source:
`nebraskalegislature.gov/calendar/hearings_range.php?start=YYYY-MM-DD&end=YYYY-MM-DD`. One
answer holds every hearing in the window, grouped under a date heading; each card prints the
committee, the room and time, and the documents heard, with each document linked as
`/bills/view_bill.php?DocumentID=...` (`LB77`, `LB467`). The site's robots.txt allows the page
and asks for a 3 second crawl delay.

* **Live** (`step`), called from the fast adapter's own run after its bills: one request for
  today through `LIVE_DAYS`, then a commit of every hearing the list holds. A hearing still
  ahead that leaves the list is marked cancelled by the shared helper. A past hearing keeps its
  row and its status: the source prints no "held".
* **Backfill** (`hearings_backfill`): one window at a time from January 2025, silent and
  resumable (decision 0565).

Nebraska is unicameral, so every hearing is the Legislature's (`ne-legislature`, rule 6).
Times are Central (rule 7). Every payload is stored raw before it is parsed (rule 3). A document
Kestrel does not hold keeps its printed identifier as a loose line. No individual's name is
stored from an agenda (rule 11).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.ne_legislature import parse as P
from kestrel_ingest.adapters.ne_legislature.parse import BASE, NE, SOURCE, TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext, part_of
from kestrel_ingest.pipeline.adapter import RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runner import RunResult

RANGE = f"{BASE}/calendar/hearings_range.php"
PREFIX = f"{SOURCE}:hearing:"
CENTRAL = ZoneInfo(TZ)
LIVE_DAYS = 2  # today and the two days after; a later hearing enters the window in time
WINDOW_DAYS = 7  # backfill window, small enough that one answer stays a few hundred KB

_DATE_HEADING = re.compile(
    r'<h2 class="text-center">\s*(?:(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)'
    r"\s+)?([A-Za-z]+)\s+(\d{1,2}),\s*(\d{4})\s*</h2>",
    re.I,
)
# A window with no hearings prints this notice in a card and has no date headings (K-563).
_NO_HEARINGS = "There are no hearings for the date range"
_CARD = re.compile(r'<div class="card mb-4">(.*?)</table>', re.S)
_COMMITTEE = re.compile(r'<div class="col-6">\s*(.*?)\s*</div>', re.S)
_SMALL = re.compile(r"<small>(.*?)</small>", re.S)
_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
_BILL = re.compile(r"view_bill\.php\?DocumentID=\d+[^>]*>\s*([^<]+)", re.I)
_DESCRIPTION = re.compile(r'<div class="col-md-8">(.*?)</div>', re.S)
_TIME = re.compile(r"(\d{1,2}):(\d{2})\s*([AP])M", re.I)
_CANCELLED = re.compile(r"\bcancell?ed\b", re.I)
_CHANGED = re.compile(r"\b(?:reschedul|postpon|revised|updated|changed)\w*", re.I)


class ShapeChanged(ValueError):
    """The hearing schedule changed shape: stop rather than write bad rows."""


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
    key: str
    chamber_id: str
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
        return str(P.legislature_of(self.starts_at.date()))

    @property
    def committee_code(self) -> None:
        return None


def range_url(start: date, end: date) -> str:
    return f"{RANGE}?start={start.isoformat()}&end={end.isoformat()}"


def _text(fragment: str | None) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment or "")).split())


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _bill(raw: str) -> Bill | None:
    try:
        document = P.document(raw)
    except ValueError:
        return None
    return Bill(document.bill_type, document.number, document.identifier)


def _items(card: str) -> tuple[Item, ...]:
    out: list[Item] = []
    seen: set[str] = set()
    for row in _ROW.finditer(card):
        if "<th" in row[1] or "d-none d-md-table-row" in row[0]:
            continue  # the table's column headings are not an agenda item
        found = _BILL.search(row[1])
        description = _DESCRIPTION.search(row[1])
        said = _text(description[1]) if description else ""
        if found:
            bill = _bill(found[1])
            if bill is None or bill.identifier in seen:
                continue
            seen.add(bill.identifier)
            out.append(Item(bill, "public_hearing", bill.identifier))
        elif said and said not in seen:
            seen.add(said)
            out.append(Item(None, "other", said))
    return tuple(out)


def _location_and_time(small: str) -> tuple[str | None, re.Match[str]]:
    said = _text(small)
    clock = _TIME.search(said)
    if clock is None:
        raise ShapeChanged(f"Nebraska hearing without a time: {said!r}")
    labelled = re.search(r"Location:\s*(.*?)(?:<br\s*/?>\s*Time:|$)", small, re.S | re.I)
    if labelled:
        location = _text(labelled[1]) or None
    else:
        before = said[: clock.start()].strip()
        location = before[:-1].strip() if before.endswith("-") else before
        location = location or None
    return location, clock


def _moment(day: date, clock: re.Match[str]) -> datetime:
    return datetime(
        day.year,
        day.month,
        day.day,
        int(clock[1]) % 12 + (12 if clock[3].upper() == "P" else 0),
        int(clock[2]),
        tzinfo=CENTRAL,
    )


def _meeting(day: date, card: str) -> Meeting | None:
    name = _COMMITTEE.search(card)
    small = _SMALL.search(card)
    if name is None or small is None:
        return None
    committee = _text(name[1])
    if not committee:
        return None
    location, clock = _location_and_time(small[1])
    moment = _moment(day, clock)
    text = _text(card)
    status = (
        "cancelled"
        if _CANCELLED.search(text)
        else "changed"
        if _CHANGED.search(text)
        else "scheduled"
    )
    return Meeting(
        key=f"{day:%Y%m%d}:{moment:%H%M}:{_slug(committee)}",
        chamber_id=P.CHAMBER,
        committee_name=committee,
        kind="committee",
        starts_at=moment,
        location=location,
        status=status,
        agenda_url=f"{BASE}/calendar/hearings.php?day={day.isoformat()}",
        title=f"{committee} hearing",
        items=_items(card),
    )


def parse(body: bytes) -> list[Meeting]:
    text = body.decode("utf-8", "replace")
    if "Hearing Schedule" not in text and "hearing-daterange-search" not in text:
        raise ShapeChanged("the Nebraska hearing schedule changed shape")
    if _NO_HEARINGS in text:
        return []
    headings = list(_DATE_HEADING.finditer(text))
    if not headings and 'class="card mb-4"' in text:
        raise ShapeChanged("the Nebraska hearing schedule lost its date headings")
    out: list[Meeting] = []
    for i, heading in enumerate(headings):
        try:
            day = date(
                int(heading[3]),
                datetime.strptime(heading[1][:3].title(), "%b").month,
                int(heading[2]),
            )
        except (ValueError, KeyError):
            continue
        end = headings[i + 1].start() if i + 1 < len(headings) else len(text)
        section = text[heading.end() : end]
        for card in _CARD.finditer(section):
            meeting = _meeting(day, card[1])
            if meeting is not None:
                out.append(meeting)
    return out


def _commit(ctx: RunContext, meeting: Meeting, raw_id: int, *, live: bool) -> None:
    from kestrel_ingest.adapters.ne_legislature.live import ensure_ne

    ensure_ne(ctx.conn, int(meeting.session_identifier))
    counts = commit_meeting(
        ctx.conn.cursor(),
        meeting,
        jurisdiction_id=NE,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_id,
        run_id=ctx.run_id,
        live=live and meeting.starts_at > ctx.now,
    )
    for name, n in counts.items():
        ctx.counts[name] += n
    ctx.conn.commit()


def _read(ctx: RunContext, start: date, end: date, *, live: bool) -> tuple[set[str], bool]:
    url = range_url(start, end)
    ref = f"hearings/{start.isoformat()}:{end.isoformat()}"
    try:
        part = ctx.client.get(url)
    except Exception as e:
        ctx.errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})
        return set(), False
    if part.status != 200:
        ctx.errors.append({"ref": ref, "error": f"HTTP {part.status}"})
        return set(), False
    raw_id = ctx.sink(RawObject(RawRef(SOURCE, ref), (part_of("list", part),)))["list"]
    try:
        meetings = parse(part.body)
    except ShapeChanged as e:
        ctx.errors.append({"ref": ref, "error": str(e)})
        return set(), False
    for meeting in meetings:
        _commit(ctx, meeting, raw_id, live=live)
    ctx.counts["hearings_seen"] += len(meetings)
    return {m.source_key for m in meetings}, True


def _cancel(ctx: RunContext, present: set[str]) -> None:
    counts = cancel_missing_meetings(
        ctx.conn.cursor(),
        prefix=PREFIX,
        present=present,
        now=ctx.now,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=None,
        run_id=ctx.run_id,
        live=True,
    )
    for name, n in counts.items():
        ctx.counts[name] += n
    ctx.conn.commit()


def step(ctx: RunContext, *, live: bool, days: int = LIVE_DAYS) -> None:
    """Read the hearing schedule for the live window. The caller's run is open."""
    start = ctx.today
    end = start + timedelta(days=days)
    present, ok = _read(ctx, start, end, live=live)
    if live and ok and present:
        _cancel(ctx, present)


def run_live(
    conn: Any,
    client: Any,
    store: Any,
    *,
    now: datetime | None = None,
    live: bool = True,
) -> RunResult:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    session = fast.in_session(conn, NE, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=f"{SOURCE}-hearings",
        jurisdiction_id=NE,
        kind="live" if live else "backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: step(ctx, live=live),
    )
