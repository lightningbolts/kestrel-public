"""Indiana committee meetings from the IGA API (K-547, decision 0597).

`GET /{session}/meetings` lists a session's committee meetings: the date, start and end time,
room, a `cancelled` flag ("True"/"False"), and the committee with its chamber ("House", "Senate",
or blank for an interim or joint body). `GET {link}` gives one meeting: the same fields, an
optional `customstart` ("Upon Adjournment of Session") and the agenda. An agenda item names a
bill by `bill.billName` ("SB0011") or carries a topic only.

Every call needs the legislature-issued key (decisions 0045, 0076) and travels through
`endpoints.IgaHttp`, which keeps it in a header, never in a URL. A missing key skips Indiana, as
the bill runner does. Meetings are written through `pipeline.commit.commit_meeting`: the
committee is linked by name (or kept once under the source's key when no roster row fits), never
written here (AGENTS.md rule 2, `tests/test_single_writer.py`).

The live step reads the current session's list and the details of meetings from seven days back
to thirty days ahead, plus any link not stored yet. The backfill command reads the 2025 and 2026
sessions and any later stored session, silently and resumably. The first live step is a backfill
(no cursor), so a first sight of history never alerts (rule 5, decision 0563 point 2).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.in_iga import endpoints
from kestrel_ingest.adapters.in_iga.parse import (
    IN,
    LOWER,
    SOURCE,
    TZ,
    UPPER,
    ShapeChanged,
    clean,
    loads,
    session_year,
    split_name,
)
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

HEARINGS_SOURCE = f"{SOURCE}-hearings"
PREFIX = f"{SOURCE}:meeting:"
JOINT = "in-joint"
ZONE = ZoneInfo(TZ)
LIVE_BACK_DAYS = 7
LIVE_AHEAD_DAYS = 30
BATCH = 20  # details one backfill run reads before it saves its cursor
BACKFILL_FIRST = 2025
BACKFILL_SESSIONS = ("2025", "2026")
_CLOCK = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$")
_YEAR = re.compile(r"^\d{4}$")


@dataclass(frozen=True)
class BillRef:
    """The bill identity `commit_meeting` joins on (rule 6): Indiana's type and base number."""

    bill_type: str
    base_number: int

    @property
    def identifier(self) -> str:
        return f"{self.bill_type} {self.base_number}"


@dataclass(frozen=True)
class Item:
    bill: BillRef | None
    item_kind: str
    description: str
    removed: bool = False


@dataclass(frozen=True)
class Meeting:
    source_key: str
    session_identifier: str
    chamber_id: str | None
    committee_name: str | None
    kind: str
    starts_at: datetime
    location: str | None
    status: str
    agenda_url: str | None
    title: str
    items: tuple[Item, ...]
    committee_code: str | None = None


@dataclass(frozen=True)
class HearingRef:
    """One row of a session's meeting list. The list is authoritative for the committee,
    chamber, room and cancellation; the detail page gives the date when it prints one, the start
    time and the agenda."""

    source_key: str
    meeting_id: str
    session_identifier: str
    link: str
    day: date
    cancelled: bool
    location: str | None
    committee_name: str | None
    chamber_id: str | None
    start_text: str | None = None


def _chamber(value: Any) -> str:
    """The source's chamber word as the chart's id. Blank is an interim or joint body."""
    name = clean(value).lower()
    if name == "house":
        return LOWER
    if name == "senate":
        return UPPER
    return JOINT


