"""New Jersey committee meetings into core.hearings (K-511, decision 0561).

The Legislature's public schedule API, the one its own committee pages call:

    /api/schedules/house/A   and   /api/schedules/house/S

Each answer is the whole current Legislature's schedule: one row per meeting, hearing, joint
meeting, session or quorum, with the committee, date, start time, room, status and the text the
chair posted. That text is where the bills are named ("A4070 Quijano/Park/Greenwald ..."); the
public agenda endpoint answers only while a meeting is live, so the posted text is the record
Kestrel reads. A meeting still ahead that leaves the schedule is marked cancelled.

The API serves the current Legislature only (2026-2027 today). The 2025 Legislature's schedule
is not published through it, so the backfill starts at the current Legislature, which is the
earliest session the source still publishes (decision 0561 records this finding).

* **Live** (`step`) is a budgeted extra step of the fast adapter's run: two reads, then a
  commit only of the rows whose fields moved.
* **Backfill** (`hearings_backfill`) reads the same two lists as a silent backfill (rule 5),
  resumable chamber by chamber.

A committee may meet two or three times on one day (its budget hearings do), so a day's meetings
each have a key: `ABUB:2026-05-20`, then `ABUB:2026-05-20:2`, and so on (`keyed`, decision 0980).
The API labels every time '-05:00', in summer too, and prints the same wall time beside it
('Agenda_Time_Start' 14:00:00-05:00, 'AgendaTime' 2:00 PM, on October 22): the wall time is the
meeting's, and the label is ignored.

Times are Eastern (rule 7). Every payload is stored raw first (rule 3).
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.nj_njleg.parse import SOURCE, TZ
from kestrel_ingest.backfill.seed import BY_ABBR, ensure_state, jurisdiction_id
from kestrel_ingest.fast.live import RunContext, part_of
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

NJ = jurisdiction_id(BY_ABBR["nj"])

PREFIX = f"{SOURCE}:meeting:"
WWW = "https://www.njleg.state.nj.us"
SCHEDULES = f"{WWW}/api/schedules/house/{{house}}"
EASTERN = ZoneInfo(TZ)
CHAMBERS = {"A": "nj-lower", "S": "nj-upper"}
KINDS = {"M", "H", "J"}  # meeting, hearing, joint meeting (not a session or quorum)
MAX_A_DAY = 20  # meetings of one committee on one day; the most seen is 3
_BILL = re.compile(r"\b(A|S|AR|SR|AJR|SJR|ACR|SCR)\s?0*(\d{1,5})\b")
_CANCELLED = re.compile(r"\b(?:cancell?ed|postponed)\b", re.I)
_CHANGED = re.compile(r"\b(?:revised|updated|changed)\b", re.I)


class ShapeChanged(ValueError):
    """The schedule API changed shape: stop rather than write bad rows."""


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
    schedule_key: str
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
    agenda_type: str = ""  # M, H or J: orders two meetings at one time

    @property
    def source_key(self) -> str:
        return f"{PREFIX}{self.schedule_key}"

    @property
    def session_identifier(self) -> str:
        return nj_session(self.starts_at.year)

    @property
    def committee_source_key(self) -> str:
        return f"{SOURCE}/{self.committee_code}"


def schedules_url(house: str) -> str:
    return SCHEDULES.format(house=house)


def nj_session(year: int) -> str:
    """The Legislature's three-digit identifier: 2026-2027 is '222' (parse.session_years)."""
    return str(222 + (year - 2026) // 2)


def _text(said: Any) -> str:
    return " ".join(html.unescape(str(said or "")).split())


def _status(row: dict[str, Any]) -> str:
    said = f"{row.get('AgendaComment') or ''} {row.get('Code_Description') or ''}"
    if str(row.get("Agenda_Status") or "").upper() == "C" or _CANCELLED.search(said):
        return "cancelled"
    if _CHANGED.search(said):
        return "changed"
    return "scheduled"


def _when(row: dict[str, Any]) -> datetime:
    raw = row.get("Agenda_Time_Start") or row.get("Agenda_Date")
    try:
        moment = datetime.fromisoformat(str(raw))
    except (TypeError, ValueError) as e:
        raise ShapeChanged(f"meeting without a start time: {e}") from e
    # The offset is '-05:00' all year, which is wrong from March to November (decision 0980).
    return moment.replace(tzinfo=EASTERN)


def _bills(comment: str) -> tuple[Item, ...]:
    found = list(_BILL.finditer(comment))
    out: list[Item] = []
    seen: set[str] = set()
    for i, m in enumerate(found):
        btype, number = m[1].upper(), int(m[2])
        identifier = f"{btype} {number}"
        if identifier in seen:
            continue
        seen.add(identifier)
        end = found[i + 1].start() if i + 1 < len(found) else len(comment)
        description = comment[m.start() : end].strip(" ;,.*-")[:300]
        description = re.split(r"\bTestifiers?\b", description, flags=re.I)[0].strip() or identifier
        out.append(Item(Bill(btype, number, identifier), "public_hearing", description))
    return tuple(out)


def _meeting(row: dict[str, Any]) -> Meeting | None:
    if str(row.get("Agenda_Type") or "").upper() not in KINDS:
        return None  # a session, a quorum, or a caucus: not a committee meeting
    code = str(row.get("Committee_House") or "").strip().upper()
    if not code:
        return None
    try:
        parameter = str(row["Agenda_Date_Parameter"])
    except KeyError as e:
        raise ShapeChanged("meeting without an Agenda_Date_Parameter") from e
    chamber = CHAMBERS.get(code[:1])
    if chamber is None:
        return None
    name = _text(row.get("Code_Description")) or _text(row.get("House_Trans"))
    comment = _text(row.get("AgendaComment"))
    link = str(row.get("ScheduleLink") or "")
    return Meeting(
        schedule_key=f"{code}:{parameter[:10]}",
        chamber_id=chamber,
        committee_code=f"{chamber.split('-')[1]}-{code.lower()}",
        committee_name=name,
        kind="committee",
        starts_at=_when(row),
        location=_text(row.get("Agenda_Location")) or None,
        status=_status(row),
        agenda_url=f"{WWW}{link}" if link.startswith("/") else (link or None),
        title=f"{name} meeting",
        items=_bills(comment),
        agenda_type=str(row["Agenda_Type"]).upper(),
    )


def parse_schedules(body: bytes) -> list[Meeting]:
    try:
        data = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"schedule list is not JSON: {e}") from e
    rows = data[0] if isinstance(data, list) and data and isinstance(data[0], list) else None
    if rows is None:
        raise ShapeChanged("schedule answer without its first list")
    out: list[Meeting] = []
    for row in rows:
        if not isinstance(row, dict):
            raise ShapeChanged("schedule row is not an object")
        meeting = _meeting(row)
        if meeting is not None:
            out.append(meeting)
    return out


