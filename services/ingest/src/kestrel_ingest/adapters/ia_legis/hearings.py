"""Iowa committee meetings and subcommittees into core.hearings (K-513, decision 0563).

The Legislature's own committee meeting list is the source:
`legis.iowa.gov/committees/meetings/meetingsListChamber?chamber=H&reqType=S&bDate=MM/DD/YYYY&eDate=MM/DD/YYYY`.
One answer holds every meeting in the window: standing committees, appropriations subcommittees,
subcommittees on bills, and the council, interim and public hearings section. Each row prints the
date and time, the committee, the room, the agenda, and the bills the agenda names as BillBook
links (`HSB 4`, `HF 446`). A meeting the Legislature cancelled carries `cancelledMeeting` in its
row class; an agenda that says it was rescheduled is `changed`.

* **Live** (`step`), called from the fast adapter's own run after its bills: one request per
  chamber for today through `LIVE_DAYS`, then a commit of every meeting the list holds. A meeting
  still ahead that leaves the list is marked cancelled by the shared helper. A past meeting keeps
  its row and its status: the source prints no "held".
* **Backfill** (`hearings_backfill`): one window per month per chamber from January 2025, silent
  and resumable (decision 0563).

Times are Central (rule 7). Every payload is stored raw before it is parsed (rule 3). Bills are
linked by identity (rule 6); a measure Kestrel does not hold keeps its printed identifier as a
loose line. No individual's name is stored from an agenda (rule 11).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.ia_legis import parse as P
from kestrel_ingest.adapters.ia_legis.parse import IA, SOURCE, TZ
from kestrel_ingest.adapters.ia_legis.reference import ensure_ia
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext, part_of
from kestrel_ingest.pipeline.adapter import RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runner import RunResult

BASE = "https://www.legis.iowa.gov"
LIST_URL = f"{BASE}/committees/meetings/meetingsListChamber"
PREFIX = f"{SOURCE}:hearing:"
CENTRAL = ZoneInfo(TZ)
LIVE_DAYS = 14
CHAMBERS = {"H": "ia-lower", "S": "ia-upper"}

_ROW = re.compile(
    r'<tr class="([^"]*meetingHeader[^"]*)">(.*?)</tr>'
    r'(?:\s*<tr[^>]*class="hidden"[^>]*>(.*?)</tr>)?',
    re.S,
)
_DATE = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d{2})\s*([AP])M", re.I)
_GROUP = re.compile(r"groupID=(\d+)")
_BILL = re.compile(r"BillBook\?[^\"']*?ba=([A-Za-z]+)(\d+)", re.I)
_CANCELLED = re.compile(r"\bcancell?ed\b", re.I)
_CHANGED = re.compile(
    r"\b(?:reschedul|new date|new time|time change|date change|location change|agenda change|"
    r"revised|updated)\w*",
    re.I,
)


class ShapeChanged(ValueError):
    """The list changed shape: stop rather than write bad rows."""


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
        return P.session_identifier(P.general_assembly(self.starts_at.date()))

    @property
    def committee_code(self) -> None:
        return None


def list_url(chamber: str, start: date, end: date) -> str:
    return (
        f"{LIST_URL}?chamber={chamber}&reqType=I,SUB,S,A"
        f"&bDate={start:%m/%d/%Y}&eDate={end:%m/%d/%Y}"
    )


def _text(fragment: str | None) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment or "")).split())


def _cell(cell: str) -> str:
    return _text(cell)


def _bills(block: str) -> tuple[Item, ...]:
    out: list[Item] = []
    seen: set[str] = set()
    for match in _BILL.finditer(block):
        try:
            name = P.bill_name(f"{match[1]}{match[2]}")
        except P.NotABill:
            continue
        if name.identifier in seen:
            continue
        seen.add(name.identifier)
        out.append(
            Item(
                Bill(name.bill_type, name.number, name.identifier),
                "public_hearing",
                name.identifier,
            )
        )
    return tuple(out)


def _location(header: str, hidden: str) -> str | None:
    labelled = re.search(r"<label>Location</label>\s*<div>(.*?)</div>", hidden, re.S | re.I)
    if labelled:
        said = _text(labelled[1])
        return said or None
    cells = re.findall(r"<td[^>]*>(.*?)</td>", header, re.S)
    if len(cells) < 3:
        return None
    for i, cell in enumerate(cells):
        if i == 0 or "groupID=" in cell or "meetingPublicComment" in cell:
            continue
        if "showhide" in cell or "BillBook" in cell:
            continue
        said = _cell(cell)
        if said:
            return said
    return None


def _meeting(chamber: str, header_class: str, header: str, hidden: str) -> Meeting | None:
    cells = re.findall(r"<td[^>]*>(.*?)</td>", header, re.S)
    if not cells:
        return None
    when = _DATE.search(_cell(cells[0]))
    group = _GROUP.search(header)
    committee = None
    for cell in cells:
        found = _GROUP.search(cell)
        if found:
            committee = _text(cell)
            group = found
            break
    if when is None or group is None or not committee:
        return None
    moment = datetime(
        int(when[3]),
        int(when[1]),
        int(when[2]),
        int(when[4]) % 12 + (12 if when[6].upper() == "P" else 0),
        int(when[5]),
        tzinfo=CENTRAL,
    )
    agenda = _text(hidden + " " + header)
    cancelled = "cancelledMeeting" in header_class or bool(_CANCELLED.search(agenda))
    status = "cancelled" if cancelled else ("changed" if _CHANGED.search(agenda) else "scheduled")
    location = _location(header, hidden)
    day = moment.date()
    return Meeting(
        key=f"{chamber}:{group[1]}:{day:%Y%m%d}:{moment:%H%M}",
        chamber_id=CHAMBERS[chamber],
        committee_name=committee,
        kind="committee",
        starts_at=moment,
        location=location,
        status=status,
        agenda_url=list_url(chamber, day, day),
        title=f"{committee} meeting",
        items=_bills(hidden),
    )


def parse(body: bytes, chamber: str) -> list[Meeting]:
    text = body.decode("utf-8", "replace")
    if "meetingcontent" not in text:
        raise ShapeChanged("the Iowa meeting list changed shape")
    out: list[Meeting] = []
    for found in _ROW.finditer(text):
        meeting = _meeting(chamber, found[1], found[2], found[3] or "")
        if meeting is not None:
            out.append(meeting)
    return out


def ensure_session(conn: Any, identifier: str) -> None:
    ensure_ia(conn, identifier)


def _commit(ctx: RunContext, meeting: Meeting, raw_id: int, *, live: bool) -> None:
    ensure_session(ctx.conn, meeting.session_identifier)
    counts = commit_meeting(
        ctx.conn.cursor(),
        meeting,
        jurisdiction_id=IA,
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
    ctx: RunContext, chamber: str, start: date, end: date, *, live: bool
) -> tuple[set[str], bool]:
    url = list_url(chamber, start, end)
    ref = f"hearings/{chamber}/{start.isoformat()}:{end.isoformat()}"
    try:
        part = ctx.client.get(url)
    except Exception as e:
        ctx.errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})
        return set(), False
    if part.status != 200:
        ctx.errors.append({"ref": ref, "error": f"HTTP {part.status}"})
        return set(), False
    raw_id = ctx.sink(RawObject(RawRef(SOURCE, ref), (part_of("list", part),)))["list"]
    try:
        meetings = parse(part.body, chamber)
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


def step(ctx: RunContext, *, live: bool, force: bool = False) -> None:
    """Read both chambers' meeting lists for the live window. The caller's run is open."""
    start = ctx.today
    end = start + timedelta(days=LIVE_DAYS)
    present: set[str] = set()
    complete = True
    for chamber in CHAMBERS:
        found, ok = _read(ctx, chamber, start, end, live=live)
        present |= found
        complete = complete and ok
    if live and complete and present:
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
    session = fast.in_session(conn, IA, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=f"{SOURCE}-hearings",
        jurisdiction_id=IA,
        kind="live" if live else "backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: step(ctx, live=live),
    )