def _true(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return clean(value).lower() in {"true", "1", "yes"}


def _clock(value: Any) -> time | None:
    text = clean(value)
    m = _CLOCK.match(text)
    if m is None:
        return None
    hour, minute, second = int(m[1]), int(m[2]), int(m[3] or 0)
    if hour > 23 or minute > 59 or second > 59:
        return None
    return time(hour, minute, second)


def _day(value: Any, fallback: date) -> date:
    text = clean(value)[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return fallback


def _meeting_id(link: str) -> str:
    return link.rstrip("/").rsplit("/", 1)[-1]


def parse_meetings(body: bytes, session: str) -> list[HearingRef]:
    """One session's meeting list. Every row the parser reads is checked: a missing field is a
    `ShapeChanged`, not a wrong hearing."""
    data = loads(body)
    if not isinstance(data, dict):
        raise ShapeChanged("the meetings listing is not an object")
    if "items" not in data and isinstance(data.get("meetings"), dict):
        # A session with no meetings yet wraps one blank row in `meetings` (K-564).
        data = data["meetings"]
    items = data.get("items")
    if not isinstance(items, list):
        raise ShapeChanged("the meetings listing has no items")
    out: list[HearingRef] = []
    for item in items:
        if not isinstance(item, dict):
            raise ShapeChanged("a meeting is not an object")
        link = str(item.get("link") or "").strip()
        if not link:
            continue
        raw_day = str(item.get("meetingdate") or "")[:10]
        try:
            day = date.fromisoformat(raw_day)
        except ValueError:
            raise ShapeChanged(f"meeting {link}: no meetingdate") from None
        committee = item.get("committee")
        if not isinstance(committee, dict):
            committee = {}
        name = clean(committee.get("name")) or None
        out.append(
            HearingRef(
                source_key=f"{PREFIX}{_meeting_id(link)}",
                meeting_id=_meeting_id(link),
                session_identifier=session,
                link=link,
                day=day,
                cancelled=_true(item.get("cancelled")),
                location=clean(item.get("location")) or None,
                committee_name=name,
                chamber_id=_chamber(committee.get("chamber")),
                start_text=clean(item.get("starttime")) or None,
            )
        )
    return out


def _items(detail: dict[str, Any]) -> tuple[Item, ...]:
    agenda = detail.get("agenda")
    if agenda is None:
        return ()
    if not isinstance(agenda, list):
        raise ShapeChanged("the meeting agenda is not a list")
    out: list[Item] = []
    seen: set[tuple[str, int]] = set()
    for entry in agenda:
        if not isinstance(entry, dict):
            raise ShapeChanged("an agenda item is not an object")
        bill = entry.get("bill")
        if isinstance(bill, dict) and bill.get("billName"):
            raw = str(bill["billName"])
            try:
                bill_type, number = split_name(raw)
            except ShapeChanged:
                description = clean(entry.get("description") or entry.get("notes") or raw)
                if description:
                    out.append(Item(None, "other", description))
                continue
            if (bill_type, number) in seen:
                continue
            seen.add((bill_type, number))
            description = clean(
                entry.get("description")
                or entry.get("notes")
                or bill.get("shortDescription")
                or bill.get("title")
                or f"{bill_type} {number}"
            )
            out.append(Item(BillRef(bill_type, number), "public_hearing", description))
            continue
        description = clean(entry.get("description") or entry.get("topic") or entry.get("notes"))
        if description:
            out.append(Item(None, "other", description))
    return tuple(out)


def meeting(ref: HearingRef, body: bytes, *, now: datetime) -> Meeting:
    """One meeting detail, merged with the list row: the list decides the committee, chamber,
    room and cancellation; the detail gives the date when it prints one, the start time, custom
    start and agenda."""
    detail = loads(body)
    if not isinstance(detail, dict):
        raise ShapeChanged(f"meeting {ref.meeting_id} is not an object")
    day = _day(detail.get("meetingdate"), ref.day)
    clock = _clock(detail.get("starttime"))
    custom = clean(detail.get("customstart"))
    if not custom and clock is None:
        custom = ref.start_text or ""
    starts_at = datetime.combine(day, clock or time(0, 0), ZONE)
    location = clean(detail.get("location")) or ref.location
    if clock is None and custom and (not location or custom not in location):
        location = f"{location} ({custom})" if location else custom
    committee = ref.committee_name
    if not committee:
        found = detail.get("committee")
        committee = clean(found.get("name")) if isinstance(found, dict) else None
        committee = committee or None
    found = detail.get("committee")
    chamber = ref.chamber_id or _chamber(found.get("chamber") if isinstance(found, dict) else "")
    cancelled = ref.cancelled or _true(detail.get("cancelled"))
    status = "cancelled" if cancelled else ("held" if starts_at < now else "scheduled")
    return Meeting(
        source_key=ref.source_key,
        session_identifier=ref.session_identifier,
        chamber_id=chamber,
        committee_name=committee,
        kind="joint_committee" if chamber == JOINT else "committee",
        starts_at=starts_at,
        location=location,
        status=status,
        agenda_url=endpoints.absolute(ref.link),
        title=committee or "Committee meeting",
        items=_items(detail),
    )


def commit(
    cur: Any, meeting: Meeting, raw_object_id: int | None, run_id: int, live: bool
) -> dict[str, int]:
    return commit_meeting(
        cur,
        meeting,
        jurisdiction_id=IN,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_object_id,
        run_id=run_id,
        live=live,
    )


# --- state ---------------------------------------------------------------------------------------


def _state(value: dict[str, Any]) -> dict[str, Any]:
    return {
        "list": value.get("list"),
        "files": dict(value.get("files") or {}),
        "sessions": [str(s) for s in (value.get("sessions") or [])],
        "at": int(value.get("at") or 0),
        "refs": list(value.get("refs") or []),
        "index": int(value.get("index") or 0),
        "checked_at": value.get("checked_at"),
    }


def _ref_dict(ref: HearingRef) -> dict[str, Any]:
    return {
        "key": ref.source_key,
        "meeting": ref.meeting_id,
        "session": ref.session_identifier,
        "link": ref.link,
        "day": ref.day.isoformat(),
        "cancelled": ref.cancelled,
        "location": ref.location,
        "committee": ref.committee_name,
        "chamber": ref.chamber_id,
        "start": ref.start_text,
    }


def _ref(value: dict[str, Any]) -> HearingRef:
    return HearingRef(
        source_key=str(value["key"]),
        meeting_id=str(value["meeting"]),
        session_identifier=str(value["session"]),
        link=str(value["link"]),
        day=date.fromisoformat(str(value["day"])),
        cancelled=bool(value.get("cancelled")),
        location=value.get("location"),
        committee_name=value.get("committee"),
        chamber_id=value.get("chamber"),
        start_text=value.get("start"),
    )


def _ensure_session(conn: Any, session: str) -> None:
    """Indiana, its chambers and the session row, as the bill runner writes them (idempotent)."""
    from kestrel_ingest.adapters.in_iga.live import ensure_in

    ensure_in(conn, session)


def _stored(conn: Any) -> set[str]:
    cur = conn.cursor()
    cur.execute("select source_key from core.hearings where source_key like %s", (f"{PREFIX}%",))
    found = {str(row[0]) for row in cur.fetchall()}
    conn.commit()
    return found


def _exists(conn: Any, source_key: str) -> bool:
    cur = conn.cursor()
    cur.execute("select 1 from core.hearings where source_key = %s", (source_key,))
    found = cur.fetchone() is not None
    conn.commit()
    return found


def _backfill_sessions(conn: Any) -> list[str]:
    """The two recorded sessions and any later session the database holds."""
    cur = conn.cursor()
    cur.execute("select identifier from core.sessions where jurisdiction_id = %s", (IN,))
    stored = {str(row[0]) for row in cur.fetchall()}
    conn.commit()
    sessions = {s for s in stored if _YEAR.match(s) and int(s) >= BACKFILL_FIRST} | set(
        BACKFILL_SESSIONS
    )
    return sorted(sessions)


# --- reading -------------------------------------------------------------------------------------


def _read_one(
    ctx: RunContext, ref: HearingRef, live: bool, previous: str | None
) -> tuple[bool, str | None]:
    """Read one meeting detail, store it raw when it changed (rule 4), and commit it. A meeting
    that has already started is history: its row is written, but it tells no bill (rule 5)."""
    try:
        part = fast.get_part(ctx.client, "meeting", endpoints.absolute(ref.link))
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": ref.source_key, "error": str(e)})
        return False, previous
    stamp = part.sha256.hex()
    if previous == stamp:
        return True, previous
    ids = ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"meeting/{ref.meeting_id}"), (part,)))
    try:
        found = meeting(ref, part.body, now=ctx.now)
        notify = live and found.starts_at >= ctx.now
        for name, n in commit(ctx.conn.cursor(), found, ids["meeting"], ctx.run_id, notify).items():
            ctx.counts[name] += n
        ctx.conn.commit()
    except Exception as e:  # noqa: BLE001 - one bad meeting is a partial run
        ctx.conn.rollback()
        ctx.errors.append({"ref": ref.source_key, "error": f"{type(e).__name__}: {e}"})
        return False, previous
    return True, stamp