def _names(day: str) -> list[str]:
    """The keys one committee's meetings of one day may have."""
    return [day, *(f"{day}:{n}" for n in range(2, MAX_A_DAY + 1))]


def keyed(conn: Any, meetings: list[Meeting], seen: Iterable[str] = ()) -> list[Meeting]:
    """The same meetings, each with its own key. A committee's only meeting of a day has the day's
    key, whatever its time, so a new time is a change and not another meeting. When a day holds
    more, a meeting keeps the key stored for its start time (a hearing and a meeting at one time,
    in that order). One with a new time takes the first key of the day no other meeting holds, one
    not cancelled first, and then a new number. `seen` are the source keys already read: a day
    that once held more is matched too."""
    days: dict[str, list[Meeting]] = {}
    for meeting in meetings:
        days.setdefault(meeting.schedule_key, []).append(meeting)
    numbered = {k.removeprefix(PREFIX).rsplit(":", 1)[0] for k in seen if k.count(":") == 4}
    if any(len(held) > MAX_A_DAY for held in days.values()):
        raise ShapeChanged(f"a committee with over {MAX_A_DAY} meetings on one day")
    shared = {day for day, held in days.items() if len(held) > 1 or day in numbered}
    if not shared:
        return meetings
    stored: dict[str, list[tuple[str, datetime, str]]] = {day: [] for day in shared}
    cur = conn.cursor()
    cur.execute(
        "select source_key, starts_at, status from core.hearings where source_key = any(%s)",
        ([f"{PREFIX}{name}" for day in sorted(shared) for name in _names(day)],),
    )
    for source_key, starts_at, status in cur.fetchall():
        key = str(source_key).removeprefix(PREFIX)
        stored[":".join(key.split(":")[:2])].append((key, starts_at, str(status)))
    conn.commit()
    out: list[Meeting] = []
    for day, held in days.items():
        if day not in shared:
            out += held
            continue
        free = sorted(stored[day], key=lambda s: _names(day).index(s[0]))
        keys: dict[int, str] = {}
        order = sorted(range(len(held)), key=lambda i: (held[i].starts_at, held[i].agenda_type))
        for i in order:
            same = next((s for s in free if s[1] == held[i].starts_at), None)
            if same is not None:
                free.remove(same)
                keys[i] = same[0]
        taken = {s[0] for s in stored[day]}
        free.sort(key=lambda s: s[2] == "cancelled")
        fresh = (name for name in _names(day) if name not in taken)
        for i in order:
            if i not in keys:
                keys[i] = free.pop(0)[0] if free else next(fresh)
        out += [replace(m, schedule_key=keys[i]) for i, m in enumerate(held)]
    return out


