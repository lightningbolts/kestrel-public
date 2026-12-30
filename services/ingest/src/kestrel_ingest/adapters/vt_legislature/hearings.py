"""Vermont committee meetings into core.hearings (K-515, decision 0565).

The General Assembly's own committee pages are the source. `/committee/list/<site-year>` lists
every committee, and `/committee/loadHistoryByCommittee/<site-year>/?committee=<id>` answers one
committee's meetings as JSON: the meeting date, its agenda rows with their `TimeSlot` and
`BillNumber` (`H.2`, `S.3`), and any room the comment names. The same service feeds the
"Previous Meetings" table on each committee page.

* **Live** (`step`), called from the adapter's own run after its votes: read the committee list
  and every committee's meetings. The first pass is silent (no events: rule 5); later passes
  commit upcoming meetings live. A meeting still ahead that leaves a committee's list is marked
  cancelled by the shared helper. A past meeting keeps its row.
* **Backfill** (`hearings_backfill`): every committee, silent and resumable (decision 0565).

Times are Eastern (rule 7). Every payload is stored raw before it is parsed (rule 3). Bills are
linked by identity (rule 6). No individual's name is stored from an agenda (rule 11).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.vt_legislature.parse import BASE, TZ, parse_bill
from kestrel_ingest.backfill.seed import BY_ABBR, ensure_state, jurisdiction_id
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext, part_of
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

VT = jurisdiction_id(BY_ABBR["vt"])
SOURCE = "vt-legislature"
PREFIX = f"{SOURCE}:hearing:"
KEY = f"{SOURCE}:hearings"
EASTERN = ZoneInfo(TZ)
CHAMBERS = {"House": "vt-lower", "Senate": "vt-upper"}
_CLOCK = re.compile(r"(\d{1,2}):(\d{2})\s*([AP])M", re.I)
_ROOM = re.compile(r"\bRoom\s+([A-Za-z0-9-]+)", re.I)
_COMMITTEE_LINK = re.compile(r'href="/committee/detail/(\d{4})/(\d+)"')
_PREFIX = re.compile(r"^(House|Senate) Committee on\s+", re.I)


class ShapeChanged(ValueError):
    """A committee page changed shape: stop rather than write bad rows."""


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
        year = self.starts_at.year
        first = year if year % 2 else year - 1
        return f"{first}-{first + 1}"

    @property
    def committee_code(self) -> None:
        return None


def site_year(day: date) -> int:
    return day.year + (day.year % 2)


def list_url(year: int) -> str:
    return f"{BASE}/committee/list/{year}"


def history_url(year: int, committee_id: str) -> str:
    return f"{BASE}/committee/loadHistoryByCommittee/{year}/?committee={committee_id}"


def committee_ids(body: bytes) -> list[tuple[str, str]]:
    """(id, name) for each committee the list links, in page order, deduplicated."""
    text = body.decode("utf-8", "replace")
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    for match in _COMMITTEE_LINK.finditer(text):
        if match[2] in seen:
            continue
        seen.add(match[2])
        end = text.find("</a>", match.end())
        raw = text[match.end() : end].lstrip("> ")
        name = " ".join(re.sub(r"<[^>]+>", " ", raw).split())
        found.append((match[2], name))
    if not found:
        raise ShapeChanged("the Vermont committee list changed shape")
    return found


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _day(value: str) -> date:
    try:
        return datetime.strptime(_text(value), "%A, %B %d, %Y").date()
    except ValueError as e:
        raise ShapeChanged(f"Vermont meeting without a date: {value!r}") from e


def _clock(events: list[dict[str, Any]]) -> tuple[int, int] | None:
    times = []
    for event in events:
        found = _CLOCK.search(_text(event.get("TimeSlot")))
        if found:
            times.append(
                (int(found[1]) % 12 + (12 if found[3].upper() == "P" else 0), int(found[2]))
            )
    return min(times) if times else None


def _location(events: list[dict[str, Any]]) -> str | None:
    for event in events:
        for key in ("Comment", "Comment1", "comments"):
            found = _ROOM.search(_text(event.get(key)))
            if found:
                return f"Room {found[1]}"
    return None


def _status(events: list[dict[str, Any]]) -> str:
    text = " ".join(
        _text(event.get(key)) for event in events for key in ("Comment", "Comment1", "comments")
    ).lower()
    if "cancel" in text:
        return "cancelled"
    if "postpon" in text or "reschedul" in text or "revised" in text:
        return "changed"
    return "scheduled"


def _items(events: list[dict[str, Any]]) -> tuple[Item, ...]:
    out: list[Item] = []
    seen: set[str] = set()
    for event in events:
        raw = _text(event.get("BillNumber"))
        if not raw:
            continue
        bill = parse_bill(raw)
        if bill is None:
            continue
        identifier = f"{bill.bill_type} {bill.number}"
        if identifier in seen:
            continue
        seen.add(identifier)
        out.append(
            Item(Bill(bill.bill_type, bill.number, identifier), "public_hearing", identifier)
        )
    return tuple(out)


def parse_history(body: bytes, *, year: int, committee_id: str) -> list[Meeting]:
    try:
        data = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"the Vermont meeting history is not JSON: {e}") from e
    rows = data.get("data") if isinstance(data, dict) else None
    if rows in (None, ""):
        return []
    if not isinstance(rows, list):
        raise ShapeChanged("the Vermont meeting history data is not a list")
    out: list[Meeting] = []
    for row in rows:
        if not isinstance(row, dict):
            raise ShapeChanged("a Vermont meeting is not an object")
        events = row.get("Events") or []
        if not isinstance(events, list):
            raise ShapeChanged("a Vermont meeting's events are not a list")
        name = _text(row.get("CommitteeName"))
        chamber = CHAMBERS.get(name.split(" ", 1)[0])
        if chamber is None:
            continue
        day = _day(_text(row.get("MeetingDate")))
        clock = _clock(events)
        if clock is None:
            continue  # no clock time: the source prints only 'After Floor' or '-'
        starts = datetime(day.year, day.month, day.day, clock[0], clock[1], tzinfo=EASTERN)
        committee = _PREFIX.sub("", name).strip()
        out.append(
            Meeting(
                key=f"{year}:{_text(row.get('MeetingID'))}",
                chamber_id=chamber,
                committee_name=committee,
                kind="committee",
                starts_at=starts,
                location=_location(events),
                status=_status(events),
                agenda_url=f"{BASE}/committee/meeting-history/{year}/{committee_id}",
                title=f"{committee} meeting",
                items=_items(events),
            )
        )
    return out


def ensure_session(conn: Any, identifier: str) -> None:
    ensure_state(conn, "vt")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'biennium', true)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (VT, identifier, f"{identifier} Session"),
    )
    conn.commit()


def _commit(ctx: RunContext, meeting: Meeting, raw_id: int | None, *, live: bool) -> None:
    ensure_session(ctx.conn, meeting.session_identifier)
    counts = commit_meeting(
        ctx.conn.cursor(),
        meeting,
        jurisdiction_id=VT,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_id,
        run_id=ctx.run_id,
        live=live and meeting.starts_at > ctx.now,
    )
    for name, n in counts.items():
        ctx.counts[name] += n
    ctx.conn.commit()


def _read_committee(
    ctx: RunContext, year: int, committee_id: str, *, live: bool
) -> tuple[set[str], bool]:
    url = history_url(year, committee_id)
    ref = f"hearings/{year}/{committee_id}"
    try:
        part = ctx.client.get(url)
    except Exception as e:
        ctx.errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})
        return set(), False
    if part.status != 200:
        ctx.errors.append({"ref": ref, "error": f"HTTP {part.status}"})
        return set(), False
    raw_id = ctx.sink(RawObject(RawRef(SOURCE, ref), (part_of("history", part),)))["history"]
    try:
        meetings = parse_history(part.body, year=year, committee_id=committee_id)
    except ShapeChanged as e:
        ctx.errors.append({"ref": ref, "error": str(e)})
        return set(), False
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
    """Read every committee's meetings. The first pass is silent (rule 5)."""
    year = site_year(ctx.today)
    try:
        listing = ctx.client.get(list_url(year))
    except Exception as e:
        ctx.errors.append({"ref": f"committees/{year}", "error": f"{type(e).__name__}: {e}"})
        return
    if listing.status != 200:
        ctx.errors.append({"ref": f"committees/{year}", "error": f"HTTP {listing.status}"})
        return
    ctx.sink(RawObject(RawRef(SOURCE, f"committees/{year}"), (part_of("committees", listing),)))
    try:
        committees = committee_ids(listing.body)
    except ShapeChanged as e:
        ctx.errors.append({"ref": f"committees/{year}", "error": str(e)})
        return
    completed = bool(load_cursor(ctx.conn, KEY, VT).value.get("complete"))
    present: set[str] = set()
    complete = True
    for committee_id, _ in committees:
        found, ok = _read_committee(ctx, year, committee_id, live=live and completed)
        present |= found
        complete = complete and ok
    if complete:
        save_cursor(
            ctx.conn, KEY, VT, Cursor({"complete": True, "checked_at": ctx.now.isoformat()})
        )
        ctx.conn.commit()
    if live and completed and complete and present:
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
    session = fast.in_session(conn, VT, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=f"{SOURCE}-hearings",
        jurisdiction_id=VT,
        kind="live" if live else "backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: step(ctx, live=live),
    )