def run_live(ctx: RunContext, *, today: date) -> None:
    """The current session's list, and the detail of every meeting in the window or not yet
    stored. A meeting still ahead that leaves the list is cancelled."""
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, IN).value)
    live = ctx.kind == "live"
    session = session_year(today)
    _ensure_session(ctx.conn, session)
    try:
        part = fast.get_part(ctx.client, "meetings", endpoints.meetings(session))
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": f"hearings/meetings/{session}", "error": str(e)})
        return
    sha = part.sha256.hex()
    if state["list"] != sha:
        ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"meetings/{session}"), (part,)))
        state["list"] = sha
    refs = parse_meetings(part.body, session)
    keys = {ref.source_key for ref in refs}
    state["files"] = {k: v for k, v in state["files"].items() if k in keys}
    stored = _stored(ctx.conn)
    first = today - timedelta(days=LIVE_BACK_DAYS)
    last = today + timedelta(days=LIVE_AHEAD_DAYS)
    for ref in refs:
        if not (first <= ref.day <= last) and ref.source_key in stored:
            continue
        ok, stamp = _read_one(ctx, ref, live, state["files"].get(ref.source_key))
        if ok:
            state["files"][ref.source_key] = stamp
            ctx.counts["hearings_read"] += 1
    if refs:
        present = set(keys)
        # Another session's still-upcoming meeting is not on this list: keep it out of the
        # comparison, so the current session's list never cancels it.
        cur = ctx.conn.cursor()
        cur.execute(
            "select h.source_key from core.hearings h"
            " join core.sessions s on s.id = h.session_id"
            " where h.jurisdiction_id = %s and h.starts_at > %s"
            " and s.identifier <> %s and h.source_key like %s",
            (IN, ctx.now, session, f"{PREFIX}%"),
        )
        present |= {str(row[0]) for row in cur.fetchall()}
        ctx.conn.commit()
        counts = cancel_missing_meetings(
            ctx.conn.cursor(),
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
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, IN, Cursor(state))


