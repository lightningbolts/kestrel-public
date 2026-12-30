"""Delaware committee meetings from the General Assembly's meeting and minutes pages (K-514,
decision 0564).

`legis.delaware.gov` renders its meeting lists with Kendo grids that read keyless JSON endpoints
with one empty form POST. The pages the adapter reads, all on the Legislature's own free site:

* `/json/CommitteeMeetings/GetUpcomingCommitteeMeetings` - the upcoming meetings (the same list
  `/CommitteeMeetings` shows), with the meeting id, date and time, committee, room, status and
  revision marker.
* `/json/MeetingMinutes/GetAllCommitteesWithMeetingMinutes?assemblyId=<id>` - each committee that
  has posted minutes in a General Assembly.
* `/json/MeetingMinutes/GetCommitteeMeetingMinutes?committeeId=<id>` - that committee's meetings
  with minutes: the meeting id, its date and time, and the minutes attachment.
* `/json/MeetingNotice/GetCommitteeMeetingItems?committeeMeetingId=<id>` - the meeting's agenda:
  each `LegislationDisplayCode` ('HB 6') and its description. The notice page
  (`/MeetingNotice?committeeMeetingId=<id>`) is stored as the agenda URL.

The meeting id is the source key, shared by the upcoming list and the minutes, so a meeting seen
live and later in the minutes is one row. The live step reads the upcoming list and cancels a
future meeting that leaves it. The backfill walks the committees with minutes from January 2025,
one committee at a time, saving its cursor. A meeting read from its minutes is `held`; a status
2 (the grid's "Canceled") is `cancelled`, and a revision marker makes it `changed`. The source
sends bill titles and member names; only the bill number and the committee are stored (rule 11).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.de_legis.parse import DE, FORM_TYPE, KENDO_FORM, SOURCE, TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext, part_of
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

HEARINGS_SOURCE = f"{SOURCE}-hearings"
PREFIX = f"{SOURCE}:hearing:"
ZONE = ZoneInfo(TZ)
BASE = "https://legis.delaware.gov"
UPCOMING = f"{BASE}/json/CommitteeMeetings/GetUpcomingCommitteeMeetings"
FLOOR = date(2025, 1, 1)
BATCH = 4  # committees a backfill run reads before it saves and stops
LOWER, UPPER = "de-lower", "de-upper"
ASSEMBLIES = (153, 154)

_MS = re.compile(r"/Date\((-?\d+)")
_BILL = re.compile(r"^([A-Z]{1,4})\s*0*(\d+)")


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
    meeting_id: int
    assembly: int
    day: date
    starts_at: datetime
    chamber_id: str | None
    committee_name: str
    location: str | None
    status: str
    agenda_url: str | None
    items: tuple[BillId, ...]

    @property
    def source_key(self) -> str:
        return f"{PREFIX}{self.meeting_id}"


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


def committees_url(assembly: int) -> str:
    return f"{BASE}/json/MeetingMinutes/GetAllCommitteesWithMeetingMinutes?assemblyId={assembly}"


def minutes_url(committee_id: int) -> str:
    return f"{BASE}/json/MeetingMinutes/GetCommitteeMeetingMinutes?committeeId={committee_id}"


def items_url(meeting_id: int) -> str:
    return f"{BASE}/json/MeetingNotice/GetCommitteeMeetingItems?committeeMeetingId={meeting_id}"


def notice_url(meeting_id: int) -> str:
    return f"{BASE}/MeetingNotice?committeeMeetingId={meeting_id}"


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _when(raw: Any) -> datetime:
    text = str(raw or "")
    m = _MS.search(text)
    if m is not None:
        return datetime.fromtimestamp(int(m[1]) / 1000, UTC).astimezone(ZONE)
    try:
        found = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as e:
        raise ShapeChanged(f"not a date: {raw!r}") from e
    return found.astimezone(ZONE) if found.tzinfo else found.replace(tzinfo=ZONE)


def _chamber(kind: Any) -> str | None:
    return {1: UPPER, 2: LOWER}.get(int(kind or 0) if str(kind or "").isdigit() else 0)


def _rows(body: bytes) -> list[dict[str, Any]]:
    if not body.strip():
        return []  # the upcoming grid answers with an empty body when nothing is scheduled
    try:
        data = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"not JSON: {e}") from e
    rows = data.get("Data") if isinstance(data, dict) else None
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise ShapeChanged("Data is not a list")
    return rows


def parse_committees(body: bytes, assembly: int) -> list[dict[str, Any]]:
    """The committees of an assembly that have posted minutes."""
    out: list[dict[str, Any]] = []
    for row in _rows(body):
        if not isinstance(row, dict) or "CommitteeId" not in row:
            raise ShapeChanged("a committee has no CommitteeId")
        if not row.get("HasMeetingMinutes"):
            continue
        out.append(
            {
                "id": int(row["CommitteeId"]),
                "name": _text(row.get("CommitteeName")),
                "chamber": _chamber(row.get("CommitteeTypeId")),
                "assembly": int(row.get("AssemblyId") or assembly),
            }
        )
    return out


def parse_minutes(body: bytes) -> list[dict[str, Any]]:
    """One entry per meeting with posted minutes."""
    found: dict[int, dict[str, Any]] = {}
    for row in _rows(body):
        if not isinstance(row, dict) or "CommitteeMeetingId" not in row:
            raise ShapeChanged("a minutes row has no CommitteeMeetingId")
        meeting_id = int(row["CommitteeMeetingId"])
        found.setdefault(
            meeting_id,
            {
                "id": meeting_id,
                "starts_at": _when(row.get("MeetingDateTime")),
                "committee": _text(row.get("CommitteeName")),
                "chamber": _chamber(row.get("CommitteeTypeId")),
            },
        )
    return sorted(found.values(), key=lambda r: (r["starts_at"], r["id"]))


def parse_items(body: bytes) -> tuple[BillId, ...]:
    out: dict[str, BillId] = {}
    for row in _rows(body):
        if not isinstance(row, dict):
            raise ShapeChanged("an agenda item is not an object")
        code = _text(row.get("LegislationDisplayCode"))
        m = _BILL.match(code)
        if m is None:
            continue  # a non-legislative item; its text can name people, so it is not kept
        bill = BillId(m[1], int(m[2]))
        out.setdefault(bill.identifier, bill)
    return tuple(out.values())


def parse_upcoming(body: bytes) -> list[HearingRef]:
    """The upcoming grid's rows."""
    out: list[HearingRef] = []
    for row in _rows(body):
        if not isinstance(row, dict) or "CommitteeMeetingId" not in row:
            raise ShapeChanged("an upcoming meeting has no CommitteeMeetingId")
        starts_at = _when(row.get("MeetingDateTime"))
        status = (
            "cancelled"
            if int(row.get("CommitteeMeetingStatusId") or 0) == 2
            else "changed"
            if row.get("RevisionNumber") is not None
            else "scheduled"
        )
        out.append(
            HearingRef(
                meeting_id=int(row["CommitteeMeetingId"]),
                assembly=int(row.get("AssemblyId") or 0),
                day=starts_at.date(),
                starts_at=starts_at,
                chamber_id=_chamber(row.get("CommitteeTypeId")),
                committee_name=_text(row.get("CommitteeName"))
                or _text(row.get("SharedWithCommitteeName")),
                location=_text(row.get("AddressAliasNickname")) or None,
                status=status,
                agenda_url=notice_url(int(row["CommitteeMeetingId"])),
                items=(),
            )
        )
    return out