def _digest(meeting: Meeting) -> str:
    body = "|".join(
        [
            meeting.schedule_key,
            meeting.starts_at.isoformat(),
            meeting.status,
            meeting.location or "",
            meeting.committee_code,
            ",".join(i.bill.identifier for i in meeting.items if i.bill),
        ]
    )
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def _get(ctx: RunContext, house: str) -> Any:
    url = schedules_url(house)
    try:
        part = ctx.client.get(url)
    except Exception as e:
        ctx.errors.append({"ref": f"schedules/{house}", "error": f"{type(e).__name__}: {e}"})
        return None
    if part.status != 200:
        ctx.errors.append({"ref": f"schedules/{house}", "error": f"HTTP {part.status}"})
        return None
    return part


def ensure_session(conn: Any, identifier: str) -> None:
    """New Jersey's Legislature row, written only when missing."""
    ensure_state(conn, "nj")
    start = 2026 + 2 * (int(identifier) - 222)
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'biennium', true) on conflict (jurisdiction_id, identifier)"
        " do nothing",
        (NJ, identifier, f"{start}-{start + 1} Legislature"),
    )
    conn.commit()


def _commit(ctx: RunContext, meeting: Meeting, raw_id: int, *, live: bool) -> None:
    ensure_session(ctx.conn, meeting.session_identifier)
    counts = commit_meeting(
        ctx.conn.cursor(),
        meeting,
        jurisdiction_id=NJ,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_id,
        run_id=ctx.run_id,
        live=live and meeting.starts_at > ctx.now,
    )
    for name, n in counts.items():
        ctx.counts[name] += n
    ctx.conn.commit()


def _read_house(
    ctx: RunContext, house: str, *, live: bool, force: bool
) -> tuple[set[str], date | None]:
    cursor_key = f"{SOURCE}:hearings"
    value = dict(load_cursor(ctx.conn, cursor_key, NJ).value)
    seen: dict[str, str] = dict(value.get("seen") or {})
    part = _get(ctx, house)
    if part is None:
        return set(), None
    raw_id = ctx.sink(
        RawObject(RawRef(SOURCE, f"schedules/{house}"), (part_of("schedules", part),))
    )["schedules"]
    try:
        meetings = keyed(ctx.conn, parse_schedules(part.body), seen)
    except ShapeChanged as e:
        ctx.errors.append({"ref": f"schedules/{house}", "error": str(e)})
        return set(), None
    present = {m.source_key for m in meetings}
    for meeting in meetings:
        digest = _digest(meeting)
        if not force and seen.get(meeting.source_key) == digest:
            continue
        _commit(ctx, meeting, raw_id, live=live)
        seen[meeting.source_key] = digest
    ctx.counts["hearings_seen"] += len(meetings)
    value["seen"] = seen
    value["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, cursor_key, NJ, Cursor(value))
    ctx.conn.commit()
    horizon = max((m.starts_at for m in meetings), default=None)
    return present, (horizon.date() if horizon else None)


def step(ctx: RunContext, *, live: bool, force: bool = False) -> None:
    """Read both chambers' schedules and commit the rows that changed. The run is open."""
    present: set[str] = set()
    horizon: date | None = None
    for house in ("A", "S"):
        found, end = _read_house(ctx, house, live=live, force=force)
        present |= found
        if end is not None and (horizon is None or end > horizon):
            horizon = end
    if live and present:
        cur = ctx.conn.cursor()
        cur.execute(
            "select max(starts_at) from core.hearings where source_key like %s and starts_at > %s",
            (f"{PREFIX}%", ctx.now),
        )
        latest = cur.fetchone()[0]
        ctx.conn.commit()
        if latest is None or horizon is None or latest.date() <= horizon:
            counts = cancel_missing_meetings(
                cur,
                prefix=PREFIX,
                present=present,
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
