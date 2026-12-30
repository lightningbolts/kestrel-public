"""Virginia committee meetings into core.hearings (K-511, decision 0561).

The Division of Legislative Automated Systems publishes the General Assembly's meeting schedule
through the public LIS API the site itself calls:

* `Schedule/api/GetScheduleListAsync?startDate=<date>&endDate=<date>` lists every committee
  meeting and docket, with its owner, committee number, date, time, room, cancellation and
  comments. The `WebAPIKey` is the public constant in `lis.virginia.gov`'s JavaScript, not a
  secret (decision 0149 section 1 rule 9: an undocumented legislature API).
* `Calendar/api/GetDocketsByIdAsync?docketId=<id>` gives one docket's categories and bills.

A **Committee** row is a meeting; a **Docket** row is the same kind of meeting with an agenda, so
the docket's bills become the hearing's items. Both carry the committee and the printed time.

* **Live** (`step`) is a budgeted extra step of the fast adapter's run: a 62-day window, then one
  docket read for each meeting whose schedule version moved. A meeting still ahead that leaves
  the window is marked cancelled. A past meeting keeps its row.
* **Backfill** (`hearings_backfill`) reads the same API in weekly windows from January 2025, as a
  silent backfill (rule 5), resumable through its cursor.

The API is undocumented and its shape can change without notice, so every payload is checked and
a bad one raises `ShapeChanged` rather than writing bad rows. Every payload is stored raw first
(rule 3). Times are Eastern (rule 7).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.va_lis.parse import API, SOURCE, TZ, VA, session_identifier
from kestrel_ingest.fast.live import RunContext, part_of
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

PREFIX = f"{SOURCE}:schedule:"
SCHEDULES = f"{API}/Schedule/api/GetScheduleListAsync"
DOCKETS = f"{API}/Calendar/api/GetDocketsByIdAsync"
# The public site's own key, in `/static/js/main.*.chunk.js`. It is not a secret.
WEBAPIKEY = "FCE351B6-9BD8-46E0-B18F-5572F4CCA5B9"
HEADERS = {"WebAPIKey": WEBAPIKEY, "content-type": "application/json; charset=utf-8"}
EASTERN = ZoneInfo(TZ)
WINDOW = timedelta(days=61)

CHAMBER = {"H": "va-lower", "S": "va-upper"}
_BILL = re.compile(r"^(HB|SB|HJ|SJ|HR|SR)\s?(\d+)$", re.I)
_DOCKET_ID = re.compile(r"/dockets/(\d+)")
_HREF = re.compile(r'href=["\']([^"\']+)["\']', re.I)
_CLOCK = re.compile(r"(\d{1,2}):(\d{2})\s*([AP])\.?M", re.I)
_HOUR = re.compile(r"\b(\d{1,2})\s*([AP])\.?M\b", re.I)
_CANCELLED = re.compile(r"\b(?:cancell?ed|postponed)\b", re.I)
_CHANGED = re.compile(r"\b(?:updated?|revised|rescheduled|has been added)\b", re.I)


class ShapeChanged(ValueError):
    """The LIS API no longer has the fields this adapter reads."""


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
    schedule_id: int
    version: int
    chamber_id: str | None
    committee_code: str
    committee_name: str
    kind: str
    starts_at: datetime
    location: str | None
    status: str
    agenda_url: str | None
    title: str
    items: tuple[Item, ...]
    session: str | None = None

    @property
    def source_key(self) -> str:
        return f"{PREFIX}{self.schedule_id}"

    @property
    def session_identifier(self) -> str:
        return self.session or str(self.starts_at.year)

    @property
    def committee_source_key(self) -> str:
        return f"{SOURCE}/{self.committee_code}"


def schedules_url(start: date, end: date) -> str:
    return f"{SCHEDULES}?startDate={start.isoformat()}&endDate={end.isoformat()}"


def dockets_url(docket_id: int) -> str:
    return f"{DOCKETS}?docketId={docket_id}"


def _plain(text: str | None) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", text or "").split())


def _clock(said: str | None) -> time | None:
    text = said or ""
    m = _CLOCK.search(text)
    if m:
        hour = int(m[1]) % 12 + (12 if m[3].upper() == "P" else 0)
        return time(hour, int(m[2]))
    m = _HOUR.search(text)
    if m and ("AM" in text.upper() or "PM" in text.upper()):
        hour = int(m[1]) % 12 + (12 if m[2].upper() == "P" else 0)
        return time(hour)
    return None


def _status(row: dict[str, Any]) -> str:
    said = f"{row.get('Description') or ''} {row.get('Comments') or ''}"
    if row.get("IsCancelled") or _CANCELLED.search(said):
        return "cancelled"
    if _CHANGED.search(said):
        return "changed"
    return "scheduled"


def _chamber(row: dict[str, Any]) -> tuple[str | None, str]:
    number = (row.get("CommitteeNumber") or "").strip()
    if number[:1].upper() in CHAMBER:
        return CHAMBER[number[:1].upper()], number.lower()
    owner = (row.get("OwnerName") or "").strip()
    if owner.lower().startswith("house"):
        return "va-lower", re.sub(r"[^a-z0-9]+", "-", owner.lower())
    if owner.lower().startswith("senate"):
        return "va-upper", re.sub(r"[^a-z0-9]+", "-", owner.lower())
    return None, re.sub(r"[^a-z0-9]+", "-", (number or owner).lower()).strip("-")


def _meeting(row: dict[str, Any]) -> Meeting | None:
    try:
        moment = datetime.fromisoformat(str(row["ScheduleDate"]))
        schedule_id = int(row["ScheduleID"])
    except (KeyError, TypeError, ValueError) as e:
        raise ShapeChanged(f"schedule without an id or date: {e}") from e
    at = _clock(row.get("ScheduleTime"))
    if at is None:
        at = moment.time() if moment.time() != time(12, 0) else time(0)
    chamber, code = _chamber(row)
    owner = " ".join((row.get("OwnerName") or "Committee").split())
    url = row.get("LinkURL")
    agenda = None
    if row.get("ScheduleType") == "Docket" and url:
        agenda = "https://" + str(url).lstrip("/")
    else:
        found = _HREF.search(row.get("Description") or "")
        agenda = found[1] if found else None
    items: list[Item] = []
    if row.get("ScheduleType") != "Docket":  # a docket's bills come from its own read
        said = f"{_plain(row.get('Description'))} {_plain(row.get('Comments'))}"
        for m in _BILL.finditer(said):
            bill = Bill(m[1].upper(), int(m[2]), f"{m[1].upper()} {int(m[2])}")
            items.append(Item(bill, "public_hearing", bill.identifier))
    return Meeting(
        schedule_id=schedule_id,
        version=int(row.get("VersionSequence") or 0),
        chamber_id=chamber,
        committee_code=code or f"schedule-{schedule_id}",
        committee_name=owner,
        kind="committee",
        starts_at=datetime.combine(moment.date(), at, EASTERN),
        location=_plain(row.get("RoomDescription")) or None,
        status=_status(row),
        agenda_url=agenda,
        title=f"{owner} meeting",
        items=tuple(items),
    )


def parse_schedules(body: bytes) -> tuple[list[Meeting], dict[str, int]]:
    try:
        data = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"schedule list is not JSON: {e}") from e
    rows = data.get("Schedules") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise ShapeChanged("schedule list without a Schedules list")
    out: list[Meeting] = []
    dockets: dict[str, int] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ShapeChanged("schedule row is not an object")
        if row.get("ScheduleType") not in ("Committee", "Docket"):
            continue
        if row.get("IsPublic") is False:
            continue
        meeting = _meeting(row)
        if meeting is None:
            continue
        if row.get("ScheduleType") == "Docket":
            found = _DOCKET_ID.search(str(row.get("LinkURL") or ""))
            if found:
                dockets[meeting.source_key] = int(found[1])
        out.append(meeting)
    return out, dockets


def parse_docket(body: bytes, meeting: Meeting) -> Meeting:
    try:
        data = json.loads(body)
        docket = data["Dockets"][0]
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise ShapeChanged(f"docket response changed shape: {e}") from e
    session = _session(docket.get("SessionCode"), meeting.starts_at.date())
    items: list[Item] = []
    seen: set[str] = set()
    for category in docket.get("DocketCategories") or ():
        for item in category.get("DocketItems") or ():
            if item.get("IsActive") is False:
                continue
            found = _BILL.match(str(item.get("LegislationNumber") or "").strip())
            if not found:
                continue
            bill = Bill(found[1].upper(), int(found[2]), f"{found[1].upper()} {int(found[2])}")
            if bill.identifier in seen:
                continue
            seen.add(bill.identifier)
            description = _plain(item.get("LegislationDescription")) or bill.identifier
            items.append(Item(bill, "public_hearing", description))
    chamber = CHAMBER.get(str(docket.get("ChamberCode") or "").upper())
    name = " ".join((docket.get("CommitteeName") or meeting.committee_name).split())
    return replace(
        meeting,
        chamber_id=chamber or meeting.chamber_id,
        committee_name=name,
        items=tuple(items),
        session=session,
    )


def _session(code: Any, day: date) -> str:
    try:
        return session_identifier(str(code))
    except (ValueError, TypeError):
        return str(day.year)


def _digest(meeting: Meeting) -> str:
    body = "|".join(
        [
            str(meeting.schedule_id),
            str(meeting.version),
            meeting.starts_at.isoformat(),
            meeting.status,
            meeting.location or "",
            meeting.committee_code,
        ]
    )
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def _get(ctx: RunContext, url: str, key: str) -> Any:
    try:
        part = ctx.client.get(url, headers=HEADERS)
    except TypeError:  # a test client that takes no headers
        part = ctx.client.get(url)
    except Exception as e:
        ctx.errors.append({"ref": key, "error": f"{type(e).__name__}: {e}"})
        return None
    if part.status != 200:
        ctx.errors.append({"ref": key, "error": f"HTTP {part.status}"})
        return None
    return part


def _commit(ctx: RunContext, meeting: Meeting, raw_id: int, *, live: bool) -> None:
    from kestrel_ingest.adapters.va_lis.live import ensure_session

    ensure_session(ctx.conn, f"{meeting.starts_at.year}1")
    counts = commit_meeting(
        ctx.conn.cursor(),
        meeting,
        jurisdiction_id=VA,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_id,
        run_id=ctx.run_id,
        live=live and meeting.starts_at > ctx.now,
    )
    for name, n in counts.items():
        ctx.counts[name] += n
    ctx.conn.commit()


def step(
    ctx: RunContext,
    *,
    live: bool,
    force: bool = False,
    start: date | None = None,
    end: date | None = None,
) -> None:
    """Read the schedule window and the dockets whose version moved. The run is open."""
    from kestrel_ingest.fast import live as fast

    cursor_key = f"{SOURCE}:hearings"
    value = dict(load_cursor(ctx.conn, cursor_key, VA).value)
    seen: dict[str, str] = dict(value.get("seen") or {})
    today = fast.local_today(ctx.now, TZ)
    start = start or (today - timedelta(days=1))
    end = end or (today + WINDOW)
    url = schedules_url(start, end)
    part = _get(ctx, url, "schedules")
    if part is None:
        return
    raw_id = ctx.sink(RawObject(RawRef(SOURCE, "schedules/window"), (part_of("schedules", part),)))[
        "schedules"
    ]
    try:
        meetings, dockets = parse_schedules(part.body)
    except ShapeChanged as e:
        ctx.errors.append({"ref": "schedules", "error": str(e)})
        return
    present = {m.source_key for m in meetings}
    for meeting in meetings:
        digest = _digest(meeting)
        if not force and seen.get(meeting.source_key) == digest:
            continue
        docket_id = dockets.get(meeting.source_key)
        if docket_id is not None:
            docket = _get(ctx, dockets_url(docket_id), f"docket/{docket_id}")
            if docket is None:
                continue  # keep the stored agenda until the docket can be read
            docket_raw = ctx.sink(
                RawObject(
                    RawRef(SOURCE, f"docket/{docket_id}"),
                    (part_of("docket", docket),),
                )
            )["docket"]
            try:
                meeting = parse_docket(docket.body, meeting)
            except ShapeChanged as e:
                ctx.errors.append({"ref": f"docket/{docket_id}", "error": str(e)})
                continue
            _commit(ctx, meeting, docket_raw, live=live)
        else:
            _commit(ctx, meeting, raw_id, live=live)
        seen[meeting.source_key] = digest
    ctx.counts["hearings_seen"] += len(meetings)
    if live and meetings:
        cur = ctx.conn.cursor()
        cur.execute(
            "select max(starts_at) from core.hearings where source_key like %s and starts_at > %s",
            (f"{PREFIX}%", ctx.now),
        )
        latest = cur.fetchone()[0]
        ctx.conn.commit()
        if latest is None or latest.date() <= end:
            counts = cancel_missing_meetings(
                cur,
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
    save_cursor(ctx.conn, cursor_key, VA, Cursor(value))
    ctx.conn.commit()
