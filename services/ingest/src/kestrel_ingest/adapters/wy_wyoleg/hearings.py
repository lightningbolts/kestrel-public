"""Wyoming committee meetings into core.hearings (K-515, decision 0565).

The Legislature's own calendar API is the source: `api.wyoleg.gov/v2/Calendar/Events/YYYYMMDD`
returns every calendar event around that date. Committee meetings (`meetingKind` 2) carry the
committee, the local start, the room, a `revised` flag, and the measures on the agenda in
`sessionMeetingBills` (`HB0008`). The API is the keyless service wyoleg.gov's own calendar page
calls.

* **Live** (`step`), called from the fast adapter's own run after its bills: one request for
  today; every committee meeting in the answer is committed. A meeting still ahead that leaves
  the answer is marked cancelled by the shared helper. A past meeting keeps its row.
* **Backfill** (`hearings_backfill`): one month at a time from January 2025, silent and
  resumable (decision 0565).

Times are Mountain (rule 7). Every payload is stored raw before it is parsed (rule 3). A measure
Kestrel does not hold keeps its printed number as a loose line (rule 6). No individual's name is
stored (rule 11).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.wy_wyoleg import endpoints
from kestrel_ingest.adapters.wy_wyoleg.parse import SOURCE, TZ, WY
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext, part_of
from kestrel_ingest.pipeline.adapter import RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runner import RunResult

EVENTS = "https://api.wyoleg.gov/v2/Calendar/Events"
PREFIX = f"{SOURCE}:hearing:"
MOUNTAIN = ZoneInfo(TZ)
CHAMBERS = {"House": ("wy-lower", "committee"), "Senate": ("wy-upper", "committee")}
_BILL = re.compile(r"^(?P<type>[A-Z]{2,3})(?P<num>\d{1,4})$")


class ShapeChanged(ValueError):
    """The calendar answer changed shape: stop rather than write bad rows."""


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
        return str(self.starts_at.year)

    @property
    def committee_code(self) -> None:
        return None


def events_url(day: date) -> str:
    return f"{EVENTS}/{day:%Y%m%d}"


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _moment(value: str) -> datetime:
    try:
        said = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as e:
        raise ShapeChanged(f"Wyoming meeting without a start: {value!r}") from e
    if said.tzinfo is None:
        return said.replace(tzinfo=MOUNTAIN)
    return said.astimezone(MOUNTAIN)


def _bill(raw: str) -> Bill | None:
    found = _BILL.match(raw.strip().upper())
    if found is None:
        return None
    return Bill(found["type"], int(found["num"]), f"{found['type']} {int(found['num'])}")


def _bills(row: dict[str, Any]) -> tuple[Item, ...]:
    out: list[Item] = []
    seen: set[str] = set()
    for bill in row.get("sessionMeetingBills") or ():
        found = _bill(_text(bill.get("billNumber")))
        if found is None or found.identifier in seen:
            continue
        seen.add(found.identifier)
        out.append(Item(found, "public_hearing", found.identifier))
    return tuple(out)


def _agenda(row: dict[str, Any]) -> str | None:
    for document in row.get("meetingDocuments") or ():
        if (
            "agenda" in _text(document.get("documentType")).lower()
            or _text(document.get("title")).lower() == "agenda"
        ):
            path = _text(document.get("documentUrl"))
            if path:
                return endpoints.document(path)
    return None


def _location(row: dict[str, Any]) -> str | None:
    parts = [_text(row.get(key)) for key in ("address1", "address2", "city") if _text(row.get(key))]
    return ", ".join(parts) or None


def parse(body: bytes) -> list[Meeting]:
    try:
        rows = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"the Wyoming calendar is not JSON: {e}") from e
    if not isinstance(rows, list):
        raise ShapeChanged("the Wyoming calendar answer is not a list")
    out: list[Meeting] = []
    for row in rows:
        if not isinstance(row, dict):
            raise ShapeChanged("a Wyoming calendar row is not an object")
        if row.get("meetingKind") != 2:
            continue  # floor sessions, conference committees and holidays are not hearings
        committee = row.get("committee") or {}
        name = _text(committee.get("fullName")) or _text(committee.get("shortName"))
        if not name:
            continue
        meeting_type = _text(row.get("meetingType"))
        chamber, kind = CHAMBERS.get(meeting_type, (None, "joint_committee"))
        try:
            starts = _moment(str(row.get("startDate") or ""))
        except ShapeChanged:
            raise
        out.append(
            Meeting(
                key=str(row.get("id")),
                chamber_id=chamber,
                committee_name=name,
                kind=kind,
                starts_at=starts,
                location=_location(row),
                status="changed" if row.get("revised") else "scheduled",
                agenda_url=_agenda(row),
                title=f"{name} meeting",
                items=_bills(row),
            )
        )
    return out


def ensure_session(conn: Any, year: int) -> None:
    ensure_state(conn, "wy")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'regular', true)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (WY, str(year), f"{year} General Session"),
    )
    conn.commit()


def _commit(ctx: RunContext, meeting: Meeting, raw_id: int | None, *, live: bool) -> None:
    ensure_session(ctx.conn, meeting.starts_at.year)
    counts = commit_meeting(
        ctx.conn.cursor(),
        meeting,
        jurisdiction_id=WY,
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
    ctx: RunContext, day: date, *, live: bool, month: tuple[int, int] | None = None
) -> tuple[set[str], bool]:
    url = events_url(day)
    ref = f"hearings/{day.isoformat()}"
    try:
        part = ctx.client.get(url)
    except Exception as e:
        ctx.errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})
        return set(), False
    if part.status != 200:
        ctx.errors.append({"ref": ref, "error": f"HTTP {part.status}"})
        return set(), False
    raw_id = ctx.sink(RawObject(RawRef(SOURCE, ref), (part_of("calendar", part),)))["calendar"]
    try:
        meetings = parse(part.body)
    except ShapeChanged as e:
        ctx.errors.append({"ref": ref, "error": str(e)})
        return set(), False
    if month is not None:
        meetings = [m for m in meetings if (m.starts_at.year, m.starts_at.month) == month]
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


def step(ctx: RunContext, *, live: bool) -> None:
    """Read today's calendar; every committee meeting in it is committed."""
    present, ok = _read(ctx, ctx.today, live=live)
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
    session = fast.in_session(conn, WY, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=f"{SOURCE}-hearings",
        jurisdiction_id=WY,
        kind="live" if live else "backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: step(ctx, live=live),
    )