def _meeting(ref: HearingRef) -> Meeting:
    return Meeting(
        source_key=ref.source_key,
        session_identifier=str(ref.assembly or 153),
        chamber_id=ref.chamber_id,
        committee_code=None,
        committee_name=ref.committee_name,
        kind="joint_committee" if ref.chamber_id is None else "committee",
        starts_at=ref.starts_at,
        location=ref.location,
        status=ref.status,
        agenda_url=ref.agenda_url or notice_url(ref.meeting_id),
        title=ref.committee_name,
        items=tuple(
            Item(bill=b, item_kind="public_hearing", description=b.identifier) for b in ref.items
        ),
    )


def _state(value: dict[str, Any]) -> dict[str, Any]:
    return {
        "raw": dict(value.get("raw") or {}),
        "committees": value.get("committees"),
        "index": int(value.get("index") or 0),
        "checked_at": value.get("checked_at"),
    }


def _post(ctx: RunContext, state: dict[str, Any], name: str, url: str) -> bytes:
    resp = ctx.client.post(url, KENDO_FORM, FORM_TYPE)
    if resp.status != 200:
        raise fast.FetchFailed(f"{url}: HTTP {resp.status}")
    part = part_of(name, resp)
    digest = hashlib.sha1(url.encode()).hexdigest()[:12]
    if state["raw"].get(url) != part.sha256.hex():
        ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"{name}/{digest}"), (part,)))
        state["raw"][url] = part.sha256.hex()
    return part.body


