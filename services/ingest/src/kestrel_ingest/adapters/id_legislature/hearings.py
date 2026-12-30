"""Idaho committee agendas from the Legislature's own session pages (K-514, decision 0564).

The site publishes each standing committee's meeting agendas as PDFs under
`legislature.idaho.gov/sessioninfo/<year>/standingcommittees/`. The session's
`standingcommittees/` page lists the committees, and each committee's page lists every meeting of
the session with an `-Agenda.pdf` (and a `-Minutes.pdf`): the file name carries the date and,
usually, the start time (`260115_hjud_0130PM-Agenda.pdf`). The agenda PDF itself names the
committee, room, date, time and the measures before the committee ('H 525', 'HCR 23'). The
pages are free, keyless and allowed by robots.txt (`/sessioninfo/` is not disallowed; the
committee calendar's `action~` views are, so they are not read).

The agenda URL is the source key's date and committee; the meeting id is the committee code, day
and start minute. A cancelled file (`mtg_cancel`) is `cancelled`, an `AMENDED` agenda `changed`,
and a past agenda `held`. The PDFs name the members and presenters; only the bill numbers and the
meeting's own fields are stored (rule 11). The live step reads the current session's committee
pages and commits the meetings in a window around today; the backfill walks 2025 and 2026 one
agenda at a time, saving its cursor.
"""

from __future__ import annotations

import hashlib
import io
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import pypdf

from kestrel_ingest.adapters.id_legislature.parse import ID, SOURCE, TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline import volatile
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

HOST = "https://legislature.idaho.gov"
HEARINGS_SOURCE = f"{SOURCE}-hearings"
PREFIX = f"{SOURCE}:hearing:"
ZONE = ZoneInfo(TZ)
FLOOR = date(2025, 1, 1)
LOOKBACK = timedelta(days=14)
LOOKAHEAD = timedelta(days=120)
BATCH = 8  # agendas a backfill run reads before it saves and stops
LOWER, UPPER = "id-lower", "id-upper"

_MONTHS = {
    m: i
    for i, m in enumerate(
        "January February March April May June July August September October November"
        " December".split(),
        1,
    )
}
_COMMITTEE = re.compile(r'href="(/sessioninfo/(\d{4})/standingcommittees/([A-Za-z0-9]+)/)"', re.I)
_TITLE = re.compile(r"<title>\s*(\d{4})\s+(.+?)\s*-\s*Idaho State Legislature", re.I | re.S)
_AGENDA = re.compile(r'href="([^"]+-(?:Agenda)\.pdf)"', re.I)
_FILE = re.compile(r"(\d{2})(\d{2})(\d{2})_([A-Za-z0-9]+)_(.+)-Agenda\.pdf$", re.I)
_HINT_TIME = re.compile(r"(\d{2})(\d{2})(AM|PM)", re.I)
_DATE = re.compile(
    r"(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?"
    r"(January|February|March|April|May|June|July|August|September|October|November|December)"
    r"(\d{1,2}),(\d{4})",
    re.I,
)
# Spaces are removed before matching, so a room number can run into the time ("EW421:30P.M."):
# the pattern is tried at every position and an hour outside 1 to 12 is skipped (K-565).
_TIME = re.compile(r"(?=(\d{1,2}):(\d{2})([AP])\.?M\.?)", re.I)
_ROOM = re.compile(r"Room\s+([A-Z]{1,3}\d{1,4})\b", re.I)


def clock_time(flat: str) -> time | None:
    """The first 12-hour clock time in space-free agenda text, or None when there is none."""
    for clock in _TIME.finditer(flat):
        hour, minute, half = int(clock[1]), int(clock[2]), clock[3].upper()
        if not (1 <= hour <= 12 and minute <= 59):
            continue
        if half == "P" and hour != 12:
            hour += 12
        if half == "A" and hour == 12:
            hour = 0
        return time(hour, minute)
    return None


_BILL = re.compile(r"\b(HCR|SCR|HJR|SJR|HJM|SJM|HP|SP|HR|SR|H|S)\s*(\d{1,4})\b", re.I)
_CANCEL = re.compile(r"\b(CANCEL(?:LED|ED)?|POSTPONED)\b", re.I)
_CHANGED = re.compile(r"\bAMENDED\b|\bREVISED\b", re.I)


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
class AgendaRef:
    url: str
    code: str
    name: str
    chamber_id: str | None
    day: date
    hint_time: time | None
    hint_status: str


@dataclass(frozen=True)
class HearingRef:
    code: str
    day: date
    starts_at: datetime
    chamber_id: str | None
    committee_name: str
    location: str | None
    status: str
    agenda_url: str
    items: tuple[BillId, ...]

    @property
    def source_key(self) -> str:
        place = "L" if self.chamber_id == LOWER else "U" if self.chamber_id == UPPER else "J"
        return f"{PREFIX}{self.day.isoformat()}:{_slug(self.code)}:{place}:{self.starts_at:%H%M}"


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


