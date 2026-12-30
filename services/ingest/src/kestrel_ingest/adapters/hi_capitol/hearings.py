"""Hawaii committee hearings from the Legislature's own hearing notices (K-514, decision 0564).

Two official, keyless pages on `data.capitol.hawaii.gov` (the host the bill adapter reads,
decision 0173):

* `session/upcominghearingsfiltered.aspx` is the live list: one row per upcoming hearing with
  its date and start time, committee code, room, chamber and a link to the official notice.
* `sessions/session<year>/hearingnotices/` is the archive: every notice file the Legislature
  still publishes, back through the session. Each notice names the committee, date, time, place,
  chamber and the measures on its agenda.

A notice's prose names the members and presenters, so only the committee, place and bill numbers
are kept (rule 11). The live step reads the upcoming list and cancels a future hearing that leaves
it. The backfill walks the archive from January 2025, one notice at a time, saving its cursor.
A past notice is `held`; a `DEFER`/`CANCELLED` notice is `cancelled`, and a revised one `changed`.
"""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time
from typing import Any
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.hi_capitol import endpoints
from kestrel_ingest.adapters.hi_capitol.parse import HI, SOURCE, TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.openstates.numbering import year_key_session
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

HOST = endpoints.HOST
HEARINGS_SOURCE = f"{SOURCE}-hearings"
PREFIX = f"{SOURCE}:hearing:"
ZONE = ZoneInfo(TZ)
UPCOMING = f"{HOST}/session/upcominghearingsfiltered.aspx"
FLOOR = date(2025, 1, 1)
BATCH = 8  # notices a backfill run reads before it saves and stops
LOWER, UPPER = "hi-lower", "hi-upper"

_MONTHS = {
    m: i
    for i, m in enumerate(
        "January February March April May June July August September October November"
        " December".split(),
        1,
    )
}
_MONTHS.update({m[:3]: i for m, i in list(_MONTHS.items())})
_ROW = re.compile(
    r'MainContent_GridView2_LabelDate_(\d+)"[^>]*>\s*(.*?)\s*</span>.*?'
    r'LabelCommittee_\1"[^>]*>\s*(.*?)\s*</span>.*?'
    r'LabelRoom_\1"[^>]*>(.*?)</span>.*?'
    r'LabelEnteredBy_\1"[^>]*>\s*(.*?)\s*</span>.*?'
    r'HyperLink2_\1"[^>]*href="([^"]+)"',
    re.S,
)
_DATE_TIME = re.compile(
    r"([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(\d{4})\s+(\d{1,2}):(\d{2})\s*([AP])M", re.I
)
_NOTICE_DATE = re.compile(
    r"DATE:\s*(?:[A-Za-z]+,?\s+)?([A-Za-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})", re.I
)
_TIME = re.compile(r"TIME:\s*(.*?)(?:PLACE:|$)", re.I | re.S)
_CLOCK = re.compile(r"(\d{1,2}):(\d{2})\s*([ap])\.?m\.?", re.I)
_PLACE = re.compile(r"PLACE:\s*(.*?)(?:A live stream|PHOTO ID|HOURS:)", re.I | re.S)
_ROOM = re.compile(r"(?:Conference\s+)?Room\s+[\w-]+", re.I)
_COMMITTEE = re.compile(
    r"COMMITTEES?\s+ON\s+([A-Z][A-Z0-9 &,'\-\.]+?)"
    r"(?=\s+(?:Rep\.|Senator|NOTICE|DATE|TIME|PLACE|A live|$))"
)
_SESSION = re.compile(r"(?:REGULAR\s+)?SESSION\s+OF\s+(\d{4})", re.I)
_BILL = re.compile(r"\b(HB|SB|HCR|SCR|HR|SR|HJR|SJR)\s*0*(\d+)\b", re.I)
_DIRECTORY = re.compile(
    r"(\d{1,2}/\d{1,2}/\d{4})\s+(\d{1,2}:\d{2}\s*[AP]M)\s+(\d+)\s+"
    r'<A HREF="([^"]+)">([^<]+)</A>',
    re.I,
)
_NOTICE_NAME = re.compile(r"^HEARING_(.+?)_(\d{2})-(\d{2})-(\d{2})", re.I)
_CANCEL = re.compile(r"\b(DEFERRED|CANCELLED|CANCELED|POSTPONED)\b", re.I)
_REVISED = re.compile(r"\bREVISED\b|\bAMENDED\s+NOTICE\b", re.I)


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
    code: str
    day: date
    starts_at: datetime
    chamber_id: str | None
    committee_name: str
    location: str | None
    status: str
    agenda_url: str | None
    items: tuple[BillId, ...]

    @property
    def key(self) -> str:
        place = "L" if self.chamber_id == LOWER else "U" if self.chamber_id == UPPER else "J"
        return f"{self.day.isoformat()}:{place}:{_slug(self.code)}:{self.starts_at:%H%M}"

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


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "hearing"