def run_backfill(ctx: RunContext, *, today: date) -> None:
    """Every meeting of the 2025 and 2026 sessions and any later stored session, oldest session
    first, one session's list at a time. No events and no deliveries (rule 5); the cursor holds
    the session, the list and the position in it, so a stopped run resumes."""
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, IN).value)
    if not state["sessions"]:
        state["sessions"] = _backfill_sessions(ctx.conn)
        state["at"] = 0
        state["refs"] = []
        state["index"] = 0
        save_cursor(ctx.conn, HEARINGS_SOURCE, IN, Cursor(state))
    while state["at"] < len(state["sessions"]):
        session = state["sessions"][state["at"]]
        _ensure_session(ctx.conn, session)
        if not state["refs"] and state["index"] == 0:
            try:
                part = fast.get_part(ctx.client, "meetings", endpoints.meetings(session))
            except fast.FetchFailed as e:
                ctx.conn.rollback()
                ctx.errors.append({"ref": f"hearings/meetings/{session}", "error": str(e)})
                state["at"] += 1
                save_cursor(ctx.conn, HEARINGS_SOURCE, IN, Cursor(state))
                continue
            ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"meetings/{session}"), (part,)))
            state["refs"] = [_ref_dict(ref) for ref in parse_meetings(part.body, session)]
            state["index"] = 0
            save_cursor(ctx.conn, HEARINGS_SOURCE, IN, Cursor(state))
        worked = 0
        while state["index"] < len(state["refs"]) and worked < BATCH:
            ref = _ref(state["refs"][state["index"]])
            if not _exists(ctx.conn, ref.source_key):
                ok, _ = _read_one(ctx, ref, False, None)
                if not ok:
                    state["checked_at"] = ctx.now.isoformat()
                    save_cursor(ctx.conn, HEARINGS_SOURCE, IN, Cursor(state))
                    return
                ctx.counts["hearings_read"] += 1
                worked += 1
            state["index"] += 1
            save_cursor(ctx.conn, HEARINGS_SOURCE, IN, Cursor(state))
        if worked >= BATCH:
            state["checked_at"] = ctx.now.isoformat()
            save_cursor(ctx.conn, HEARINGS_SOURCE, IN, Cursor(state))
            return
        if state["index"] >= len(state["refs"]):
            state["at"] += 1
            state["refs"] = []
            state["index"] = 0
            save_cursor(ctx.conn, HEARINGS_SOURCE, IN, Cursor(state))
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, IN, Cursor(state))


# --- runs ----------------------------------------------------------------------------------------


def run_cycle(
    conn: Any,
    client: Any,
    store: Any,
    *,
    kind: RunKind,
    now: datetime,
    today: date,
) -> Any:
    def work(ctx: RunContext) -> None:
        if kind == "backfill":
            run_backfill(ctx, today=today)
        else:
            run_live(ctx, today=today)

    return fast.run_cycle(
        conn,
        client,
        store,
        source=HEARINGS_SOURCE,
        jurisdiction_id=IN,
        kind=kind,
        now=now,
        today=today,
        session=kind == "live",
        work=work,
    )


def run_hearings_live(conn: Any, client: Any, store: Any, *, now: datetime | None = None) -> Any:
    """The meeting step inside the Indiana live run (no cron line of its own). The first start
    with no cursor is a silent backfill of the current session."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, HEARINGS_SOURCE, IN).value
    session = fast.in_session(conn, IN, today)
    checked = str(cursor["checked_at"]) if cursor.get("checked_at") else None
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=False,
        checked_at=checked,
        session=session,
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