def _text(fragment: str) -> str:
    return " ".join(fragment.split())


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "committee"


def index_url(year: int) -> str:
    return f"{HOST}/sessioninfo/{year}/standingcommittees/"


def parse_committees(body: bytes, year: int) -> list[dict[str, str]]:
    """Each standing committee's session page."""
    text = body.decode("utf-8", "replace")
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for href, found_year, code in _COMMITTEE.findall(text):
        if found_year != str(year) or code in seen:
            continue
        seen.add(code)
        out.append({"url": urljoin(HOST, href), "code": code})
    return out


def committee_name(body: bytes) -> tuple[str, str | None]:
    """(the committee's printed name, its chamber) from a committee page's title."""
    text = body.decode("utf-8", "replace")
    found = _TITLE.search(text)
    if found is None:
        raise ShapeChanged("a committee page has no title")
    name = " ".join(found[2].split())
    upper = name.upper()
    chamber = None
    if upper.startswith("HOUSE"):
        chamber = LOWER
    elif upper.startswith("SENATE"):
        chamber = UPPER
    return name, chamber


def parse_agendas(body: bytes, code: str, name: str, chamber: str | None) -> list[AgendaRef]:
    """Every non-empty meeting agenda a committee page links."""
    text = body.decode("utf-8", "replace")
    out: list[AgendaRef] = []
    for href in _AGENDA.findall(text):
        url = urljoin(HOST, href.replace("&amp;", "&"))
        found = _FILE.search(url.rsplit("/", 1)[-1])
        if found is None:
            continue
        rest = found[5].lower()
        if "no_meeting" in rest or "no-meeting" in rest:
            continue
        day = date(2000 + int(found[1]), int(found[2]), int(found[3]))
        hint = _HINT_TIME.search(rest)
        at: time | None = None
        if hint is not None:
            hour = int(hint[1])
            if hint[3].upper() == "PM" and hour != 12:
                hour += 12
            if hint[3].upper() == "AM" and hour == 12:
                hour = 0
            at = time(hour, int(hint[2]))
        status = "cancelled" if "cancel" in rest else "scheduled"
        out.append(
            AgendaRef(
                url=url,
                code=code,
                name=name,
                chamber_id=chamber,
                day=day,
                hint_time=at,
                hint_status=status,
            )
        )
    return out


def parse_agenda(body: bytes, ref: AgendaRef) -> HearingRef:
    """One agenda PDF's meeting."""
    try:
        reader = pypdf.PdfReader(io.BytesIO(body))
        text = " ".join((page.extract_text() or "") for page in reader.pages)
    except Exception as e:  # noqa: BLE001 - a broken PDF is a logged failure, not a guess
        raise ShapeChanged(f"agenda PDF: {type(e).__name__}: {e}") from e
    flat = re.sub(r"\s+", "", text)
    found = _DATE.search(flat)
    if found is None:
        day = ref.day
    else:
        day = date(int(found[4]), _MONTHS[found[2].title()], int(found[3]))
    at = clock_time(flat) or ref.hint_time or time(0, 0)
    room = _ROOM.search(text)
    status = ref.hint_status
    if _CANCEL.search(text):
        status = "cancelled"
    elif _CHANGED.search(text) and status != "cancelled":
        status = "changed"
    seen: dict[str, BillId] = {}
    for kind, number in _BILL.findall(text):
        bill = BillId(kind.upper(), int(number))
        seen.setdefault(bill.identifier, bill)
    return HearingRef(
        code=ref.code,
        day=day,
        starts_at=datetime.combine(day, at, ZONE),
        chamber_id=ref.chamber_id,
        committee_name=ref.name,
        location=room[1] if room else None,
        status=status,
        agenda_url=ref.url,
        items=tuple(seen.values()),
    )


def _meeting(ref: HearingRef, today: date) -> Meeting:
    status = ref.status
    if status == "scheduled" and ref.day < today:
        status = "held"
    return Meeting(
        source_key=ref.source_key,
        session_identifier=str(ref.day.year),
        chamber_id=ref.chamber_id,
        committee_code=None,
        committee_name=ref.committee_name,
        kind="joint_committee" if ref.chamber_id is None else "committee",
        starts_at=ref.starts_at,
        location=ref.location,
        status=status,
        agenda_url=ref.agenda_url,
        title=ref.committee_name,
        items=tuple(
            Item(bill=b, item_kind="public_hearing", description=b.identifier) for b in ref.items
        ),
    )


def _state(value: dict[str, Any]) -> dict[str, Any]:
    return {
        "raw": dict(value.get("raw") or {}),
        "list": value.get("list"),
        "index": int(value.get("index") or 0),
        "checked_at": value.get("checked_at"),
    }


def _store(ctx: RunContext, state: dict[str, Any], name: str, url: str, part: Any) -> None:
    digest = hashlib.sha1(url.encode()).hexdigest()[:12]
    # Compared without the stylesheet's per-request ?ver= (decision 0975).
    if volatile.changed(state["raw"], url, HEARINGS_SOURCE, part.body):
        ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"{name}/{digest}"), (part,)))


def _agenda(ctx: RunContext, state: dict[str, Any], ref: AgendaRef) -> HearingRef | None:
    try:
        part = fast.get_part(ctx.client, "agenda", ref.url)
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": ref.url, "error": str(e)})
        return None
    _store(ctx, state, "agenda", ref.url, part)
    try:
        return parse_agenda(part.body, ref)
    except ShapeChanged as e:
        ctx.errors.append({"ref": ref.url, "error": str(e)})
        return None


def _commit(ctx: RunContext, refs: list[HearingRef], *, live: bool) -> None:
    for ref in refs:
        counts = commit_meeting(
            ctx.conn.cursor(),
            _meeting(ref, ctx.today),
            jurisdiction_id=ID,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=None,
            run_id=ctx.run_id,
            live=live,
        )
        for key, n in counts.items():
            ctx.counts[key] += n
        ctx.conn.commit()


def _discover_year(ctx: RunContext, state: dict[str, Any], year: int) -> list[AgendaRef]:
    out: list[AgendaRef] = []
    try:
        index = fast.get_part(ctx.client, f"index/{year}", index_url(year))
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": index_url(year), "error": str(e)})
        return out
    _store(ctx, state, f"index/{year}", index_url(year), index)
    for committee in parse_committees(index.body, year):
        try:
            page = fast.get_part(ctx.client, "committee", committee["url"])
        except fast.FetchFailed as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": committee["url"], "error": str(e)})
            continue
        _store(ctx, state, "committee", committee["url"], page)
        try:
            name, chamber = committee_name(page.body)
        except ShapeChanged as e:
            if parse_agendas(page.body, committee["code"], "", None):
                ctx.errors.append({"ref": committee["url"], "error": str(e)})
            else:
                ctx.counts["empty_committee_pages"] += 1
            continue
        out.extend(parse_agendas(page.body, committee["code"], name, chamber))
    return out


def run_live(ctx: RunContext, state: dict[str, Any]) -> None:
    live = ctx.kind == "live"
    refs = [
        ref
        for ref in _discover_year(ctx, state, ctx.today.year)
        if ctx.today - LOOKBACK <= ref.day <= ctx.today + LOOKAHEAD
    ]
    found = [hearing for ref in refs if (hearing := _agenda(ctx, state, ref)) is not None]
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
    save_cursor(ctx.conn, HEARINGS_SOURCE, ID, Cursor(state))


def _discover(ctx: RunContext, state: dict[str, Any]) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    for year in range(FLOOR.year, ctx.today.year + 1):
        for ref in _discover_year(ctx, state, year):
            if ref.day < FLOOR:
                continue
            found.append(
                {
                    "url": ref.url,
                    "code": ref.code,
                    "name": ref.name,
                    "chamber": ref.chamber_id or "",
                    "day": ref.day.isoformat(),
                    "time": ref.hint_time.strftime("%H:%M") if ref.hint_time else "",
                    "status": ref.hint_status,
                }
            )
    state["list"] = found
    state["index"] = 0
    save_cursor(ctx.conn, HEARINGS_SOURCE, ID, Cursor(state))
    return found


def run_backfill(ctx: RunContext, state: dict[str, Any]) -> None:
    notices: list[dict[str, str]] = state["list"] or []
    if state["list"] is None:
        notices = _discover(ctx, state)
    read = 0
    while state["index"] < len(notices) and read < BATCH:
        row = notices[state["index"]]
        ref = AgendaRef(
            url=row["url"],
            code=row["code"],
            name=row["name"],
            chamber_id=row["chamber"] or None,
            day=date.fromisoformat(row["day"]),
            hint_time=time.fromisoformat(row["time"]) if row["time"] else None,
            hint_status=row["status"],
        )
        hearing = _agenda(ctx, state, ref)
        if hearing is not None:
            _commit(ctx, [hearing], live=False)
        state["index"] += 1
        read += 1
        save_cursor(ctx.conn, HEARINGS_SOURCE, ID, Cursor(state))
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, ID, Cursor(state))


def run_cycle(
    conn: Any,
    client: Any,
    store: Any,
    *,
    kind: RunKind,
    now: datetime,
    today: date,
) -> Any:
    state = _state(load_cursor(conn, HEARINGS_SOURCE, ID).value)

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
        jurisdiction_id=ID,
        kind=kind,
        now=now,
        today=today,
        session=kind == "live",
        work=work,
    )


def run_hearings_live(conn: Any, client: Any, store: Any, *, now: datetime | None = None) -> Any:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, HEARINGS_SOURCE, ID).value
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=bool(cursor.get("list"))
        and int(cursor.get("index") or 0) < len(cursor.get("list") or []),
        checked_at=cursor.get("checked_at"),
        session=fast.in_session(conn, ID, today),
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
