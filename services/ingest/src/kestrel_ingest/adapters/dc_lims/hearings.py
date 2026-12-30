"""DC Council hearings into core.hearings (K-516, decision 0566).

Decision 0045 found `lims.dccouncil.gov/robots.txt` disallowing every path for every agent, so
the Hearing Management System is off limits even though a key exists. The Council's own public
site, `dccouncil.gov`, is allowed by robots.txt and publishes the same hearing notices through
its WordPress events API:

    dccouncil.gov/wp-json/tribe/events/v1/events?start_date=...&end_date=...&per_page=50&page=1

Each event carries its id, title, start and end time in Eastern time, venue, description and
categories. The hearing categories are Public Hearing, Performance Oversight Hearing, Budget
Oversight Hearing and Roundtable. A title names the committee ("Performance Oversight Hearing:
Committee on Health", "Judiciary & Public Safety Public Hearing"); the description names the
legislation before it ("Bill 26-0065", "PR26-23", "Proposed Resolution 26-22"). Only those
measure numbers are stored; the rest of the description names witnesses and is never written
(rule 11).

* **Live** (`step`) reads today back two weeks and four months ahead, commits every hearing, and
  marks a future hearing that leaves the list cancelled. A past event is `held`.
* **Backfill** (`hearings_backfill`) reads one month at a time from January 2025, silently,
  resumably and idempotently.

The Council is the District's one chamber, `dc-council`; a meeting's session is the Council
period ("26" for 2025-2026). Times are Eastern (rule 7). Every payload is stored raw before it
is parsed (rule 3).
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.adapter import RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runner import RunResult

SOURCE = "dc-council"
JURISDICTION = "ocd-jurisdiction/country:us/district:dc/government"
TZ = "America/New_York"
BASE = "https://dccouncil.gov"
PREFIX = f"{SOURCE}:hearing:"
CHAMBER = "dc-council"
SINCE = date(2025, 1, 1)
EASTERN = ZoneInfo(TZ)
PER_PAGE = 50
LIVE_BEHIND = timedelta(days=14)
LIVE_AHEAD = timedelta(days=120)
HEARING_CATEGORIES = frozenset(
    {"public-hearing", "performance-oversight-hearing", "budget-oversight-hearing", "roundtable"}
)


class ShapeChanged(ValueError):
    """The events answer changed shape: log it and write nothing from it."""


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
    chamber_id: str | None
    committee_name: str | None
    kind: str
    starts_at: datetime
    location: str | None
    status: str
    agenda_url: str | None
    title: str
    items: tuple[Item, ...] = ()

    @property
    def source_key(self) -> str:
        return f"{PREFIX}{self.key}"

    @property
    def session_identifier(self) -> str:
        # Council Period 26 is 2025-2026, 27 is 2027-2028.
        year = self.starts_at.astimezone(EASTERN).year
        return str(26 + (year - 2025) // 2)

    @property
    def committee_code(self) -> None:
        return None


# --- parsing -----------------------------------------------------------------------------------

_CANCELLED = re.compile(r"\b(?:cancelled|canceled|postponed)\b", re.I)
_CHANGED = re.compile(
    r"\b(?:rescheduled|revised|new\s+date|new\s+time|time\s+change|date\s+change|"
    r"location\s+change)\b",
    re.I,
)
_PARENTHETICAL = re.compile(r"\s*\((?:cancelled|canceled|postponed|rescheduled)\)\s*$", re.I)
_PREFIX = re.compile(
    r"^(?:performance\s+oversight|budget\s+oversight|public|joint\s+public)?\s*"
    r"hearing\s*:\s*",
    re.I,
)
_EVENT_SUFFIX = re.compile(
    r"\s+(?:joint\s+)?(?:public\s+)?(?:performance\s+oversight\s+|budget\s+oversight\s+|"
    r"(?:annual\s+)?oversight\s+)?(?:hearing|roundtable)\s*$",
    re.I,
)
_COMMITTEE_ON = re.compile(r"^(?:the\s+)?committee\s+on\s+(?:the\s+)?", re.I)
_BILL_LONG = re.compile(r"\b(?:Bill|Bills)\s+(\d{2})-0*(\d+)\b", re.I)
_RESOLUTION = re.compile(r"\b(Proposed\s+)?Resolution\s+(\d{2})-0*(\d+)\b", re.I)
_COMPACT = re.compile(r"\b(PR|B|R|CA|CER|RC|CE|CBR)\s*(\d{2})-0*(\d+)\b", re.I)
_TAGS = re.compile(r"<[^>]+>")
_DESCRIPTION_COMMITTEE = re.compile(r"The\s+(.+?)\s+will\s+hold", re.I)


def _text(fragment: str | None) -> str:
    return " ".join(html.unescape(_TAGS.sub(" ", fragment or "")).split())


def _status(text: str, *, past: bool) -> str:
    if _CANCELLED.search(text):
        return "cancelled"
    if _CHANGED.search(text):
        return "changed"
    return "held" if past else "scheduled"


def _committee(title: str, description: str) -> str | None:
    text = _PARENTHETICAL.sub("", title).strip()
    text = _PREFIX.sub("", text)
    if ": " in text:
        before, after = text.split(": ", 1)
        if re.search(r"hearing|roundtable|oversight", before, re.I):
            text = after
    text = _COMMITTEE_ON.sub("", text)
    text = _EVENT_SUFFIX.sub("", text).strip(" -–—,:")
    if re.fullmatch(r"(?:dc\s+)?council|the\s+council", text, re.I):
        return "Committee of the Whole"
    if text:
        return text
    found = _DESCRIPTION_COMMITTEE.search(description)
    if found:
        name = _COMMITTEE_ON.sub("", found[1]).strip(" -–—,:")
        return "Committee of the Whole" if name.lower() in ("council", "the council") else name
    return None


def _items(description: str) -> tuple[Item, ...]:
    seen: set[tuple[str, int]] = set()
    out: list[Item] = []

    def add(bill_type: str, period: str, number: str) -> None:
        del period  # the Council period is the meeting's session, not part of the bill key
        base = int(number)
        key = (bill_type.upper(), base)
        if base < 1 or key in seen:
            return
        seen.add(key)
        identifier = f"{key[0]} {base}"
        out.append(Item(Bill(key[0], base, identifier), "public_hearing", identifier))

    for match in _COMPACT.finditer(description):
        add(match[1], match[2], match[3])
    for match in _BILL_LONG.finditer(description):
        add("B", match[1], match[2])
    for match in _RESOLUTION.finditer(description):
        add("PR" if match[1] else "R", match[2], match[3])
    return tuple(out)


def _moment(raw: str, zone: str) -> datetime:
    text = raw.strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        return parsed.replace(tzinfo=ZoneInfo(zone))
    raise ShapeChanged(f"not a date: {raw!r}")


def _meeting(event: dict[str, Any], as_of: datetime) -> Meeting | None:
    categories = {str(c.get("slug") or "") for c in event.get("categories") or []}
    if not categories & HEARING_CATEGORIES:
        return None
    title = html.unescape(str(event.get("title") or "")).strip()
    description = _text(str(event.get("description") or ""))
    zone = str(event.get("timezone") or TZ)
    try:
        start = _moment(str(event.get("start_date") or ""), zone)
    except (ShapeChanged, ValueError, KeyError):
        return None
    committee = _committee(title, description)
    venue = event.get("venue") or {}
    location = html.unescape(str(venue.get("venue") or "")).strip() or None
    kind = "joint_committee" if "joint" in f"{title} {committee or ''}".lower() else "committee"
    return Meeting(
        key=str(event.get("id") or ""),
        chamber_id=CHAMBER,
        committee_name=committee,
        kind=kind,
        starts_at=start,
        location=location,
        status=_status(f"{title} {description}", past=start < as_of),
        agenda_url=str(event.get("url") or "") or None,
        title=title or (committee + " hearing" if committee else "Council hearing"),
        items=_items(description),
    )


def parse_events(body: bytes, as_of: datetime) -> tuple[list[Meeting], int]:
    """The hearing events in one API page, and the answer's total page count."""
    try:
        data = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"not JSON: {e}") from e
    if not isinstance(data, dict) or "events" not in data:
        raise ShapeChanged("the DC Council events answer changed shape")
    out = [m for e in data.get("events") or [] if (m := _meeting(e, as_of)) is not None]
    pages = int(data.get("total_pages") or 1)
    return out, max(pages, 1)


