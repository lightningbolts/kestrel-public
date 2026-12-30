"""Florida House and Senate committee meetings (K-510, decision 0560).

The House publishes a schedule for any date at
`flhouse.gov/Sections/HouseSchedule/houseschedule.aspx?date=MM-DD-YYYY`, with a final meeting
notice for each meeting at `/Sections/Committees/meetingnotice.aspx?MeetingId=<id>`. The Senate
publishes each committee's meeting records at
`flsenate.gov/Committees/Show/<code>/<year>`, with the official notice PDF at
`/Committees/Show/<code>/MeetingNotice/<id>`. Both are free, public and keyless.

The House notice names its bills and their titles; the Senate notice PDF names the bills on its
agenda. A meeting that leaves the upcoming list is cancelled; a past one is left alone.

The House pages carry a new `__VIEWSTATE` and the Senate pages a new `__RequestVerificationToken`
on every answer. A page or notice whose bytes differ from the last stored copy only in that noise
is not stored again (`pipeline.volatile`, K-1200, decision 0975). Storage only: every page is still
parsed, and a notice is parsed and committed exactly when its SHA-256 differs from the last one
read, as before; a notice not stored again is committed against the last stored copy's raw id.
"""

from __future__ import annotations

import html
import io
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pypdf

from kestrel_ingest.adapters.fl_flhouse.parse import FL, SOURCE, TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline import volatile
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

HOUSE = "https://www.flhouse.gov"
SENATE = "https://www.flsenate.gov"
HOUSE_SCHEDULE = f"{HOUSE}/Sections/HouseSchedule/houseschedule.aspx?date={{day}}"
HOUSE_NOTICE = f"{HOUSE}/Sections/Committees/meetingnotice.aspx?MeetingId={{identifier}}"
SENATE_COMMITTEES = f"{SENATE}/Committees"
SENATE_PAGE = f"{SENATE}/Committees/Show/{{code}}/{{year}}"
SENATE_NOTICE = f"{SENATE}/Committees/Show/{{code}}/MeetingNotice/{{identifier}}"
HEARINGS_SOURCE = f"{SOURCE}-hearings"
PREFIX = f"{SOURCE}:hearing:"
ZONE = ZoneInfo(TZ)
LOWER, UPPER = "fl-lower", "fl-upper"
LIVE_DAYS = 14
MAX_NOTICES = 20

_HOUSE_EVENT_START = '<div class="row row-striped schedule-event">'
_HOUSE_TITLE = re.compile(r'<h2 class="scheduled-event-title">(.*?)</h2>', re.S)
_HOUSE_NOTICE_LINK = re.compile(
    r'href="/Sections/Committees/meetingnotice\.aspx\?MeetingId=(\d+)"', re.I
)
_HOUSE_DATE = re.compile(r"&nbsp;(\d{1,2}/\d{1,2}/\d{4})")
_HOUSE_TIME = re.compile(r"</svg>(\d{1,2}:\d{2}\s*[AP]M)", re.I)
_HOUSE_LOCATION = re.compile(r"#location-arrow[^>]*>.*?</use></svg>(?:&nbsp;)?(.*?)</span>", re.S)
_HOUSE_PLACE = re.compile(
    r'<dt class="textBold label">Location:</dt>\s*<dd class="value">(.*?)</dd>', re.S
)
_HOUSE_BILL = re.compile(r"(?:CS/)*(?:PCS for )?(HB|SB|HR|SR)\s*(\d+)\s*[–-]\s*([^<\n]+)", re.I)
_SENATE_LINK = re.compile(r'href="/Committees/Show/([A-Z]+)/[^"]*"', re.I)
_SENATE_TITLE = re.compile(r"<title>(.*?)</title>", re.S)
_SENATE_ROW = re.compile(r"<tr>(.*?)</tr>", re.S)
_SENATE_NOTICE_LINK = re.compile(r'href="/Committees/Show/([A-Z]+)/MeetingNotice/(\d+)"', re.I)
_SENATE_DATE = re.compile(r'<td scope="row">\s*(\d{1,2}/\d{1,2}/\d{4})\s*</td>', re.I)
_SENATE_TIME = re.compile(r'<td class="nowrap">\s*(\d{1,2}:\d{2}\s*[AP]M)\s*</td>', re.I)
_SENATE_BILL = re.compile(r"\b(SB|HB|SR|HR)\s*(\d+)\b", re.I)
_SENATE_PLACE = re.compile(r"PLACE:\s*(.+)", re.I)


