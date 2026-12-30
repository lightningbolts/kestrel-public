"""Arkansas committee meetings from the General Assembly's meeting calendar (K-514, decision
0564).

`arkleg.state.ar.us/Calendars/Meetings?meetingStartDate=<day>&meetingEndDate=<day>` lists the
meetings of a date range: a day heading, then each meeting's time, committee, room and a link to
the official agenda PDF. The PDF names the measures and the room; its prose also names the
members and presenters, so only the bill numbers are kept (rule 11). The site is keyless and its
robots.txt allows every path (decision 0369).

The live step reads two weeks behind and four months ahead and cancels a future meeting that
leaves that list. The backfill walks the same calendar one week at a time from January 2025,
saving its cursor after each week. A past meeting is `held`; a `Meeting Cancelled` row is
`cancelled`, and a revised or moved row is `changed`.
"""

from __future__ import annotations

import hashlib
import html
import io
import re
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import pypdf

from kestrel_ingest.adapters.ar_arkleg.parse import BASE, SOURCE, TZ
from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline import volatile
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

AR = jurisdiction_id(BY_ABBR["ar"])
HEARINGS_SOURCE = f"{SOURCE}-hearings"
PREFIX = f"{SOURCE}:hearing:"
ZONE = ZoneInfo(TZ)
CALENDAR = f"{BASE}/Calendars/Meetings"
FLOOR = date(2025, 1, 1)
LOOKBACK = timedelta(days=14)
LOOKAHEAD = timedelta(days=120)
BATCH = 6  # weeks a backfill run reads before it saves and stops
LOWER, UPPER = "ar-lower", "ar-upper"

_HEADER = re.compile(
    r'class="row tableSectionHeader"[^>]*>.*?role="gridcell">\s*([^<]+?)\s*</div>', re.S
)
_TIME = re.compile(r"timeRow[^>]*>\s*<b>\s*(.*?)\s*</b>", re.S)
_CELL = re.compile(r'aria-colindex="2"[^>]*>(.*?)</div>', re.S)
_LINK = re.compile(r'<a href="(/Committees/Detail[^"]*)"[^>]*>(.*?)</a>', re.S)
_ANCHOR = re.compile(r'<a\b[^>]*href="(/Home/FTPDocument\?path=[^"]*)"[^>]*>(.*?)</a>', re.S | re.I)
_DIALOG = re.compile(r"<dialog\b.*?</dialog>", re.S | re.I)
_SUFFIX = re.compile(
    r"\s*-\s*(SENATE\s+AND\s+HOUSE|HOUSE\s+AND\s+SENATE|JOINT|SENATE|HOUSE)\s*$", re.I
)
_BILL = re.compile(r"\b(HB|SB|HJR|SJR|HCR|SCR|HR|SR)\s*0*(\d+)\b", re.I)
_CANCEL = re.compile(r"\bCANCEL", re.I)
_CHANGED = re.compile(r"\b(RESCHED\w*|CHANG\w*|MOVED|REVISED)\b", re.I)
_REVISED = re.compile(r"\bREVISED\b", re.I)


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
    day: date
    starts_at: datetime
    chamber_id: str | None
    committee_name: str
    location: str | None
    status: str
    agenda_url: str | None
    items: tuple[BillId, ...]
    key: str

    @property
    def source_key(self) -> str:
        return f"{PREFIX}{self.key}"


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


def calendar_url(start: date, end: date) -> str:
    return f"{CALENDAR}?meetingStartDate={start.isoformat()}&meetingEndDate={end.isoformat()}"


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _day(raw: str) -> date:
    try:
        return datetime.strptime(raw.strip(), "%A, %B %d, %Y").date()
    except ValueError as e:
        raise ShapeChanged(f"not a calendar day: {raw!r}") from e


def _clock(raw: str) -> time | None:
    m = re.search(r"(\d{1,2}):(\d{2})\s*([AP])M", raw, re.I)
    if m is None:
        return None
    hour, minute, half = int(m[1]), int(m[2]), m[3].lower()
    if half == "p" and hour != 12:
        hour += 12
    if half == "a" and hour == 12:
        hour = 0
    return time(hour, minute)


def _status(raw: str) -> str:
    if _CANCEL.search(raw):
        return "cancelled"
    if _CHANGED.search(raw):
        return "changed"
    return "scheduled"


