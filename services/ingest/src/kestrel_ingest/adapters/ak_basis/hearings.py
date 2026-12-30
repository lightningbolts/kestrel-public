"""Alaska committee meetings from the BASIS public service API (K-514, decision 0564).

The API's `committees` section answers with every committee and, for the `Meetings` include, the
meetings in a date range (`Meetings;startdate=<day>;enddate=<day>;details`). `details` adds the
meeting's agenda slices, and a slice that names a measure carries its `BillRoot` ('HB  10'). This
is the Legislature's own keyless public service, the same API the bill adapter reads (K-136,
decision 0240), so no page is scraped for a schedule.

Each meeting has its day, start time in Juneau, committee, sponsor code, chamber, location,
status (`MeetingCanceled`, `MeetingPostponed`, or the notice text) and agenda URL. A joint
committee appears once for each chamber; the two are one meeting, keyed by committee and start
with a joint chamber. The agenda slices' prose can name staff and presenters, so only the
measures are kept (rule 11). A meeting whose minutes are posted is `held`.

The live step reads a window around today and cancels a future meeting that left the list. The
backfill reads one month at a time from January 2025, silently, and saves its cursor after each
month, so a stopped run resumes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.ak_basis import basis, parse
from kestrel_ingest.adapters.ak_basis.parse import AK, TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

SOURCE = parse.SOURCE
HEARINGS_SOURCE = f"{SOURCE}-hearings"
PREFIX = f"{SOURCE}:hearing:"
ZONE = ZoneInfo(TZ)
FLOOR = date(2025, 1, 1)
LOOKBACK = timedelta(days=14)  # a just-held or cancelled meeting stays readable a little longer
LOOKAHEAD = timedelta(days=120)  # the range the live step keeps current
BATCH = 6  # months a backfill run reads before it stops at its saved cursor

LOWER, UPPER = parse.LOWER, parse.UPPER
_CANCEL = re.compile(r"\bCANCEL(?:LED|ED)?\b|\bPOSTPONED\b|\bNO MEETING\b", re.I)
_CHANGED = re.compile(
    r"\bRESCHEDUL\w*\b|\bREVISED\b|\bCHANGED\b|\bDELAYED\b|\bLOCATION CHANGE\b|\bTIME CHANGE\b",
    re.I,
)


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
    day: date
    starts_at: datetime
    chamber_id: str | None
    committee_name: str
    sponsor: str
    location: str | None
    status: str
    agenda_url: str | None
    items: tuple[BillId, ...]
    key: str

    @property
    def source_key(self) -> str:
        return f"{PREFIX}{self.key}"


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


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _time(raw: str) -> time:
    parts = _text(raw).split(":")
    try:
        return time(int(parts[0]), int(parts[1]) if len(parts) > 1 else 0)
    except (ValueError, IndexError):
        return time(0, 0)


def _chamber(meeting: dict[str, Any]) -> str | None:
    if _text(meeting.get("SponsorType")).lower() == "joint committee":
        return None
    return {"H": LOWER, "S": UPPER}.get(_text(meeting.get("Chamber")).upper())


def _status(meeting: dict[str, Any]) -> str:
    change = _text(meeting.get("MeetingChangeText"))
    if meeting.get("MeetingCanceled") or meeting.get("MeetingPostponed") or _CANCEL.search(change):
        return "cancelled"
    if _CHANGED.search(change):
        return "changed"
    if meeting.get("HasMinutes"):
        return "held"
    return "scheduled"


def _bills(meeting: dict[str, Any]) -> tuple[BillId, ...]:
    out: list[BillId] = []
    seen: set[str] = set()
    for slice_ in meeting.get("MeetingSlices") or []:
        raw = _text(slice_.get("BillRoot"))
        if not raw:
            continue
        try:
            bill_type, number = parse.bill_parts(raw)
        except basis.ShapeChanged:
            continue
        bill = BillId(bill_type, number)
        if bill.identifier not in seen:
            seen.add(bill.identifier)
            out.append(bill)
    return tuple(out)


def _key(day: date, chamber_id: str | None, sponsor: str, at: time) -> str:
    place = "L" if chamber_id == LOWER else "U" if chamber_id == UPPER else "J"
    return f"{day.isoformat()}:{place}:{sponsor}:{at:%H:%M}"


def _merge(first: HearingRef, other: HearingRef) -> HearingRef:
    """Two rows of one joint meeting (House and Senate) become one, keeping the louder status
    and the fuller location and agenda link."""
    order = {"cancelled": 3, "changed": 2, "held": 1, "scheduled": 0}
    status = first.status if order[first.status] >= order[other.status] else other.status
    return HearingRef(
        day=first.day,
        starts_at=first.starts_at,
        chamber_id=first.chamber_id,
        committee_name=first.committee_name or other.committee_name,
        sponsor=first.sponsor or other.sponsor,
        location=first.location or other.location,
        status=status,
        agenda_url=first.agenda_url or other.agenda_url,
        items=tuple(dict.fromkeys((*first.items, *other.items))),
        key=first.key,
    )


def parse_meetings(body: bytes) -> list[HearingRef]:
    """Every meeting of a `committees` payload with `Meetings;details`."""
    data = basis.decode(body)
    committees = data.get("Committees")
    if committees is None:
        return []
    if not isinstance(committees, list):
        raise basis.ShapeChanged("Committees is not a list")
    found: dict[str, HearingRef] = {}
    for committee in committees:
        if not isinstance(committee, dict):
            raise basis.ShapeChanged("a committee is not an object")
        for meeting in committee.get("Meetings") or []:
            if not isinstance(meeting, dict) or not meeting.get("MeetingDate"):
                raise basis.ShapeChanged("a meeting has no MeetingDate")
            day = date.fromisoformat(str(meeting["MeetingDate"]))
            at = _time(str(meeting.get("MeetingTime") or ""))
            chamber = _chamber(meeting)
            sponsor = _text(meeting.get("MeetingSponsor"))
            name = _text(meeting.get("MeetingTitle")) or sponsor
            key = _key(day, chamber, sponsor, at)
            ref = HearingRef(
                day=day,
                starts_at=datetime.combine(day, at, ZONE),
                chamber_id=chamber,
                committee_name=name,
                sponsor=sponsor,
                location=_text(meeting.get("Location")) or None,
                status=_status(meeting),
                agenda_url=_text(meeting.get("Url")) or None,
                items=_bills(meeting),
                key=key,
            )
            found[key] = _merge(found[key], ref) if key in found else ref
    return sorted(found.values(), key=lambda r: (r.starts_at, r.key))


def _meeting(ref: HearingRef) -> Meeting:
    return Meeting(
        source_key=ref.source_key,
        session_identifier=str(parse.legislature(ref.day)),
        chamber_id=ref.chamber_id,
        committee_code=None,
        committee_name=ref.committee_name,
        kind="joint_committee" if ref.chamber_id is None else "committee",
        starts_at=ref.starts_at,
        location=ref.location,
        status=ref.status,
        agenda_url=ref.agenda_url,
        title=ref.committee_name,
        items=tuple(
            Item(bill=b, item_kind="public_hearing", description=b.identifier) for b in ref.items
        ),
    )


def meetings_query(start: date, end: date) -> tuple[str, ...]:
    return (f"Meetings;startdate={start.isoformat()};enddate={end.isoformat()};details",)


def _read(ctx: RunContext, state: dict[str, Any], start: date, end: date) -> list[HearingRef]:
    """One date range from the API, stored raw when its bytes are new (rule 4)."""
    query = meetings_query(start, end)
    url = basis.section_url("committees", parse.legislature(start))
    part = basis.request(ctx.client, f"meetings/{start}", url, query)
    sha = part.sha256.hex()
    name = f"{start.isoformat()}_{end.isoformat()}"
    if state["raw"].get(name) != sha:
        ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"meetings/{name}"), (part,)))
        state["raw"][name] = sha
    return parse_meetings(part.body)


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


def _state(value: dict[str, Any]) -> dict[str, Any]:
    return {
        "raw": dict(value.get("raw") or {}),
        "months": value.get("months"),
        "index": int(value.get("index") or 0),
        "checked_at": value.get("checked_at"),
    }


def run_live(ctx: RunContext, state: dict[str, Any]) -> None:
    live = ctx.kind == "live"
    start = ctx.today - LOOKBACK
    end = ctx.today + LOOKAHEAD
    try:
        found = _read(ctx, state, start, end)
    except (basis.BasisError, basis.ShapeChanged, fast.FetchFailed) as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": "hearings", "error": f"{type(e).__name__}: {e}"})
        return
    for ref in found:
        counts = commit_meeting(
            ctx.conn.cursor(),
            _meeting(ref),
            jurisdiction_id=AK,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=None,
            run_id=ctx.run_id,
            live=live,
        )
        for name, n in counts.items():
            ctx.counts[name] += n
        ctx.conn.commit()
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
        for name, n in counts.items():
            ctx.counts[name] += n
    ctx.conn.commit()
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, AK, Cursor(state))


def run_backfill(ctx: RunContext, state: dict[str, Any]) -> None:
    last = ctx.today + LOOKAHEAD
    if state["months"] is None:
        state["months"] = _months(FLOOR, last)
        state["index"] = 0
        save_cursor(ctx.conn, HEARINGS_SOURCE, AK, Cursor(state))
    months: list[str] = list(state["months"])
    read = 0
    while state["index"] < len(months) and read < BATCH:
        month = months[state["index"]]
        start = date.fromisoformat(f"{month}-01")
        end = min(_month_end(month), last)
        try:
            found = _read(ctx, state, start, end)
        except (basis.BasisError, basis.ShapeChanged, fast.FetchFailed) as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": f"hearings/{month}", "error": f"{type(e).__name__}: {e}"})
        else:
            for ref in found:
                counts = commit_meeting(
                    ctx.conn.cursor(),
                    _meeting(ref),
                    jurisdiction_id=AK,
                    timezone=TZ,
                    source=SOURCE,
                    raw_object_id=None,
                    run_id=ctx.run_id,
                    live=False,
                )
                for name, n in counts.items():
                    ctx.counts[name] += n
                ctx.conn.commit()
            read += 1
        state["index"] += 1
        save_cursor(ctx.conn, HEARINGS_SOURCE, AK, Cursor(state))
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, AK, Cursor(state))


def run_cycle(
    conn: Any,
    client: Any,
    store: Any,
    *,
    kind: RunKind,
    now: datetime,
    today: date,
) -> Any:
    state = _state(load_cursor(conn, HEARINGS_SOURCE, AK).value)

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
        jurisdiction_id=AK,
        kind=kind,
        now=now,
        today=today,
        session=kind == "live",
        work=work,
    )


def run_hearings_live(conn: Any, client: Any, store: Any, *, now: datetime | None = None) -> Any:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, HEARINGS_SOURCE, AK).value
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=cursor.get("months") is not None
        and int(cursor.get("index") or 0) < len(cursor.get("months") or []),
        checked_at=cursor.get("checked_at"),
        session=fast.in_session(conn, AK, today),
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