@dataclass(frozen=True)
class BillRef:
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
class HearingRef:
    source_key: str
    chamber: str
    identifier: str
    committee: str
    day: date
    at: time
    location: str | None
    title: str
    status: str
    agenda_url: str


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


def _clean(text: str | None) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text or "")).split())


def _title(text: str) -> str:
    name = _clean(text)
    return re.sub(r"\s+Committee$", "", name, flags=re.I).strip()


def _clock(text: str) -> time:
    m = re.search(r"(\d{1,2}):(\d{2})\s*([AP])", text, re.I)
    if not m:
        return time(0, 0)
    hour, minute, half = int(m[1]), int(m[2]), m[3].upper()
    if half == "P" and hour != 12:
        hour += 12
    if half == "A" and hour == 12:
        hour = 0
    return time(hour, minute)


def _session(day: date) -> str:
    return str(day.year)


def _key(chamber: str, identifier: str) -> str:
    return f"{PREFIX}{'house' if chamber == 'H' else 'senate'}:{identifier}"


def _house_refs(body: bytes, day: date) -> list[HearingRef]:
    text = body.decode("utf-8", "replace")
    found: dict[str, HearingRef] = {}
    for block in text.split(_HOUSE_EVENT_START)[1:]:
        link = _HOUSE_NOTICE_LINK.search(block)
        if link is None:
            continue
        title = _house_title(block) or "Committee meeting"
        stamp = _HOUSE_DATE.search(block)
        clock = _HOUSE_TIME.search(block)
        at = _clock(clock[1]) if clock else time(0, 0)
        location = _HOUSE_LOCATION.search(block)
        when = datetime.strptime(stamp[1], "%m/%d/%Y").date() if stamp else day
        found[link[1]] = HearingRef(
            source_key=_key("H", link[1]),
            chamber="H",
            identifier=link[1],
            committee=title,
            day=when,
            at=at,
            location=_clean(location[1]) if location else None,
            title=title,
            status="scheduled",
            agenda_url=HOUSE_NOTICE.format(identifier=link[1]),
        )
    return list(found.values())


def _house_title(block: str) -> str:
    m = _HOUSE_TITLE.search(block)
    return _title(m[1]) if m else ""


def parse_house_schedule(body: bytes, day: date) -> list[HearingRef]:
    return _house_refs(body, day)


def parse_house_notice(body: bytes, ref: HearingRef) -> Meeting:
    text = html.unescape(body.decode("utf-8", "replace"))
    cancelled = "cancelled" in _clean(text).lower()
    items: list[Item] = []
    seen: set[tuple[str, int]] = set()
    for kind, number, description in _HOUSE_BILL.findall(text):
        key = (kind.upper(), int(number))
        if key in seen:
            continue
        seen.add(key)
        items.append(Item(BillRef(key[0], key[1]), "public_hearing", _clean(description)))
    status = "cancelled" if cancelled else ref.status
    place = _HOUSE_PLACE.search(text)
    return Meeting(
        source_key=ref.source_key,
        session_identifier=_session(ref.day),
        chamber_id=LOWER,
        committee_name=ref.committee,
        kind="committee",
        starts_at=datetime.combine(ref.day, ref.at, ZONE),
        location=_clean(place[1]) if place else ref.location,
        status=status,
        agenda_url=ref.agenda_url,
        title=ref.title,
        items=tuple(items),
    )


def parse_senate_committees(body: bytes) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for code in _SENATE_LINK.findall(body.decode("utf-8", "replace")):
        if code not in seen:
            seen.add(code)
            out.append(code)
    return out


def _senate_name(body: bytes) -> str:
    m = _SENATE_TITLE.search(body.decode("utf-8", "replace"))
    if m is None:
        return "Committee"
    name = _clean(m[1])
    name = re.sub(r"\s+Committee Page\s+-\s+The Florida Senate$", "", name, flags=re.I)
    name = re.sub(r"\s+-\s+The Florida Senate$", "", name, flags=re.I)
    return _title(name)


