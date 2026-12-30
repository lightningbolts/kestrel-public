"""Minnesota committee meetings into core.hearings (K-511, decision 0561).

Two official sources, one per chamber:

* **Senate** (`mnsenate.gov/api/schedule`): `/upcoming` lists the meetings ahead, `/allDates`
  lists every day the Senate has posted a meeting, and `/daily?date=<date>` gives one day's
  meetings with their committee, room, revision history and agenda text. The agenda names
  measures as `SF 123`/`HF 456`; those become the hearing's items.
* **House** (`house.mn.gov/Schedules/All`): the currently posted meetings, one card each, with
  the committee, time, room, status and agenda. The House keeps no archive of past committee
  meetings through this page (its dated pages keep floor sessions), so the backfill reads the
  Senate's history and the House's currently posted list; decision 0561 records that finding.

* **Live** (`step`) is a budgeted extra step of the fast adapter's run: the Senate's upcoming
  list and the House's current list, then a commit only of the rows whose fields moved.
* **Backfill** (`hearings_backfill`) reads the Senate day by day from January 2025 as a silent
  backfill (rule 5), resumable through its cursor.

Times are Central (rule 7). Every payload is stored raw first (rule 3).
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.mn_legislature.parse import SOURCE, TZ
from kestrel_ingest.backfill.seed import BY_ABBR, ensure_state, jurisdiction_id
from kestrel_ingest.fast.live import RunContext, part_of
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

MN = jurisdiction_id(BY_ABBR["mn"])

SENATE_PREFIX = f"{SOURCE}:senate:"
HOUSE_PREFIX = f"{SOURCE}:house:"
SENATE = "https://www.mnsenate.gov/api/schedule"
HOUSE = "https://www.house.mn.gov/Schedules/All"
CENTRAL = ZoneInfo(TZ)

_BILL = re.compile(r"\b(HF|SF)\s?0*(\d{1,5})\b")
_CANCELLED = re.compile(r"\b(?:cancell?ed|postponed)\b", re.I)
_CHANGED = re.compile(
    r"\b(?:agenda change|reschedul|time change|date change|location change|revised|updated)\b", re.I
)
_HOUSE_CARD = re.compile(
    r'<div class="card pb-3 my-2 ml-2 d-print-block">([\s\S]*?)'
    r'(?=<div class="card pb-3 my-2 ml-2 d-print-block">|</div>\s*</div>\s*</div>\s*</div>)'
)
_HOUSE_HEAD = re.compile(
    r'<div class="card-header[^"]*">\s*<span class="text-white">\s*([^<]+?)\s*</span>', re.S
)
_HOUSE_NAME = re.compile(r"<h3>[\s\S]*?<a[^>]*>([\s\S]*?)</a>", re.I)
_HOUSE_LOCATION = re.compile(r"<b>Location:</b>\s*([^<]+)", re.I)
_HOUSE_TIME = re.compile(r"(\d{1,2}):(\d{2})\s*([AP])M", re.I)
_HOUSE_DATE = re.compile(r"([A-Z][a-z]+)\s+(\d{1,2}),\s*(\d{4})")


class ShapeChanged(ValueError):
    """A source changed shape: stop rather than write bad rows."""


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
    committee_code: str
    committee_name: str
    kind: str
    starts_at: datetime
    location: str | None
    status: str
    agenda_url: str | None
    title: str
    items: tuple[Item, ...]
    prefix: str

    @property
    def source_key(self) -> str:
        return f"{self.prefix}{self.key}"

    @property
    def session_identifier(self) -> str:
        start = self.starts_at.year if self.starts_at.year % 2 else self.starts_at.year - 1
        return f"{start}-{start + 1}"

    @property
    def committee_source_key(self) -> str:
        return f"{SOURCE}/{self.committee_code}"


def ensure_session(conn: Any, identifier: str) -> None:
    ensure_state(conn, "mn")
    start = int(identifier[:4])
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'biennium', true) on conflict (jurisdiction_id, identifier)"
        " do nothing",
        (MN, identifier, f"{start}-{start + 1} Legislature"),
    )
    conn.commit()


def _text(said: str | None) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", said or "")).split())


def _bills(said: str) -> tuple[Item, ...]:
    found = list(_BILL.finditer(said))
    out: list[Item] = []
    seen: set[str] = set()
    for i, m in enumerate(found):
        btype, number = m[1].upper(), int(m[2])
        identifier = f"{btype} {number}"
        if identifier in seen:
            continue
        seen.add(identifier)
        end = found[i + 1].start() if i + 1 < len(found) else len(said)
        description = said[m.start() : end].strip(" ;,.*-")[:300]
        description = re.split(r"\bTestifiers?\b", description, flags=re.I)[0].strip() or identifier
        out.append(Item(Bill(btype, number, identifier), "public_hearing", description))
    return tuple(out)


def _senate_status(event: dict[str, Any]) -> str:
    said = f"{event.get('hearing_revision_reason') or ''} {event.get('hearing_notes') or ''}"
    if _CANCELLED.search(said):
        return "cancelled"
    if int(event.get("hearing_revision_number") or 0) > 0 and _CHANGED.search(said):
        return "changed"
    return "scheduled"


def _location(event: dict[str, Any]) -> str | None:
    other = (event.get("hearing_other_location") or "").strip()
    if other:
        return " ".join(other.split())
    parts = [
        (event.get("hearing_room") or "").strip(),
        (event.get("hearing_building") or "").strip(),
    ]
    said = ", ".join(p for p in parts if p)
    return said or None


def parse_senate(body: bytes) -> list[Meeting]:
    try:
        data = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"Senate schedule is not JSON: {e}") from e
    events = data.get("events") if isinstance(data, dict) else None
    if events is None:
        if isinstance(data, dict) and data.get("notice"):
            return []
        raise ShapeChanged("Senate schedule without events")
    out: list[Meeting] = []
    for event in events:
        if not isinstance(event, dict) or event.get("cmte_type") != "Standing":
            continue
        committee = event.get("committee") or {}
        name = " ".join(str(committee.get("committee_name") or "").split())
        if not name or name in ("Senate", "House"):
            continue
        try:
            hearing_id = int(event["hearing_id"])
            starts = datetime.strptime(str(event["hearing_start"]), "%Y-%m-%d %H:%M:%S")
        except (KeyError, TypeError, ValueError) as e:
            raise ShapeChanged(f"Senate meeting without an id or start: {e}") from e
        agenda = " ".join(
            _text(a.get("description")) for a in (event.get("agenda") or ()) if isinstance(a, dict)
        )
        live = str(event.get("live_video_link") or "")
        out.append(
            Meeting(
                key=str(hearing_id),
                chamber_id="mn-upper",
                committee_code=f"senate-{event.get('cmte_id')}",
                committee_name=name,
                kind="committee",
                starts_at=starts.replace(tzinfo=CENTRAL),
                location=_location(event),
                status=_senate_status(event),
                agenda_url=live or f"{SENATE}/daily?date={event.get('hearing_date')}",
                title=f"{name} meeting",
                items=_bills(agenda),
                prefix=SENATE_PREFIX,
            )
        )
    return out


def _house_meeting(card: str) -> Meeting | None:
    text = _text(card)
    if "[Committee]" not in text:
        return None  # a commission, a floor session, or a working group
    head = _HOUSE_HEAD.search(card)
    name = _HOUSE_NAME.search(card)
    if head is None or name is None:
        return None
    when = _HOUSE_DATE.search(_text(head[1]))
    clock = _HOUSE_TIME.search(_text(head[1]))
    if when is None:
        return None
    moment = date(int(when[3]), datetime.strptime(when[1][:3], "%b").month, int(when[2]))
    at = time(0)
    if clock:
        at = time(int(clock[1]) % 12 + (12 if clock[3].upper() == "P" else 0), int(clock[2]))
    committee = " ".join(_text(name[1]).split())
    slug = re.sub(r"[^a-z0-9]+", "-", committee.lower()).strip("-")
    said = f"{committee} {text}"
    status = (
        "cancelled"
        if _CANCELLED.search(said)
        else ("changed" if _CHANGED.search(said) else "scheduled")
    )
    location = _HOUSE_LOCATION.search(text)
    agenda_url = None
    href = re.search(r'<h3>[\s\S]*?href="([^"]+)"', card, re.I)
    if href:
        agenda_url = href[1]
    return Meeting(
        key=f"{moment.isoformat()}:{slug}",
        chamber_id="mn-lower",
        committee_code=f"house-{slug}",
        committee_name=committee,
        kind="committee",
        starts_at=datetime.combine(moment, at, CENTRAL),
        location=" ".join(location[1].split()) if location else None,
        status=status,
        agenda_url=agenda_url,
        title=f"{committee} meeting",
        items=_bills(text),
        prefix=HOUSE_PREFIX,
    )


def parse_house(body: bytes) -> list[Meeting]:
    text = body.decode("utf-8", "replace")
    if "Currently Posted Meetings" not in text:
        raise ShapeChanged("the House schedule page changed shape")
    out: list[Meeting] = []
    for card in _HOUSE_CARD.findall(text):
        meeting = _house_meeting(card)
        if meeting is not None:
            out.append(meeting)
    return out


def _digest(meeting: Meeting) -> str:
    body = "|".join(
        [
            meeting.source_key,
            meeting.starts_at.isoformat(),
            meeting.status,
            meeting.location or "",
            meeting.committee_code,
            ",".join(i.bill.identifier for i in meeting.items if i.bill),
        ]
    )
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def _commit(ctx: RunContext, meeting: Meeting, raw_id: int, *, live: bool) -> None:
    ensure_session(ctx.conn, meeting.session_identifier)
    counts = commit_meeting(
        ctx.conn.cursor(),
        meeting,
        jurisdiction_id=MN,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_id,
        run_id=ctx.run_id,
        live=live and meeting.starts_at > ctx.now,
    )
    for name, n in counts.items():
        ctx.counts[name] += n
    ctx.conn.commit()


def _get(ctx: RunContext, url: str, key: str) -> Any:
    try:
        part = ctx.client.get(url)
    except Exception as e:
        ctx.errors.append({"ref": key, "error": f"{type(e).__name__}: {e}"})
        return None
    if part.status != 200:
        ctx.errors.append({"ref": key, "error": f"HTTP {part.status}"})
        return None
    return part


def _read(
    ctx: RunContext,
    cursor_key: str,
    url: str,
    key: str,
    parse: Any,
    *,
    live: bool,
    force: bool,
) -> tuple[set[str], date | None]:
    value = dict(load_cursor(ctx.conn, cursor_key, MN).value)
    seen: dict[str, str] = dict(value.get("seen") or {})
    part = _get(ctx, url, key)
    if part is None:
        return set(), None
    raw_id = ctx.sink(RawObject(RawRef(SOURCE, key), (part_of("part", part),)))["part"]
    try:
        meetings = parse(part.body)
    except ShapeChanged as e:
        ctx.errors.append({"ref": key, "error": str(e)})
        return set(), None
    present = {m.source_key for m in meetings}
    for meeting in meetings:
        digest = _digest(meeting)
        if not force and seen.get(meeting.source_key) == digest:
            continue
        _commit(ctx, meeting, raw_id, live=live)
        seen[meeting.source_key] = digest
    value["seen"] = seen
    value["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, cursor_key, MN, Cursor(value))
    ctx.conn.commit()
    horizon = max((m.starts_at for m in meetings), default=None)
    return present, (horizon.date() if horizon else None)


def _cancel(ctx: RunContext, prefix: str, present: set[str], horizon: date | None) -> None:
    if not present:
        return
    cur = ctx.conn.cursor()
    cur.execute(
        "select max(starts_at) from core.hearings where source_key like %s and starts_at > %s",
        (f"{prefix}%", ctx.now),
    )
    latest = cur.fetchone()[0]
    ctx.conn.commit()
    if latest is not None and (horizon is None or latest.date() > horizon):
        return
    counts = cancel_missing_meetings(
        cur,
        prefix=prefix,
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


def step(ctx: RunContext, *, live: bool, force: bool = False) -> None:
    """Read both chambers' schedules and commit the rows that changed. The run is open."""
    present, horizon = _read(
        ctx,
        f"{SOURCE}:hearings",
        f"{SENATE}/upcoming",
        "schedule/senate-upcoming",
        parse_senate,
        live=live,
        force=force,
    )
    if live:
        _cancel(ctx, SENATE_PREFIX, present, horizon)
    present, horizon = _read(
        ctx,
        f"{SOURCE}:hearings-house",
        HOUSE,
        "schedule/house-all",
        parse_house,
        live=live,
        force=force,
    )
    if live:
        _cancel(ctx, HOUSE_PREFIX, present, horizon)


def dates_url() -> str:
    return f"{SENATE}/allDates"


def daily_url(day: date) -> str:
    return f"{SENATE}/daily?date={day.isoformat()}"