def events_url(start: date, end: date, page: int = 1) -> str:
    return (
        f"{BASE}/wp-json/tribe/events/v1/events?start_date={start.isoformat()}"
        f"&end_date={end.isoformat()}&per_page={PER_PAGE}&page={page}"
    )


# --- committing --------------------------------------------------------------------------------


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def _commit(ctx: RunContext, meeting: Meeting, raw_id: int | None, *, live: bool) -> None:
    counts = commit_meeting(
        ctx.conn.cursor(),
        meeting,
        jurisdiction_id=JURISDICTION,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_id,
        run_id=ctx.run_id,
        live=live and meeting.starts_at > ctx.now,
    )
    for name, n in counts.items():
        ctx.counts[name] += n
    ctx.conn.commit()


def _read(
    ctx: RunContext, url: str, ref: str, *, pages: dict[str, str] | None = None
) -> tuple[bytes | None, int | None]:
    try:
        part = fast.get_part(ctx.client, "events", url)
    except Exception as e:
        ctx.errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})
        return None, None
    sha = _sha(part.body)
    if pages is not None and pages.get(url) == sha:
        return part.body, None
    if pages is not None:
        pages[url] = sha
    ids = ctx.sink(RawObject(RawRef(SOURCE, ref), (part,)))
    return part.body, ids["events"]