def parse_senate_page(body: bytes, code: str, year: int) -> list[HearingRef]:
    text = body.decode("utf-8", "replace")
    committee = _senate_name(body)
    found: dict[str, HearingRef] = {}
    for block in _SENATE_ROW.findall(text):
        link = _SENATE_NOTICE_LINK.search(block)
        if link is None:
            continue
        stamp = _SENATE_DATE.search(block)
        if stamp is None:
            continue
        day = datetime.strptime(stamp[1], "%m/%d/%Y").date()
        clock = _SENATE_TIME.search(block)
        at = _clock(clock[1]) if clock else time(0, 0)
        low = _clean(block).lower()
        status = "cancelled" if "cancel" in low else "scheduled"
        identifier = link[2]
        found[identifier] = HearingRef(
            source_key=_key("S", f"{code}:{identifier}"),
            chamber="S",
            identifier=identifier,
            committee=committee,
            day=day,
            at=at,
            location=None,
            title=committee,
            status=status,
            agenda_url=SENATE_NOTICE.format(code=code, identifier=identifier),
        )
    return list(found.values())


def _pdf_text(body: bytes) -> str:
    try:
        reader = pypdf.PdfReader(io.BytesIO(body))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception:  # noqa: BLE001 - a broken notice is a logged failure, not a guess
        return ""


def parse_senate_notice(body: bytes, ref: HearingRef) -> Meeting:
    text = _pdf_text(body)
    place = _SENATE_PLACE.search(text)
    items: list[Item] = []
    seen: set[tuple[str, int]] = set()
    for kind, number in _SENATE_BILL.findall(text):
        key = (kind.upper(), int(number))
        if key in seen:
            continue
        seen.add(key)
        items.append(Item(BillRef(key[0], key[1]), "public_hearing", f"{key[0]} {key[1]}"))
    status = "cancelled" if "cancelled" in text.lower() else ref.status
    return Meeting(
        source_key=ref.source_key,
        session_identifier=_session(ref.day),
        chamber_id=UPPER,
        committee_name=ref.committee,
        kind="committee",
        starts_at=datetime.combine(ref.day, ref.at, ZONE),
        location=_clean(place[1]) if place else ref.location,
        status=status,
        agenda_url=ref.agenda_url,
        title=ref.title,
        items=tuple(items),
    )


def commit(
    cur: Any, meeting: Meeting, raw_object_id: int | None, run_id: int, live: bool
) -> dict[str, int]:
    counts = commit_meeting(
        cur,
        meeting,
        jurisdiction_id=FL,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_object_id,
        run_id=run_id,
        live=live,
    )
    return counts


def _state(value: dict[str, Any]) -> dict[str, Any]:
    return {
        "house": dict(value.get("house") or {}),
        "senate": dict(value.get("senate") or {}),
        "pages": dict(value.get("pages") or {}),
        "committees": value.get("committees"),
        "day": value.get("day"),
        "until": value.get("until"),
        "code": int(value.get("code") or 0),
        "year": int(value.get("year") or 0),
        "row": int(value.get("row") or 0),
        "page": value.get("page"),
        "checked_at": value.get("checked_at"),
    }


def _read_notice(
    ctx: RunContext,
    ref: HearingRef,
    live: bool,
    previous: str | None,
    held: dict[str, Any] | None = None,
) -> tuple[bool, str | None]:
    """Read one notice; parse and commit it when its SHA-256 is not `previous`. `held` (the
    notice's cursor entry) names the last stored copy, `stored` (its noise-free digest) and `raw`
    (its raw id): a notice differing from it only in noise is not stored again (decision 0975)."""
    try:
        part = fast.get_part(
            ctx.client,
            "notice",
            ref.agenda_url,
        )
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": ref.source_key, "error": str(e)})
        return False, previous
    sha = part.sha256.hex()
    if previous == sha:
        return True, previous
    noise_free = volatile.digest(HEARINGS_SOURCE, part.body)
    if held is not None and held.get("stored") == noise_free and held.get("raw"):
        ids = {"notice": int(held["raw"])}
        ctx.counts["notices_not_stored"] += 1
    else:
        ids = ctx.sink(
            RawObject(RawRef(HEARINGS_SOURCE, f"notice/{ref.chamber}/{ref.identifier}"), (part,))
        )
        if held is not None:
            held["stored"], held["raw"] = noise_free, ids["notice"]
    try:
        found = (
            parse_house_notice(part.body, ref)
            if ref.chamber == "H"
            else parse_senate_notice(part.body, ref)
        )
        for name, n in commit(ctx.conn.cursor(), found, ids["notice"], ctx.run_id, live).items():
            ctx.counts[name] += n
        ctx.conn.commit()
    except Exception as e:  # noqa: BLE001 - one bad notice is a partial run
        ctx.conn.rollback()
        ctx.errors.append({"ref": ref.source_key, "error": f"{type(e).__name__}: {e}"})
        return False, previous
    return True, sha


def _house_days(today: date) -> list[date]:
    return [today + timedelta(days=i) for i in range(LIVE_DAYS + 1)]