def _day(month: str, day: str, year: str) -> date:
    number = _MONTHS.get(month.title())
    if number is None:
        raise ShapeChanged(f"not a month: {month!r}")
    return date(int(year), number, int(day))


def _clock(raw: str) -> time | None:
    m = _CLOCK.search(raw)
    if m is None:
        return None
    hour, minute, half = int(m[1]), int(m[2]), m[3].lower()
    if half == "p" and hour != 12:
        hour += 12
    if half == "a" and hour == 12:
        hour = 0
    return time(hour, minute)


def _chamber(head: str, row: str = "") -> str | None:
    """The chamber a notice's own heading names. Both a House and a Senate committee (a joint or
    conference meeting) give None."""
    upper = head.upper()
    house = "HOUSE OF REPRESENTATIVES" in upper or row.upper() == "H"
    senate = "THE SENATE" in upper or "KA AHA KENEKOA" in upper or row.upper() == "S"
    if house and senate:
        return None
    if house:
        return LOWER
    if senate:
        return UPPER
    return None


def _session_identifier(day: date) -> str:
    try:
        return year_key_session("hi", day.year, "HB")
    except (KeyError, ValueError):
        return str(day.year)


def _is_index(name: str) -> bool:
    filename = name.rsplit("/", 1)[-1].lower()
    return "summary" in filename or "index" in filename


def parse_upcoming(body: bytes) -> list[HearingRef]:
    """The live list's rows. The notice's own page fills the committee name and bills."""
    text = body.decode("utf-8", "replace")
    out: list[HearingRef] = []
    for _number, at_raw, code, room, chamber, href in _ROW.findall(text):
        found = _DATE_TIME.search(_text(at_raw))
        if found is None:
            continue
        day = _day(found[1], found[2], found[3])
        hour, minute, half = int(found[4]), int(found[5]), found[6].lower()
        if half == "p" and hour != 12:
            hour += 12
        if half == "a" and hour == 12:
            hour = 0
        place = {"H": LOWER, "S": UPPER}.get(_text(chamber).upper())
        out.append(
            HearingRef(
                code=_text(code),
                day=day,
                starts_at=datetime.combine(day, time(hour, minute), ZONE),
                chamber_id=place,
                committee_name=_text(code),
                location=_text(room) or None,
                status="scheduled",
                agenda_url=urljoin(HOST, html.unescape(href)),
                items=(),
            )
        )
    return out


def parse_notice(body: bytes, filename: str) -> HearingRef:
    """One notice page: its committee, date, time, place, chamber and measures."""
    text = _text(body.decode("utf-8", "replace"))
    name = _NOTICE_NAME.match(filename)
    if name is None:
        raise ShapeChanged(f"not a hearing notice file name: {filename!r}")
    code = name[1].replace("_", "-").upper()
    committees = [" ".join(m.split()) for m in _COMMITTEE.findall(text)]
    committee = committees[0] if committees else code
    found = _NOTICE_DATE.search(text)
    if found is None:
        raise ShapeChanged(f"notice {filename} with no date")
    day = _day(found[1], found[2], found[3])
    time_found = _TIME.search(text)
    clock = _clock(time_found[1]) if time_found is not None else None
    at = clock or time(0, 0)
    place_found = _PLACE.search(text)
    place = " ".join(place_found[1].split()) if place_found else ""
    room = _ROOM.search(place)
    location = room[0] if room else (place[:200] or None)
    status = "scheduled"
    if "DEFER" in filename.upper() or _CANCEL.search(text):
        status = "cancelled"
    elif _REVISED.search(text[:600]):
        status = "changed"
    seen: dict[str, BillId] = {}
    for kind, number in _BILL.findall(text):
        bill = BillId(kind.upper(), int(number))
        seen.setdefault(bill.identifier, bill)
    return HearingRef(
        code=code,
        day=day,
        starts_at=datetime.combine(day, at, ZONE),
        chamber_id=_chamber(text[:1200]),
        committee_name=committee,
        location=location,
        status=status,
        agenda_url=None,
        items=tuple(seen.values()),
    )


def parse_directory(body: bytes) -> list[tuple[str, str]]:
    """(file name, URL) of every hearing notice in an archive listing, newest last."""
    text = body.decode("utf-8", "replace")
    out: list[tuple[str, str]] = []
    for _day, _clock, _size, href, name in _DIRECTORY.findall(text):
        lower = name.lower()
        if not lower.startswith("hearing_") or not lower.endswith(".htm"):
            continue
        if _is_index(name):
            continue
        out.append((name, urljoin(HOST, html.unescape(href))))
    return out


