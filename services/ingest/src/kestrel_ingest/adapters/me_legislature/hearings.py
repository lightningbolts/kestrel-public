"""Maine committee hearings and work sessions from the Legislature's calendar service (K-514,
decision 0564).

The Calendar SPA (`legislature.maine.gov/Calendar/`) reads a keyless Breeze/OData service at
`/backend/breeze/data`. `getCalendarEventsRawByDayLocation` takes `startDate`, `endDate` and
`OnlyPHWS=true` and returns the public hearings and work sessions of a date range: id, type
(`PH` or `WS`), start and end time, room, host committee and whether it was cancelled or
postponed.
`getCalendarEventsBills?startDate=<day>&endDate=<day>` returns each event's measures as LD
numbers and paper numbers. The contact name the service also sends is a person, so it is never
stored (rule 11).

A joint hearing appears once per participating committee under one event id; the host committee
names the meeting. The live step reads two weeks behind and four months ahead and cancels a future
meeting that leaves that list. The backfill walks one month at a time from January 2025, saving
its cursor. A past meeting is `held`; a cancelled or postponed one is `cancelled`.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.me_legislature.parse import ME, SOURCE, TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.openstates.numbering import year_key_session
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

BASE = "https://legislature.maine.gov/backend/breeze/data"
HEARINGS_SOURCE = f"{SOURCE}-hearings"
PREFIX = f"{SOURCE}:hearing:"
ZONE = ZoneInfo(TZ)
FLOOR = date(2025, 1, 1)
LOOKBACK = timedelta(days=14)
LOOKAHEAD = timedelta(days=120)
BATCH = 6  # months a backfill run reads before it saves and stops


class ShapeChanged(Exception):
    """A payload that does not look as recorded: stop rather than write bad rows."""


@dataclass(frozen=True)
class BillId:
    bill_type: str
    number: int

    @property
    def identifier(self) -> str:
        return f"{self.bill_type} {self.number}"

    @property
    def base_number(self) -> int:
        return self.number


@dataclass(frozen=True)
class Item:
    bill: BillId
    item_kind: str
    description: str
    removed: bool = False


@dataclass(frozen=True)
class HearingRef:
    event_id: int
    day: date
    starts_at: datetime
    ends_at: datetime | None
    chamber_id: str | None
    committee_name: str
    location: str | None
    status: str
    event_type: str
    items: tuple[BillId, ...]

    @property
    def source_key(self) -> str:
        return f"{PREFIX}{self.event_id}"


@dataclass(frozen=True)
class Meeting:
    source_key: str
    session_identifier: str
    chamber_id: str | None
    committee_code: str | None
    committee_name: str
    kind: str
    starts_at: datetime
    location: str | None
    status: str
    agenda_url: str | None
    title: str
    items: tuple[Item, ...]


def events_url(start: date, end: date) -> str:
    query = urlencode(
        {"startDate": start.isoformat(), "endDate": end.isoformat(), "OnlyPHWS": "true"}
    )
    return f"{BASE}/getCalendarEventsRawByDayLocation?{query}"


def bills_url(start: date, end: date) -> str:
    query = urlencode({"startDate": start.isoformat(), "endDate": end.isoformat()})
    return f"{BASE}/getCalendarEventsBills?{query}"


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _when(raw: str) -> datetime:
    return datetime.fromisoformat(raw.replace(".000", "")).replace(tzinfo=ZONE)


def parse_events(body: bytes) -> list[HearingRef]:
    """The events of a calendar answer, one per event id."""
    try:
        rows = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"not JSON: {e}") from e
    if not isinstance(rows, list):
        raise ShapeChanged("the calendar is not a list")
    found: dict[int, HearingRef] = {}
    for row in rows:
        if not isinstance(row, dict) or "Id" not in row or "FromDateTime" not in row:
            raise ShapeChanged("an event has no Id or FromDateTime")
        event_id = int(row["Id"])
        starts_at = _when(str(row["FromDateTime"]))
        ends_at = _when(str(row["ToDateTime"])) if row.get("ToDateTime") else None
        committee = _text(row.get("Host")) or _text(row.get("CommitteeName"))
        if not committee:
            continue
        if event_id in found:
            continue  # a joint meeting's other committee row
        found[event_id] = HearingRef(
            event_id=event_id,
            day=starts_at.date(),
            starts_at=starts_at,
            ends_at=ends_at,
            chamber_id=None,  # the service names no chamber; Maine's committees are joint
            committee_name=committee,
            location=_text(row.get("Location")) or None,
            status="cancelled" if row.get("Cancelled") or row.get("Postponed") else "scheduled",
            event_type=_text(row.get("EventType")),
            items=(),
        )
    return sorted(found.values(), key=lambda r: (r.starts_at, r.event_id))


def parse_bills(body: bytes) -> dict[int, tuple[BillId, ...]]:
    """Each event id's LD measures (an appointment with no LD is not a bill)."""
    try:
        rows = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"not JSON: {e}") from e
    if not isinstance(rows, list):
        raise ShapeChanged("the bill list is not a list")
    found: dict[int, list[BillId]] = {}
    for row in rows:
        if not isinstance(row, dict) or "EventId" not in row:
            raise ShapeChanged("a calendar bill has no EventId")
        ld = int(row.get("LD") or 0)
        if ld <= 0:
            continue
        found.setdefault(int(row["EventId"]), []).append(BillId("LD", ld))
    return {key: tuple(value) for key, value in found.items()}