def _commit(ctx: RunContext, refs: list[HearingRef], *, live: bool) -> None:
    for ref in refs:
        counts = commit_meeting(
            ctx.conn.cursor(),
            _meeting(ref),
            jurisdiction_id=DE,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=None,
            run_id=ctx.run_id,
            live=live,
        )
        for key, n in counts.items():
            ctx.counts[key] += n
        ctx.conn.commit()


def _with_items(ctx: RunContext, state: dict[str, Any], ref: HearingRef) -> HearingRef:
    try:
        items = parse_items(_post(ctx, state, "items", items_url(ref.meeting_id)))
    except (ShapeChanged, fast.FetchFailed) as e:
        ctx.errors.append({"ref": ref.source_key, "error": f"{type(e).__name__}: {e}"})
        return ref
    return HearingRef(
        meeting_id=ref.meeting_id,
        assembly=ref.assembly,
        day=ref.day,
        starts_at=ref.starts_at,
        chamber_id=ref.chamber_id,
        committee_name=ref.committee_name,
        location=ref.location,
        status=ref.status,
        agenda_url=ref.agenda_url,
        items=items,
    )


def run_live(ctx: RunContext, state: dict[str, Any]) -> None:
    live = ctx.kind == "live"
    try:
        rows = parse_upcoming(_post(ctx, state, "upcoming", UPCOMING))
    except (ShapeChanged, fast.FetchFailed) as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": "hearings/upcoming", "error": f"{type(e).__name__}: {e}"})
        return
    found = [_with_items(ctx, state, row) for row in rows]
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
    save_cursor(ctx.conn, HEARINGS_SOURCE, DE, Cursor(state))


def discover(ctx: RunContext, state: dict[str, Any]) -> None:
    found: list[dict[str, Any]] = []
    for assembly in ASSEMBLIES:
        try:
            found.extend(
                parse_committees(
                    _post(ctx, state, "committees", committees_url(assembly)), assembly
                )
            )
        except (ShapeChanged, fast.FetchFailed) as e:
            ctx.conn.rollback()
            ctx.errors.append(
                {"ref": committees_url(assembly), "error": f"{type(e).__name__}: {e}"}
            )
    state["committees"] = found
    state["index"] = 0
    save_cursor(ctx.conn, HEARINGS_SOURCE, DE, Cursor(state))


def run_backfill(ctx: RunContext, state: dict[str, Any]) -> None:
    if state["committees"] is None:
        discover(ctx, state)
    committees: list[dict[str, Any]] = state["committees"] or []
    read = 0
    while state["index"] < len(committees) and read < BATCH:
        committee = committees[state["index"]]
        try:
            meetings = parse_minutes(
                _post(ctx, state, "minutes", minutes_url(int(committee["id"])))
            )
        except (ShapeChanged, fast.FetchFailed) as e:
            ctx.conn.rollback()
            ctx.errors.append(
                {"ref": minutes_url(int(committee["id"])), "error": f"{type(e).__name__}: {e}"}
            )
        else:
            refs: list[HearingRef] = []
            for row in meetings:
                if row["starts_at"].date() < FLOOR:
                    continue
                refs.append(
                    HearingRef(
                        meeting_id=int(row["id"]),
                        assembly=int(committee.get("assembly") or 153),
                        day=row["starts_at"].date(),
                        starts_at=row["starts_at"],
                        chamber_id=committee.get("chamber"),
                        committee_name=row["committee"] or committee.get("name") or "",
                        location=None,
                        status="held",
                        agenda_url=notice_url(int(row["id"])),
                        items=(),
                    )
                )
            _commit(ctx, [_with_items(ctx, state, ref) for ref in refs], live=False)
        state["index"] += 1
        read += 1
        save_cursor(ctx.conn, HEARINGS_SOURCE, DE, Cursor(state))
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, DE, Cursor(state))


def run_cycle(
    conn: Any,
    client: Any,
    store: Any,
    *,
    kind: RunKind,
    now: datetime,
    today: date,
) -> Any:
    state = _state(load_cursor(conn, HEARINGS_SOURCE, DE).value)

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
        jurisdiction_id=DE,
        kind=kind,
        now=now,
        today=today,
        session=kind == "live",
        work=work,
    )


def run_hearings_live(conn: Any, client: Any, store: Any, *, now: datetime | None = None) -> Any:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, HEARINGS_SOURCE, DE).value
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=bool(
            cursor.get("committees") is not None
            and int(cursor.get("index") or 0) < len(cursor.get("committees") or [])
        ),
        checked_at=cursor.get("checked_at"),
        session=fast.in_session(conn, DE, today),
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