def directory_url(year: int) -> str:
    return f"{HOST}/sessions/session{year}/hearingnotices/"


def _meeting(ref: HearingRef, today: date) -> Meeting:
    status = ref.status
    if status == "scheduled" and ref.day < today:
        status = "held"
    return Meeting(
        source_key=ref.source_key,
        session_identifier=_session_identifier(ref.day),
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
    if state["raw"].get(url) != part.sha256.hex():
        ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"{name}/{digest}"), (part,)))
        state["raw"][url] = part.sha256.hex()


def _notice(ctx: RunContext, state: dict[str, Any], name: str, url: str) -> HearingRef | None:
    try:
        part = fast.get_part(ctx.client, "notice", url)
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": url, "error": str(e)})
        return None
    _store(ctx, state, "notice", url, part)
    try:
        return replace(parse_notice(part.body, name), agenda_url=url)
    except ShapeChanged as e:
        ctx.errors.append({"ref": url, "error": str(e)})
        return None


def _commit(ctx: RunContext, refs: list[HearingRef], *, live: bool) -> None:
    for ref in refs:
        counts = commit_meeting(
            ctx.conn.cursor(),
            _meeting(ref, ctx.today),
            jurisdiction_id=HI,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=None,
            run_id=ctx.run_id,
            live=live,
        )
        for key, n in counts.items():
            ctx.counts[key] += n
        ctx.conn.commit()


def run_live(ctx: RunContext, state: dict[str, Any]) -> None:
    live = ctx.kind == "live"
    try:
        part = fast.get_part(ctx.client, "upcoming", UPCOMING)
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": "hearings/upcoming", "error": str(e)})
        return
    _store(ctx, state, "upcoming", UPCOMING, part)
    rows = parse_upcoming(part.body)
    found: list[HearingRef] = []
    for row in rows:
        if row.agenda_url is None or _is_index(row.agenda_url):
            # A summary or index file is not a notice (K-899): keep the list's row, read nothing.
            found.append(row)
            continue
        notice = _notice(ctx, state, row.agenda_url.rsplit("/", 1)[-1], row.agenda_url)
        found.append(
            row
            if notice is None
            else HearingRef(
                code=row.code,
                day=notice.day,
                starts_at=notice.starts_at,
                chamber_id=notice.chamber_id,
                committee_name=notice.committee_name,
                location=notice.location,
                status=notice.status,
                agenda_url=row.agenda_url,
                items=notice.items,
            )
        )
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
    save_cursor(ctx.conn, HEARINGS_SOURCE, HI, Cursor(state))


def discover(ctx: RunContext, state: dict[str, Any]) -> None:
    found: list[list[str]] = []
    for year in range(FLOOR.year, ctx.today.year + 1):
        try:
            part = fast.get_part(ctx.client, f"directory/{year}", directory_url(year))
        except fast.FetchFailed as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": directory_url(year), "error": str(e)})
            continue
        _store(ctx, state, f"directory/{year}", directory_url(year), part)
        for name, url in parse_directory(part.body):
            found.append([name, url])
    state["list"] = found
    state["index"] = 0
    save_cursor(ctx.conn, HEARINGS_SOURCE, HI, Cursor(state))


def run_backfill(ctx: RunContext, state: dict[str, Any]) -> None:
    if state["list"] is None:
        discover(ctx, state)
    notices: list[list[str]] = state["list"] or []
    read = 0
    while state["index"] < len(notices) and read < BATCH:
        name, url = notices[state["index"]]
        ref = None if _is_index(name) else _notice(ctx, state, name, url)
        if ref is not None and ref.day >= FLOOR:
            _commit(ctx, [ref], live=False)
        state["index"] += 1
        read += 1
        save_cursor(ctx.conn, HEARINGS_SOURCE, HI, Cursor(state))
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, HI, Cursor(state))


def run_cycle(
    conn: Any,
    client: Any,
    store: Any,
    *,
    kind: RunKind,
    now: datetime,
    today: date,
) -> Any:
    state = _state(load_cursor(conn, HEARINGS_SOURCE, HI).value)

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
        jurisdiction_id=HI,
        kind=kind,
        now=now,
        today=today,
        session=kind == "live",
        work=work,
    )


def run_hearings_live(conn: Any, client: Any, store: Any, *, now: datetime | None = None) -> Any:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, HEARINGS_SOURCE, HI).value
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=bool(cursor.get("list"))
        and int(cursor.get("index") or 0) < len(cursor.get("list") or []),
        checked_at=cursor.get("checked_at"),
        session=fast.in_session(conn, HI, today),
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