def _legislature(day: date) -> str:
    try:
        return year_key_session("me", day.year, "LD")
    except (KeyError, ValueError):
        return str(132 + (day.year - 2025) // 2)


def _meeting(ref: HearingRef, today: date) -> Meeting:
    status = (
        "cancelled" if ref.status == "cancelled" else ("held" if ref.day < today else "scheduled")
    )
    return Meeting(
        source_key=ref.source_key,
        session_identifier=_legislature(ref.day),
        chamber_id=None,
        committee_code=None,
        committee_name=ref.committee_name,
        kind="committee",
        starts_at=ref.starts_at,
        location=ref.location,
        status=status,
        agenda_url=None,
        title=ref.committee_name,
        items=tuple(
            Item(
                bill=b,
                item_kind="public_hearing" if ref.event_type == "PH" else "work_session",
                description=b.identifier,
            )
            for b in ref.items
        ),
    )


def _state(value: dict[str, Any]) -> dict[str, Any]:
    return {
        "raw": dict(value.get("raw") or {}),
        "months": value.get("months"),
        "index": int(value.get("index") or 0),
        "checked_at": value.get("checked_at"),
    }


def _store(ctx: RunContext, state: dict[str, Any], name: str, url: str, part: Any) -> None:
    digest = hashlib.sha1(url.encode()).hexdigest()[:12]
    if state["raw"].get(url) != part.sha256.hex():
        ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"{name}/{digest}"), (part,)))
        state["raw"][url] = part.sha256.hex()


def _read(ctx: RunContext, state: dict[str, Any], start: date, end: date) -> list[HearingRef]:
    events_part = fast.get_part(ctx.client, "events", events_url(start, end))
    _store(ctx, state, f"events/{start.isoformat()}", events_url(start, end), events_part)
    bills_part = fast.get_part(ctx.client, "bills", bills_url(start, end))
    _store(ctx, state, f"bills/{start.isoformat()}", bills_url(start, end), bills_part)
    bills = parse_bills(bills_part.body)
    return [
        replace(ref, items=bills.get(ref.event_id, ())) for ref in parse_events(events_part.body)
    ]