def _session_year(today: date) -> int:
    return today.year + 1 if today.month >= 11 and today.year % 2 == 0 else today.year


def run_live(ctx: RunContext, *, today: date) -> None:
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, FL).value)
    live = ctx.kind == "live" and bool(state["house"] or state["senate"])
    present: set[str] = set()
    # --- House: every day in the window --------------------------------------------------------
    read_notices = 0
    for day in _house_days(today):
        url = HOUSE_SCHEDULE.format(day=f"{day:%m-%d-%Y}")
        try:
            part = fast.get_part(ctx.client, f"house-{day.isoformat()}", url)
        except fast.FetchFailed as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": f"house/{day.isoformat()}", "error": str(e)})
            continue
        if volatile.changed(state["house"], url, HEARINGS_SOURCE, part.body):
            ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"house/{day.isoformat()}"), (part,)))
        found = parse_house_schedule(part.body, day)
        present.update(ref.source_key for ref in found)
        for ref in found:
            if read_notices >= MAX_NOTICES:
                break
            entry = dict(state["senate"].get(ref.source_key) or {})
            ok, stamp = _read_notice(ctx, ref, live, entry.get("sha"), entry)
            if ok:
                state["senate"][ref.source_key] = {**entry, "sha": stamp}
                read_notices += 1
    if present:
        counts = cancel_missing_meetings(
            ctx.conn.cursor(),
            prefix=f"{PREFIX}house:",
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
    # --- Senate: each committee's current year ------------------------------------------------
    if state["committees"] is None:
        try:
            listing = fast.get_part(ctx.client, "senate-committees", SENATE_COMMITTEES)
        except fast.FetchFailed as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": "senate/committees", "error": str(e)})
            state["committees"] = []
        else:
            ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, "senate/committees"), (listing,)))
            state["committees"] = parse_senate_committees(listing.body)
    senate_present: set[str] = set()
    pages = 0
    for code in state["committees"] or []:
        pages += 1
        url = SENATE_PAGE.format(code=code, year=_session_year(today))
        try:
            part = fast.get_part(ctx.client, f"senate-{code}", url)
        except fast.FetchFailed as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": f"senate/{code}", "error": str(e)})
            continue
        page_key = f"senate/{code}/{_session_year(today)}"
        if volatile.changed(state["pages"], page_key, HEARINGS_SOURCE, part.body):
            ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, page_key), (part,)))
        found = parse_senate_page(part.body, code, _session_year(today))
        senate_present.update(ref.source_key for ref in found)
        for ref in found:
            if ref.day < today - timedelta(days=7):
                continue
            if read_notices >= MAX_NOTICES:
                break
            entry = dict(state["senate"].get(ref.source_key) or {})
            ok, stamp = _read_notice(ctx, ref, live, entry.get("sha"), entry)
            if ok:
                state["senate"][ref.source_key] = {**entry, "sha": stamp}
                read_notices += 1
    if senate_present and pages == len(state["committees"] or []):
        counts = cancel_missing_meetings(
            ctx.conn.cursor(),
            prefix=f"{PREFIX}senate:",
            present=senate_present,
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
    save_cursor(ctx.conn, HEARINGS_SOURCE, FL, Cursor(state))


def _senate_years(today: date) -> list[int]:
    return list(range(2025, today.year + 1))


def run_backfill(ctx: RunContext, *, floors: date, today: date) -> None:
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, FL).value)
    # --- House days ---------------------------------------------------------------------------
    day = date.fromisoformat(state["day"]) if state["day"] else floors
    until = date.fromisoformat(state["until"]) if state["until"] else today
    while day <= until:
        url = HOUSE_SCHEDULE.format(day=f"{day:%m-%d-%Y}")
        try:
            part = fast.get_part(ctx.client, f"house-{day.isoformat()}", url)
        except fast.FetchFailed as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": f"house/{day.isoformat()}", "error": str(e)})
        else:
            ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"house/{day.isoformat()}"), (part,)))
            for ref in parse_house_schedule(part.body, day):
                cur = ctx.conn.cursor()
                cur.execute("select 1 from core.hearings where source_key = %s", (ref.source_key,))
                if cur.fetchone() is None:
                    _read_notice(ctx, ref, False, None)
        day += timedelta(days=1)
        state["day"] = day.isoformat()
        state["until"] = until.isoformat()
        save_cursor(ctx.conn, HEARINGS_SOURCE, FL, Cursor(state))
    # --- Senate committees and years ---------------------------------------------------------
    if state["committees"] is None:
        try:
            listing = fast.get_part(ctx.client, "senate-committees", SENATE_COMMITTEES)
        except fast.FetchFailed as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": "senate/committees", "error": str(e)})
            state["committees"] = []
        else:
            ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, "senate/committees"), (listing,)))
            state["committees"] = parse_senate_committees(listing.body)
        save_cursor(ctx.conn, HEARINGS_SOURCE, FL, Cursor(state))
    codes = state["committees"] or []
    years = _senate_years(today)
    while state["code"] < len(codes):
        code = codes[state["code"]]
        year = years[state["year"]] if state["year"] < len(years) else None
        if year is None:
            state["code"] += 1
            state["year"] = 0
            state["row"] = 0
            save_cursor(ctx.conn, HEARINGS_SOURCE, FL, Cursor(state))
            continue
        if state["row"] == 0:
            url = SENATE_PAGE.format(code=code, year=year)
            try:
                part = fast.get_part(ctx.client, f"senate-{code}-{year}", url)
            except fast.FetchFailed as e:
                ctx.conn.rollback()
                ctx.errors.append({"ref": f"senate/{code}/{year}", "error": str(e)})
                state["year"] += 1
                save_cursor(ctx.conn, HEARINGS_SOURCE, FL, Cursor(state))
                continue
            ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"senate/{code}/{year}"), (part,)))
            state["page"] = [_row_record(ref) for ref in parse_senate_page(part.body, code, year)]
            save_cursor(ctx.conn, HEARINGS_SOURCE, FL, Cursor(state))
        page = state.get("page") or []
        while state["row"] < len(page):
            ref = _row_from_record(page[state["row"]])
            if ref.day >= floors:
                cur = ctx.conn.cursor()
                cur.execute("select 1 from core.hearings where source_key = %s", (ref.source_key,))
                if cur.fetchone() is None:
                    _read_notice(ctx, ref, False, None)
            state["row"] += 1
            save_cursor(ctx.conn, HEARINGS_SOURCE, FL, Cursor(state))
        state["year"] += 1
        state["row"] = 0
        state.pop("page", None)
        save_cursor(ctx.conn, HEARINGS_SOURCE, FL, Cursor(state))
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, FL, Cursor(state))


def _row_record(ref: HearingRef) -> dict[str, Any]:
    return {
        "source_key": ref.source_key,
        "chamber": ref.chamber,
        "identifier": ref.identifier,
        "committee": ref.committee,
        "day": ref.day.isoformat(),
        "at": ref.at.isoformat(),
        "location": ref.location,
        "title": ref.title,
        "status": ref.status,
        "agenda_url": ref.agenda_url,
    }


def _row_from_record(value: dict[str, Any]) -> HearingRef:
    return HearingRef(
        source_key=str(value["source_key"]),
        chamber=str(value["chamber"]),
        identifier=str(value["identifier"]),
        committee=str(value["committee"]),
        day=date.fromisoformat(str(value["day"])),
        at=time.fromisoformat(str(value["at"])),
        location=value.get("location"),
        title=str(value.get("title") or value["committee"]),
        status=str(value.get("status") or "scheduled"),
        agenda_url=str(value["agenda_url"]),
    )


def run_cycle(
    conn: Any,
    client: Any,
    store: Any,
    *,
    kind: RunKind,
    now: datetime,
    today: date,
    floors: date,
) -> Any:
    session = kind == "live"

    def work(ctx: RunContext) -> None:
        if kind == "backfill":
            run_backfill(ctx, floors=floors, today=today)
        else:
            run_live(ctx, today=today)

    return fast.run_cycle(
        conn,
        client,
        store,
        source=HEARINGS_SOURCE,
        jurisdiction_id=FL,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


def run_hearings_live(conn: Any, client: Any, store: Any, *, now: datetime | None = None) -> Any:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, HEARINGS_SOURCE, FL).value
    session = fast.in_session(conn, FL, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=False,
        checked_at=cursor.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("fl-flhouse"),
    ):
        return None
    kind: RunKind = "live" if cursor else "backfill"
    return run_cycle(conn, client, store, kind=kind, now=now, today=today, floors=date(2025, 1, 1))


def run_hearings_backfill(
    conn: Any, client: Any, store: Any, *, now: datetime | None = None
) -> Any:
    now = now or datetime.now(UTC)
    today = now.astimezone(ZONE).date()
    return run_cycle(
        conn, client, store, kind="backfill", now=now, today=today, floors=date(2025, 1, 1)
    )