def _committee(raw: str) -> tuple[str, str | None]:
    """(the printed name without its chamber suffix, the chamber the suffix names)."""
    name = " ".join(raw.split())
    suffix = _SUFFIX.search(name)
    chamber: str | None = None
    if suffix is not None:
        word = " ".join(suffix[1].upper().split())
        if "BOTH" not in word and word not in {"SENATE AND HOUSE", "HOUSE AND SENATE"}:
            chamber = LOWER if word == "HOUSE" else UPPER if word == "SENATE" else None
        name = name[: suffix.start()].strip()
    if chamber is None:
        upper = name.upper()
        if "JOINT" in upper or "JBC" in upper or upper.startswith("ALC"):
            chamber = None
        elif "SENATE" in upper and "HOUSE" not in upper:
            chamber = UPPER
        elif "HOUSE" in upper and "SENATE" not in upper:
            chamber = LOWER
    return name, chamber


def _agenda(chunk: str) -> str | None:
    """The row's agenda PDF: the one document link whose own text says Agenda."""
    for href, text in _ANCHOR.findall(chunk):
        if "agenda" in _text(text).lower():
            return urljoin(BASE, html.unescape(href))
    return None


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "committee"


def parse_schedule(body: bytes) -> list[HearingRef]:
    """Every meeting of a calendar page, in date and time order."""
    text = body.decode("utf-8", "replace")
    out: list[HearingRef] = []
    day: date | None = None
    for chunk in re.split(
        r'(?=<div class="row tableSectionHeader"|<div class="row tableRow")', text
    ):
        if chunk.startswith('<div class="row tableSectionHeader"'):
            found = _HEADER.search(chunk)
            if found is not None:
                day = _day(found[1])
            continue
        if not chunk.startswith('<div class="row tableRow"'):
            continue
        chunk = _DIALOG.sub("", chunk)
        clock = _TIME.search(chunk)
        cell = _CELL.search(chunk)
        if clock is None or cell is None or day is None:
            continue
        time_text = _text(clock[1])
        upper = time_text.upper()
        if "NO MEETING" in upper or not time_text:
            continue
        link = _LINK.search(cell[1])
        if link is None:  # a floor session or a caucus, not a committee meeting
            continue
        name_raw = _text(link[2])
        name, chamber = _committee(name_raw)
        if not name or "CAUCUS" in name.upper():  # a caucus is not a committee hearing
            continue
        rest = re.split(r"<br\s*/?>", cell[1], maxsplit=1)
        room_text = _text(rest[1]) if len(rest) > 1 else ""
        room: str | None = room_text.split("</div>")[0].strip() or None
        at = _clock(time_text) or time(0, 0)
        url = _agenda(chunk)
        place = "L" if chamber == LOWER else "U" if chamber == UPPER else "J"
        key = f"{day.isoformat()}:{place}:{_slug(name)}:{at:%H%M}"
        out.append(
            HearingRef(
                day=day,
                starts_at=datetime.combine(day, at, ZONE),
                chamber_id=chamber,
                committee_name=name,
                location=room,
                status=_status(time_text),
                agenda_url=url,
                items=(),
                key=key,
            )
        )
    return sorted(out, key=lambda r: (r.starts_at, r.key))


def parse_agenda(body: bytes) -> tuple[tuple[BillId, ...], bool]:
    """(the measures the agenda PDF names, whether the agenda says it was revised)."""
    try:
        reader = pypdf.PdfReader(io.BytesIO(body))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception as e:  # noqa: BLE001 - a broken PDF is a logged failure, not a guess
        raise ShapeChanged(f"agenda PDF: {type(e).__name__}: {e}") from e
    seen: dict[str, BillId] = {}
    for kind, number in _BILL.findall(text):
        bill = BillId(kind.upper(), int(number))
        seen.setdefault(bill.identifier, bill)
    return tuple(seen.values()), bool(_REVISED.search(text))


def _session(day: date) -> str:
    """The Open States session the meeting's bills number in: the odd year's regular session, the
    even year's fiscal session, or (in the interim) the prior regular session."""
    if day.year % 2:
        return str(day.year)
    if day.month in (4, 5):
        return f"{day.year}F"
    return str(day.year - 1)


def _meeting(ref: HearingRef, today: date) -> Meeting:
    status = ref.status
    if status == "scheduled" and ref.day < today:
        status = "held"
    return Meeting(
        source_key=ref.source_key,
        session_identifier=_session(ref.day),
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
        "next": value.get("next"),
        "checked_at": value.get("checked_at"),
    }