def _commit(ctx: RunContext, refs: list[HearingRef], *, live: bool) -> None:
    for ref in refs:
        counts = commit_meeting(
            ctx.conn.cursor(),
            _meeting(ref, ctx.today),
            jurisdiction_id=ME,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=None,
            run_id=ctx.run_id,
            live=live,
        )
        for key, n in counts.items():
            ctx.counts[key] += n
        ctx.conn.commit()


def run_live(ctx: RunContext, state: dict[str, Any]) -> None:
    live = ctx.kind == "live"
    start, end = ctx.today - LOOKBACK, ctx.today + LOOKAHEAD
    try:
        found = _read(ctx, state, start, end)
    except (ShapeChanged, fast.FetchFailed) as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": "hearings", "error": f"{type(e).__name__}: {e}"})
        return
    _commit(ctx, found, live=live)
    if live:
        counts = cancel_missing_meetings(
            ctx.conn.cursor(),
            prefix=PREFIX,
            present={ref.source_key for ref in found},
            now=ctx.now,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=None,
            run_id=ctx.run_id,
            live=True,
        )
        for key, n in counts.items():
            ctx.counts[key] += n
    ctx.conn.commit()
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, ME, Cursor(state))


def _month_end(month: str) -> date:
    year, number = (int(x) for x in month.split("-"))
    return date(year + (number // 12), number % 12 + 1, 1) - timedelta(days=1)


def _months(first: date, last: date) -> list[str]:
    months: list[str] = []
    year, month = first.year, first.month
    while date(year, month, 1) <= last:
        months.append(f"{year:04d}-{month:02d}")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return months


def run_backfill(ctx: RunContext, state: dict[str, Any]) -> None:
    if state["months"] is None:
        state["months"] = _months(FLOOR, ctx.today)
        state["index"] = 0
        save_cursor(ctx.conn, HEARINGS_SOURCE, ME, Cursor(state))
    months: list[str] = list(state["months"])
    read = 0
    while state["index"] < len(months) and read < BATCH:
        month = months[state["index"]]
        start = date.fromisoformat(f"{month}-01")
        end = min(_month_end(month), ctx.today)
        try:
            found = _read(ctx, state, start, end)
        except (ShapeChanged, fast.FetchFailed) as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": f"hearings/{month}", "error": f"{type(e).__name__}: {e}"})
        else:
            _commit(ctx, found, live=False)
        state["index"] += 1
        read += 1
        save_cursor(ctx.conn, HEARINGS_SOURCE, ME, Cursor(state))
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, ME, Cursor(state))


def run_cycle(
    conn: Any,
    client: Any,
    store: Any,
    *,
    kind: RunKind,
    now: datetime,
    today: date,
) -> Any:
    state = _state(load_cursor(conn, HEARINGS_SOURCE, ME).value)

    def work(ctx: RunContext) -> None:
        if kind == "backfill":
            run_backfill(ctx, state)
        else:
            run_live(ctx, state)

    return fast.run_cycle(
        conn,
        client,
        store,
        source=HEARINGS_SOURCE,
        jurisdiction_id=ME,
        kind=kind,
        now=now,
        today=today,
        session=kind == "live",
        work=work,
    )


def run_hearings_live(conn: Any, client: Any, store: Any, *, now: datetime | None = None) -> Any:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, HEARINGS_SOURCE, ME).value
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=bool(
            cursor.get("months") is not None
            and int(cursor.get("index") or 0) < len(cursor.get("months") or [])
        ),
        checked_at=cursor.get("checked_at"),
        session=fast.in_session(conn, ME, today),
        now=now,
        idle_every=idle_every(SOURCE),
    ):
        return None
    kind: RunKind = "live" if cursor else "backfill"
    return run_cycle(conn, client, store, kind=kind, now=now, today=today)


def run_hearings_backfill(
    conn: Any, client: Any, store: Any, *, now: datetime | None = None
) -> Any:
    now = now or datetime.now(UTC)
    today = now.astimezone(ZONE).date()
    return run_cycle(conn, client, store, kind="backfill", now=now, today=today)
