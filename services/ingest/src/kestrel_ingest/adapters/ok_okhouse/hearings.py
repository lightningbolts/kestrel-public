"""Oklahoma House committee meetings into core.hearings (K-513, decision 0563).

The House's own calendar API is the source: `www.okhouse.gov/api/events` answers a POST of
`start`, `end`, `sort`, `offset` and `limit` with every committee meeting in the window. Each
event carries its committee, start time in UTC, room, `isCancelled`, an agenda whose item text
names the measures, and the meeting-notice link. The page's own JavaScript reads the same
service; it needs no key. The service answers a plain-text body, not JSON content type; a JSON
content type is a server error, so the adapter posts the body as `text/plain` (the new site's
`Content-Type` bug, recorded in decision 0563).

The Senate's schedule (`oksenate.gov`) is behind a Sucuri JavaScript challenge that refuses a
non-browser client, so only the House's meetings are read. That finding is recorded in decision
0563 rather than worked around.

* **Live** (`step`): today back one day through 30 days ahead, at most every `HEARING_EVERY`
  minutes. A meeting still ahead that leaves the list is marked cancelled by the shared helper.
  A past meeting keeps its row.
* **Backfill** (`hearings_backfill`): one month at a time from January 2025, silent and
  resumable (rule 5).

Times are Central (rule 7). Every payload is stored raw before it is parsed (rule 3). A measure
Kestrel does not hold keeps its printed identifier as a loose line (rule 6). No individual's name
is stored from an agenda (rule 11).
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.ok_okhouse.parse import SOURCE, TZ
from kestrel_ingest.backfill.seed import BY_ABBR, ensure_state, jurisdiction_id
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext, part_of
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

OK = jurisdiction_id(BY_ABBR["ok"])
API = "https://www.okhouse.gov/api/events"
PREFIX = f"{SOURCE}:hearing:"
CENTRAL = ZoneInfo(TZ)
PAGE = 500
LIVE_DAYS = 30
LIVE_BACK = 1
HEARING_EVERY = timedelta(minutes=15)
HEARING_KEY = f"{SOURCE}:hearings"
CHAMBER = "ok-lower"

_BILL = re.compile(r"\b(HJR|SJR|HCR|SCR|HB|SB|HR|SR)\s*0*(\d{1,5})\b", re.I)
_CHANGED = re.compile(r"\brevis(?:ed|ion)\b", re.I)


class ShapeChanged(ValueError):
    """The API answered in a shape this parser does not know."""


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
    session: str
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
        return self.session

    @property
    def committee_code(self) -> None:
        return None


def session_identifier(day: date) -> str:
    start = day.year if day.year % 2 else day.year - 1
    return f"{start}-{start + 1}"


def _text(fragment: Any) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(fragment or ""))).split())


def _moment(value: Any) -> datetime:
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError) as e:
        raise ShapeChanged(f"event without a start: {e}") from e
    return stamp.astimezone(CENTRAL)


def _bills(fragment: str) -> list[Bill]:
    out: list[Bill] = []
    seen: set[str] = set()
    for found in _BILL.finditer(fragment):
        bill_type = found[1].upper()
        identifier = f"{bill_type} {int(found[2])}"
        if identifier in seen:
            continue
        seen.add(identifier)
        out.append(Bill(bill_type, int(found[2]), identifier))
    return out


def parse(body: bytes) -> list[Meeting]:
    try:
        data = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"events are not JSON: {e}") from e
    events = data.get("events") if isinstance(data, dict) else None
    rows = events.get("data") if isinstance(events, dict) else None
    if not isinstance(rows, list):
        raise ShapeChanged("events answer without data")
    out: list[Meeting] = []
    for event in rows:
        if not isinstance(event, dict):
            raise ShapeChanged("an event is not an object")
        attrs = event.get("attributes") or {}
        committee = (attrs.get("committee") or {}).get("data") or {}
        name = _text(committee.get("attributes", {}).get("name"))
        if not name:
            continue  # no committee to link the meeting to
        starts = _moment(attrs.get("startDatetime"))
        agenda = attrs.get("agenda") or []
        said = " ".join(_text(item.get("info")) for item in agenda if isinstance(item, dict))
        cancelled = bool(attrs.get("isCancelled"))
        changed = not cancelled and bool(_CHANGED.search(said))
        key = _text(attrs.get("customId")) or f"event-{event.get('id')}"
        links = attrs.get("links") or []
        agenda_url = next(
            (
                _text(link.get("route"))
                for link in links
                if isinstance(link, dict) and "notice" in _text(link.get("label")).lower()
            ),
            None,
        )
        bills: list[Bill] = []
        for bill in _bills(said):
            if all(b.identifier != bill.identifier for b in bills):
                bills.append(bill)
        out.append(
            Meeting(
                key=key,
                session=session_identifier(starts.date()),
                chamber_id=CHAMBER,
                committee_name=name,
                kind="committee",
                starts_at=starts,
                location=_text(attrs.get("location")) or None,
                status="cancelled" if cancelled else ("changed" if changed else "scheduled"),
                agenda_url=agenda_url,
                title=f"{name} meeting",
                items=tuple(Item(bill, "public_hearing", bill.identifier) for bill in bills),
            )
        )
    return out


def ensure_session(conn: Any, identifier: str) -> None:
    ensure_state(conn, "ok")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'biennium', true) on conflict (jurisdiction_id, identifier)"
        " do nothing",
        (OK, identifier, f"{identifier} Legislature"),
    )
    conn.commit()


def _query(start: date, end: date, offset: int) -> dict[str, Any]:
    return {
        "start": datetime.combine(start - timedelta(days=1), time(0), UTC).isoformat(),
        "end": datetime.combine(end + timedelta(days=2), time(0), UTC).isoformat(),
        "sort": ["startDatetime:asc"],
        "offset": offset,
        "limit": PAGE,
        "committees": [],
        "categories": [],
        "search": "",
    }


def _page(
    ctx: RunContext, start: date, end: date, offset: int
) -> tuple[list[dict[str, Any]], bool]:
    ref = f"events/{start.isoformat()}:{end.isoformat()}/{offset}"
    try:
        resp = ctx.client.post(API, json.dumps(_query(start, end, offset)).encode(), "text/plain")
    except Exception as e:
        ctx.errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})
        return [], False
    if resp.status != 200:
        ctx.errors.append({"ref": ref, "error": f"HTTP {resp.status}"})
        return [], False
    ctx.sink(RawObject(RawRef(SOURCE, ref), (part_of("events", resp),)))
    try:
        data = json.loads(resp.body)
        rows = data["events"]["data"]
        total = int(data["events"]["meta"]["pagination"]["total"])
    except (ValueError, KeyError, TypeError) as e:
        ctx.errors.append({"ref": ref, "error": f"events changed shape: {e}"})
        return [], False
    if not isinstance(rows, list):
        ctx.errors.append({"ref": ref, "error": "events data is not a list"})
        return [], False
    ctx.counts["hearings_pages"] += 1
    ctx.counts["hearings_rows"] += len(rows)
    return rows, offset + len(rows) < total


def _read(ctx: RunContext, start: date, end: date, *, live: bool) -> tuple[list[Meeting], bool]:
    rows: list[dict[str, Any]] = []
    offset = 0
    complete = True
    while True:
        page, more = _page(ctx, start, end, offset)
        rows.extend(page)
        if not page or not more:
            break
        offset += len(page)
        if offset > 5000:  # a month of House meetings is far below this
            complete = False
            break
    try:
        meetings = parse(json.dumps({"events": {"data": rows}}).encode())
    except ShapeChanged as e:
        ctx.errors.append({"ref": "events", "error": str(e)})
        return [], False
    for meeting in meetings:
        ensure_session(ctx.conn, meeting.session)
        counts = commit_meeting(
            ctx.conn.cursor(),
            meeting,
            jurisdiction_id=OK,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=None,
            run_id=ctx.run_id,
            live=live and meeting.starts_at > ctx.now,
        )
        for name, n in counts.items():
            ctx.counts[name] += n
        ctx.conn.commit()
    ctx.counts["hearings_seen"] += len(meetings)
    return meetings, complete


def step(ctx: RunContext, *, live: bool, force: bool = False) -> None:
    """Read the House's upcoming meetings (or one backfill window). The caller's run is open."""
    if not force:
        value = dict(load_cursor(ctx.conn, HEARING_KEY, OK).value)
        checked = value.get("checked_at")
        if checked and ctx.now - datetime.fromisoformat(checked) < HEARING_EVERY:
            ctx.counts["hearings_not_due"] += 1
            return
    start = ctx.today - timedelta(days=LIVE_BACK)
    end = ctx.today + timedelta(days=LIVE_DAYS)
    present, complete = _read(ctx, start, end, live=live)
    if live and complete and present:
        counts = cancel_missing_meetings(
            ctx.conn.cursor(),
            prefix=PREFIX,
            present={m.source_key for m in present},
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
    value = {"checked_at": ctx.now.isoformat()}
    save_cursor(ctx.conn, HEARING_KEY, OK, Cursor(value))
    ctx.conn.commit()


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
    session = fast.in_session(conn, OK, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=f"{SOURCE}-hearings",
        jurisdiction_id=OK,
        kind="live" if live else "backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: step(ctx, live=live),
    )