def _page(
    ctx: RunContext,
    start: date,
    end: date,
    page: int,
    *,
    pages: dict[str, str] | None,
    live: bool,
) -> tuple[list[Meeting], int]:
    url = events_url(start, end, page)
    body, raw_id = _read(
        ctx, url, f"events/{start.isoformat()}:{end.isoformat()}/{page}", pages=pages
    )
    if body is None:
        raise ShapeChanged(f"events page {page} could not be read")
    meetings, pages_total = parse_events(body, ctx.now)
    for meeting in meetings:
        _commit(ctx, meeting, raw_id, live=live)
    ctx.counts["pages"] += 1
    return meetings, pages_total


def step(
    ctx: RunContext,
    *,
    live: bool,
    sessions: dict[str, str] | None = None,
) -> set[str]:
    """Read the live window and return every hearing key it holds."""
    start = ctx.today - LIVE_BEHIND
    end = ctx.today + LIVE_AHEAD
    present: set[str] = set()
    complete = True
    page = 1
    total = 1
    while page <= total and page <= 40:
        try:
            meetings, total = _page(ctx, start, end, page, pages=sessions, live=live)
        except ShapeChanged as e:
            ctx.errors.append({"ref": f"events/{start}:{end}/{page}", "error": str(e)})
            complete = False
            break
        present |= {m.source_key for m in meetings}
        page += 1
    if page <= total:
        ctx.errors.append(
            {"ref": f"events/{start}:{end}", "error": f"more than 40 pages (total {total})"}
        )
        complete = False
    ctx.counts["meetings"] = len(present)
    if live and complete and present:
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
    return present


def run_live(
    conn: Any,
    client: Any,
    store: Any,
    *,
    now: datetime | None = None,
    idle_every: timedelta | None = None,
) -> RunResult | None:
    from kestrel_ingest.fast.registry import idle_every as registry_pace
    from kestrel_ingest.pipeline.adapter import Cursor
    from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, JURISDICTION).value
    session = fast.in_session(conn, JURISDICTION, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=False,
        checked_at=cursor.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every or registry_pace(SOURCE),
    ):
        return None
    kind: RunKind = "live" if cursor else "backfill"
    pages = {str(k): str(v) for k, v in (cursor.get("pages") or {}).items()}

    def work(ctx: RunContext) -> None:
        step(ctx, live=kind == "live", sessions=pages)
        save_cursor(
            ctx.conn,
            SOURCE,
            JURISDICTION,
            Cursor({"pages": pages, "checked_at": ctx.now.isoformat()}),
        )

    return fast.run_cycle(
        conn,
        client,
        store,
        source=SOURCE,
        jurisdiction_id=JURISDICTION,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )
