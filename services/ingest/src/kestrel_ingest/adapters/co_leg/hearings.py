"""Colorado committee meetings (K-512, decision 0562).

The General Assembly's Schedule page (`leg.colorado.gov/schedule`) gives every upcoming
committee meeting with its day, time, room, committee and agenda link
(`/agenda/committee/<id>`). The agenda page names the measures. That is the live source.

Each committee's page (`/committees/<session>/<kind>/<slug>`) has a "Committee Activity" menu of
every meeting it still lists; each meeting's staff summary
(`/committee_meeting_summary/<id>`) gives the date, start time, room, committee and the hearing
items with their measures. That is the backfill, back to January 2025. There is no API: the
meeting list is a form's select, and the summary is the page the form would show.

The summary's prose names the staff and members who spoke; only the measures and the item text
are read (rule 11). A summary page is the record that a meeting happened, so a past meeting from
it is `held`; the live schedule only says `scheduled`, `changed` or `cancelled`.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.co_leg import parse
from kestrel_ingest.adapters.co_leg.parse import CO
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline import volatile
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

SOURCE = parse.SOURCE
TZ = parse.TZ
HEARINGS_SOURCE = f"{SOURCE}-hearings"
PREFIX = f"{SOURCE}:hearing:"
BASE = "https://leg.colorado.gov"
SCHEDULE = f"{BASE}/schedule"
COMMITTEES = f"{BASE}/committees"
ZONE = ZoneInfo(TZ)
FLOOR = date(2025, 1, 1)
BATCH = 12  # meetings a backfill run reads before it saves and stops
MAX_COMMITTEES = 80

_DAY = re.compile(r'<h3 class="text-center">\s*([A-Za-z]{3}) ([A-Za-z]{3})\s+(\d{1,2}), (\d{4})')
_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
_COMMITTEE = re.compile(r'href="(/committees/[^"]+)"[^>]*>(.*?)</a>', re.S)
_AGENDA = re.compile(r'href="(/agenda/committee/[^"]+)"')
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
_DATE = re.compile(r"Date\s+(\d{2})/(\d{2})/(\d{4})", re.I)
_TIME = re.compile(r"Time\s+(\d{1,2}):(\d{2}):(\d{2})\s*([AP])M", re.I)
_PLACE = re.compile(r"Place\s+(.+?)\s+(?:This Meeting|Hearing Items|$)", re.I)
_HEAD = re.compile(
    r"(HOUSE|SENATE|JOINT COMMITTEE)\s+COMMITTEE ON\s+(.+?)\s+"
    r"(?:Date|Attendance|Time|Place)\b",
    re.I,
)
_SUMMARY_BILL = re.compile(
    r"\b(HB|SB|HR|SR|HJR|SJR|HCR|SCR|HM|SM|HJM|SJM)(\d{2})([A-Z]?)-0*(\d{1,4})\b", re.I
)
_SHORT_BILL = re.compile(r"\b(HB|SB|HR|SR|HJR|SJR|HCR|SCR|HM|SM|HJM|SJM)\s+0*(\d{1,4})\b", re.I)
_CLOCK = re.compile(r"(\d{1,2}):(\d{2})\s*([AP])M", re.I)
_CANCEL = re.compile(r"\b(cancel(?:led|ed)?|postponed)\b", re.I)
_CHANGED = re.compile(r"\b(rescheduled|changed|revised)\b", re.I)
_MONTHS = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}


@dataclass(frozen=True)
class HearingRef:
    day: date
    committee: str
    chamber_id: str | None
    starts_at: datetime
    location: str | None
    status: str
    agenda_url: str | None
    title: str
    items: tuple[parse.BillId, ...]
    key: str  # a stable part unique to this meeting

    @property
    def week(self) -> date:
        return self.day - timedelta(days=self.day.weekday())

    @property
    def source_key(self) -> str:
        return f"{PREFIX}{self.week.isoformat()}:{self.key}"


@dataclass(frozen=True)
class Item:
    bill: parse.BillId | None
    item_kind: str
    description: str
    removed: bool = False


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


def _clean(text: str) -> str:
    return " ".join(parse.clean(text).split())


def _chamber(url: str) -> str | None:
    if "/house/" in url:
        return parse.LOWER
    if "/senate/" in url:
        return parse.UPPER
    return None


def _clock(raw: str, *, seconds: bool = False) -> tuple[time, str]:
    m = _CLOCK.search(raw)
    if m is None:
        return time(0, 0), raw.strip()
    hour, minute, half = int(m[1]), int(m[2]), m[3].lower()
    if half == "p" and hour != 12:
        hour += 12
    if half == "a" and hour == 12:
        hour = 0
    return time(hour, minute), ""


def _status(text: str) -> str:
    if _CANCEL.search(text):
        return "cancelled"
    if _CHANGED.search(text):
        return "changed"
    return "scheduled"


def _bills(text: str, fallback_year: int) -> tuple[parse.BillId, ...]:
    out: list[parse.BillId] = []
    seen: set[str] = set()
    for kind, yy, letter, number in _SUMMARY_BILL.findall(text):
        raw = f"{kind.upper()}{yy}{letter}-{int(number):04d}"
        try:
            bill = parse.parse_bill_id(raw)
        except parse.ShapeChanged:
            continue
        if bill.identifier not in seen:
            seen.add(bill.identifier)
            out.append(bill)
    for kind, number in _SHORT_BILL.findall(text):
        raw = f"{kind.upper()}{fallback_year % 100:02d}-{int(number):04d}"
        try:
            bill = parse.parse_bill_id(raw)
        except parse.ShapeChanged:
            continue
        if bill.identifier not in seen:
            seen.add(bill.identifier)
            out.append(bill)
    return tuple(out)


def _meeting_key(committee: str, starts_at: datetime) -> str:
    """The same key for the live schedule and a backfill summary of one meeting."""
    normal = " ".join(committee.lower().split())
    minute = starts_at.replace(second=0, microsecond=0)
    digest = hashlib.sha1(f"{normal}|{minute.isoformat()}".encode()).hexdigest()[:12]
    return f"meeting-{digest}"


def parse_schedule(body: bytes) -> list[HearingRef]:
    """The Schedule page's upcoming meetings."""
    text = body.decode("utf-8", "replace")
    headings = [(m.start(), m) for m in _DAY.finditer(text)]
    if not headings:
        raise parse.ShapeChanged("a schedule page with no day headings")
    out: list[HearingRef] = []
    for start, heading in headings:
        day = date(int(heading[4]), _MONTHS[heading[2]], int(heading[3]))
        following = next((s for s, _ in headings if s > start), len(text))
        section = text[heading.end() : following]
        for row in _ROW.findall(section):
            link = _COMMITTEE.search(row)
            if link is None:
                continue
            agenda = _AGENDA.search(row)
            cells = [_clean(c) for c in _CELL.findall(row)]
            at, extra = _clock(cells[0]) if cells else (time(0, 0), "")
            location = cells[2] if len(cells) > 2 else None
            committee = _clean(link[2])
            if not committee:
                continue
            url = urljoin(BASE, link[1])
            status = _status(row)
            key = _meeting_key(committee, datetime.combine(day, at, ZONE))
            out.append(
                HearingRef(
                    day=day,
                    committee=committee,
                    chamber_id=_chamber(url),
                    starts_at=datetime.combine(day, at, ZONE),
                    location=location,
                    status=status,
                    agenda_url=urljoin(BASE, agenda[1]) if agenda else None,
                    title=committee,
                    items=(),
                    key=key,
                )
            )
    return out


def parse_agenda(body: bytes, fallback_year: int) -> tuple[tuple[parse.BillId, ...], str]:
    """(bills, status) from an agenda page."""
    text = _clean(body.decode("utf-8", "replace"))
    status = "cancelled" if _CANCEL.search(text) else "scheduled"
    return _bills(text, fallback_year), status


def parse_summary(body: bytes, meeting_id: str) -> HearingRef:
    """One committee's staff summary page."""
    page = body.decode("utf-8", "replace")
    text = _clean(page)
    head = _HEAD.search(text)
    if head is None:
        raise parse.ShapeChanged(f"summary {meeting_id} with no committee heading")
    kind = head[1].upper()
    committee = head[2].strip(" .")
    chamber = parse.LOWER if kind == "HOUSE" else parse.UPPER if kind == "SENATE" else None
    found = _DATE.search(text)
    if found is None:
        raise parse.ShapeChanged(f"summary {meeting_id} with no date")
    day = date(int(found[3]), int(found[1]), int(found[2]))
    clock = _TIME.search(text)
    at = time(0, 0)
    if clock is not None:
        hour, minute, second, half = int(clock[1]), int(clock[2]), int(clock[3]), clock[4].lower()
        if half == "p" and hour != 12:
            hour += 12
        if half == "a" and hour == 12:
            hour = 0
        at = time(hour, minute, second)
    place = _PLACE.search(text)
    location = place[1].strip() if place else None
    items_text = text.split("Hearing Items", 1)[1] if "Hearing Items" in text else text
    bills = _bills(items_text, day.year)
    return HearingRef(
        day=day,
        committee=committee,
        chamber_id=chamber,
        starts_at=datetime.combine(day, at, ZONE),
        location=location,
        status="held",
        agenda_url=f"{BASE}/committee_meeting_summary/{meeting_id}",
        title=committee,
        items=bills,
        key=_meeting_key(committee, datetime.combine(day, at, ZONE)),
    )


def parse_committees(body: bytes) -> list[str]:
    text = body.decode("utf-8", "replace")
    seen: list[str] = []
    for url in re.findall(r'href="(/committees/[^"]+)"', text):
        full = urljoin(BASE, url)
        if full not in seen and "/committees/" in full and full != COMMITTEES:
            seen.append(full)
    return seen[:MAX_COMMITTEES]


def parse_activity(body: bytes, committee: str, chamber: str | None) -> list[dict[str, Any]]:
    """The meeting ids and days in a committee page's activity menu."""
    text = body.decode("utf-8", "replace")
    out: list[dict[str, Any]] = []
    for m in re.finditer(r'<option[^>]*value="(\d+)"[^>]*>(\d{2})/(\d{2})/(\d{4})</option>', text):
        day = date(int(m[4]), int(m[2]), int(m[3]))
        out.append({"id": m[1], "day": day.isoformat()})
    return out


def meeting(ref: HearingRef) -> Meeting:
    return Meeting(
        source_key=ref.source_key,
        session_identifier=f"{ref.day.year}A",
        chamber_id=ref.chamber_id,
        committee_code=None,
        committee_name=ref.committee,
        kind="joint_committee" if ref.chamber_id is None else "committee",
        starts_at=ref.starts_at,
        location=ref.location,
        status=ref.status,
        agenda_url=ref.agenda_url,
        title=ref.title,
        items=tuple(
            Item(bill=b, item_kind="public_hearing", description=b.identifier) for b in ref.items
        ),
    )


def _state(value: dict[str, Any]) -> dict[str, Any]:
    return {
        "schedules": dict(value.get("schedules") or {}),
        "agendas": dict(value.get("agendas") or {}),
        "summaries": dict(value.get("summaries") or {}),
        "committees": value.get("committees"),
        "index": int(value.get("index") or 0),
        "meeting": int(value.get("meeting") or 0),
        "checked_at": value.get("checked_at"),
    }


def _read_agenda(ctx: RunContext, ref: HearingRef, state: dict[str, Any]) -> HearingRef:
    if ref.agenda_url is None:
        return ref
    try:
        part = fast.get_part(ctx.client, "agenda", ref.agenda_url)
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": ref.source_key, "error": str(e)})
        return ref
    sha = part.sha256.hex()
    # Compared without the page's per-request csrf-token (decision 0975).
    if volatile.changed(state["agendas"], ref.agenda_url, HEARINGS_SOURCE, part.body):
        ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"agenda/{sha[:20]}"), (part,)))
    bills, status = parse_agenda(part.body, ref.day.year)
    if status != "scheduled":
        ref = replace(ref, status=status)
    return replace(ref, items=bills)


def run_live(ctx: RunContext) -> None:
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, CO).value)
    live = ctx.kind == "live" and bool(state["schedules"])
    try:
        part = fast.get_part(ctx.client, "schedule", SCHEDULE)
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": "hearings/schedule", "error": str(e)})
        return
    if volatile.changed(state["schedules"], "page", HEARINGS_SOURCE, part.body):
        ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, "schedule"), (part,)))
    try:
        found = parse_schedule(part.body)
    except Exception as e:  # noqa: BLE001 - one bad page is a partial run
        ctx.conn.rollback()
        ctx.errors.append({"ref": "hearings/schedule", "error": f"{type(e).__name__}: {e}"})
        return
    for ref in found:
        ref = _read_agenda(ctx, ref, state)
        counts = commit_meeting(
            ctx.conn.cursor(),
            meeting(ref),
            jurisdiction_id=CO,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=None,
            run_id=ctx.run_id,
            live=live,
        )
        for name, n in counts.items():
            ctx.counts[name] += n
        ctx.conn.commit()
    for week in sorted({ref.week for ref in found}):
        counts = cancel_missing_meetings(
            ctx.conn.cursor(),
            prefix=f"{PREFIX}{week.isoformat()}:",
            present={r.source_key for r in found if r.week == week},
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
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, CO, Cursor(state))


def discover(ctx: RunContext, state: dict[str, Any]) -> None:
    try:
        part = fast.get_part(ctx.client, "committees", COMMITTEES)
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": "committees", "error": str(e)})
        return
    ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, "committees"), (part,)))
    committees: list[dict[str, Any]] = []
    for url in parse_committees(part.body):
        try:
            page = fast.get_part(ctx.client, "committee", url)
        except fast.FetchFailed as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": url, "error": str(e)})
            continue
        key = hashlib.sha1(url.encode()).hexdigest()[:12]
        ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"committee/{key}"), (page,)))
        text = page.body.decode("utf-8", "replace")
        head = re.search(r"<h2[^>]*>(.*?)</h2>", text, re.S)
        chamber = _chamber(url)
        try:
            activities = parse_activity(page.body, "", chamber)
        except Exception:  # noqa: BLE001 - a page with no activity menu is skipped
            continue
        committees.append(
            {
                "name": _clean(head[1]) if head else url.rsplit("/", 1)[-1],
                "chamber": chamber,
                "url": url,
                "meetings": activities,
            }
        )
    state["committees"] = committees
    state["index"], state["meeting"] = 0, 0
    save_cursor(ctx.conn, HEARINGS_SOURCE, CO, Cursor(state))


def run_backfill(ctx: RunContext) -> None:
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, CO).value)
    if state["committees"] is None:
        discover(ctx, state)
    committees: list[dict[str, Any]] = state["committees"] or []
    read = 0
    while state["index"] < len(committees) and read < BATCH:
        committee = committees[state["index"]]
        meetings: list[dict[str, Any]] = committee.get("meetings") or []
        while state["meeting"] < len(meetings) and read < BATCH:
            row = meetings[state["meeting"]]
            day = date.fromisoformat(row["day"])
            if day >= FLOOR:
                url = f"{BASE}/committee_meeting_summary/{row['id']}"
                try:
                    part = fast.get_part(ctx.client, "summary", url)
                except fast.FetchFailed as e:
                    ctx.conn.rollback()
                    ctx.errors.append({"ref": url, "error": str(e)})
                else:
                    if volatile.changed(state["summaries"], url, HEARINGS_SOURCE, part.body):
                        ctx.sink(
                            RawObject(RawRef(HEARINGS_SOURCE, f"summary/{row['id']}"), (part,))
                        )
                    try:
                        ref = parse_summary(part.body, row["id"])
                    except Exception as e:  # noqa: BLE001 - one bad summary is a partial run
                        ctx.conn.rollback()
                        ctx.errors.append({"ref": url, "error": f"{type(e).__name__}: {e}"})
                    else:
                        counts = commit_meeting(
                            ctx.conn.cursor(),
                            meeting(ref),
                            jurisdiction_id=CO,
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
            state["meeting"] += 1
            save_cursor(ctx.conn, HEARINGS_SOURCE, CO, Cursor(state))
        if state["meeting"] >= len(meetings):
            state["index"] += 1
            state["meeting"] = 0
            save_cursor(ctx.conn, HEARINGS_SOURCE, CO, Cursor(state))
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, CO, Cursor(state))


def run_cycle(
    conn: Any,
    client: Any,
    store: Any,
    *,
    kind: RunKind,
    now: datetime,
    today: date,
) -> Any:
    session = kind == "live"

    def work(ctx: RunContext) -> None:
        if kind == "backfill":
            run_backfill(ctx)
        else:
            run_live(ctx)

    return fast.run_cycle(
        conn,
        client,
        store,
        source=HEARINGS_SOURCE,
        jurisdiction_id=CO,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


def run_hearings_live(conn: Any, client: Any, store: Any, *, now: datetime | None = None) -> Any:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, HEARINGS_SOURCE, CO).value
    session = fast.in_session(conn, CO, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=False,
        checked_at=cursor.get("checked_at"),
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