def _store(ctx: RunContext, state: dict[str, Any], name: str, url: str, part: Any) -> None:
    # Compared without the page's expiry time and form token (decision 0975).
    if volatile.changed(state["raw"], url, HEARINGS_SOURCE, part.body):
        ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, name), (part,)))


def _read_calendar(
    ctx: RunContext, state: dict[str, Any], start: date, end: date
) -> list[HearingRef]:
    url = calendar_url(start, end)
    part = fast.get_part(ctx.client, f"calendar/{start}", url)
    _store(ctx, state, f"calendar/{start.isoformat()}", url, part)
    return parse_schedule(part.body)


def _read_agendas(
    ctx: RunContext, state: dict[str, Any], refs: list[HearingRef]
) -> list[HearingRef]:
    out: list[HearingRef] = []
    for ref in refs:
        if ref.agenda_url is None:
            out.append(ref)
            continue
        try:
            part = fast.get_part(ctx.client, "agenda", ref.agenda_url)
        except fast.FetchFailed as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": ref.source_key, "error": str(e)})
            out.append(ref)
            continue
        digest = hashlib.sha1(ref.agenda_url.encode()).hexdigest()[:12]
        _store(ctx, state, f"agenda/{digest}", ref.agenda_url, part)
        try:
            items, revised = parse_agenda(part.body)
        except ShapeChanged as e:
            ctx.errors.append({"ref": ref.agenda_url, "error": str(e)})
            out.append(ref)
            continue
        status = "changed" if revised and ref.status == "scheduled" else ref.status
        out.append(replace(ref, items=items, status=status))
    return out


def _commit(ctx: RunContext, refs: list[HearingRef], *, live: bool) -> None:
    for ref in refs:
        counts = commit_meeting(
            ctx.conn.cursor(),
            _meeting(ref, ctx.today),
            jurisdiction_id=AR,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=None,
            run_id=ctx.run_id,
            live=live,
        )
        for name, n in counts.items():
            ctx.counts[name] += n
        ctx.conn.commit()


def run_live(ctx: RunContext, state: dict[str, Any]) -> None:
    live = ctx.kind == "live"
    start, end = ctx.today - LOOKBACK, ctx.today + LOOKAHEAD
    try:
        found = _read_agendas(ctx, state, _read_calendar(ctx, state, start, end))
    except (ShapeChanged, fast.FetchFailed) as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": "hearings", "error": f"{type(e).__name__}: {e}"})
        return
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
        for name, n in counts.items():
            ctx.counts[name] += n
    ctx.conn.commit()
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, AR, Cursor(state))


def run_backfill(ctx: RunContext, state: dict[str, Any]) -> None:
    if state["next"] is None:
        state["next"] = FLOOR.isoformat()
        save_cursor(ctx.conn, HEARINGS_SOURCE, AR, Cursor(state))
    read = 0
    while read < BATCH:
        start = date.fromisoformat(str(state["next"]))
        if start > ctx.today:
            break
        end = min(start + timedelta(days=6), ctx.today)
        try:
            found = _read_agendas(ctx, state, _read_calendar(ctx, state, start, end))
        except (ShapeChanged, fast.FetchFailed) as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": f"hearings/{start}", "error": f"{type(e).__name__}: {e}"})
        else:
            _commit(ctx, found, live=False)
        state["next"] = (start + timedelta(days=7)).isoformat()
        read += 1
        save_cursor(ctx.conn, HEARINGS_SOURCE, AR, Cursor(state))
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, AR, Cursor(state))


def run_cycle(
    conn: Any,
    client: Any,
    store: Any,
    *,
    kind: RunKind,
    now: datetime,
    today: date,
) -> Any:
    state = _state(load_cursor(conn, HEARINGS_SOURCE, AR).value)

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
        jurisdiction_id=AR,
        kind=kind,
        now=now,
        today=today,
        session=kind == "live",
        work=work,
    )


def run_hearings_live(conn: Any, client: Any, store: Any, *, now: datetime | None = None) -> Any:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, HEARINGS_SOURCE, AR).value
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=bool(cursor.get("next")) and date.fromisoformat(str(cursor["next"])) <= today,
        checked_at=cursor.get("checked_at"),
        session=fast.in_session(conn, AR, today),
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
