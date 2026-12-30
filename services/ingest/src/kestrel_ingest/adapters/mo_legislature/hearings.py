"""Missouri committee hearings (K-512, decision 0562).

Two official, keyless pages:

* The House's `documents.house.mo.gov/xml/<code>-UpcomingHearingList.XML` (code 271 for the 2027
  session) lists every hearing still ahead: committee, room, date, time, the notice's own id,
  its status and progress, and, when the agenda names them, `HearingBill` rows.
* The Senate's `www.senate.mo.gov/HearingsSchedule/hrings.htm` lists the Senate's and joint
  hearings with the committee, date, time, room and agenda text; an agenda line that names a
  measure is linked by bill identity.

Neither chamber keeps a past hearing schedule: the House's `AllHearings.aspx` and the Senate's
`hrings.htm` are both the list still ahead, and a hearing leaves them when its day passes. The
live step therefore stores upcoming meetings and a meeting that drops from the list before its
day is cancelled. The backfill reads the same two pages from January 2025 forward, so it stores
whatever is still posted; Missouri history accumulates from the merge date, not before it. This
is recorded in decision 0562.

The House host asks for a 20 second crawl delay; `PoliteClient` reads it. The Senate page and
the House XML are read at that pace.
"""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.mo_legislature import endpoints as ep
from kestrel_ingest.adapters.mo_legislature import parse
from kestrel_ingest.adapters.mo_legislature.endpoints import MO, SOURCE, TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

HEARINGS_SOURCE = f"{SOURCE}-hearings"
PREFIX = f"{SOURCE}:hearing:"
SENATE = "https://www.senate.mo.gov/HearingsSchedule/hrings.htm"
ZONE = ZoneInfo(TZ)
FLOOR = date(2025, 1, 1)
_MONTHS = {
    m: i
    for i, m in enumerate(
        "January February March April May June July August September October November "
        "December".split(),
        1,
    )
}
_MONTH3 = {m[:3]: i for m, i in _MONTHS.items()}
_BILL = re.compile(r"\b(SB|SJR|SCR|SR|SRM|HB|HJR|HCR|HR)\s*0*(\d{1,4})\b", re.I)
_TIME = re.compile(r"(\d{1,2}):(\d{2})\s*([AP])\.?M\.?", re.I)
_CANCEL = re.compile(r"\bcancel(?:led|ed)?\b", re.I)
_CHANGED = re.compile(r"\bamended\b|\brevised\b|\bchanged\b", re.I)
_SENATE_ENTRY = re.compile(r"<a\s+style='text-decoration: none;'\s+'name=\d+'>", re.I)


@dataclass(frozen=True)
class HearingRef:
    chamber: str  # 'house' or 'senate'
    committee: str
    chamber_id: str | None
    starts_at: datetime
    location: str | None
    status: str
    agenda_url: str | None
    title: str
    bills: tuple[parse.BillRef, ...]
    key: str

    @property
    def week(self) -> date:
        return self.starts_at.date() - timedelta(days=self.starts_at.date().weekday())

    @property
    def source_key(self) -> str:
        if not self.key:
            return (
                f"{PREFIX}{self.chamber}:{hashlib.sha1(self.committee.encode()).hexdigest()[:12]}"
            )
        return f"{PREFIX}{self.chamber}:{self.key}"


@dataclass(frozen=True)
class Item:
    bill: parse.BillRef | None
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


def house_url(day: date) -> str:
    return ep.house_hearings_url(ep.session_year(day))


def _xml(body: bytes) -> ET.Element:
    try:
        root = ET.fromstring(body)
    except ET.ParseError as e:
        raise parse.ShapeChanged(f"hearing list is not XML: {e}") from e
    if root.tag != "ROOT":
        raise parse.ShapeChanged(f"hearing list root {root.tag}")
    return root


def _t(el: ET.Element, name: str) -> str:
    return " ".join((el.findtext(name) or "").split())


def _chamber(name: str, chair: str = "") -> str | None:
    if name.lower().startswith("joint"):
        return None
    low = chair.lower()
    if low == "house":
        return ep.LOWER
    if low == "senate":
        return ep.UPPER
    return ep.LOWER


def _clock(raw: str) -> time:
    m = _TIME.search(raw)
    if m is None:
        return time(0, 0)
    hour, minute, half = int(m[1]), int(m[2]), m[3].lower()
    if half == "p" and hour != 12:
        hour += 12
    if half == "a" and hour == 12:
        hour = 0
    return time(hour, minute)


def _bills(text: str) -> tuple[parse.BillRef, ...]:
    out: list[parse.BillRef] = []
    seen: set[str] = set()
    for kind, number in _BILL.findall(text):
        try:
            ref = parse.bill_ref(f"{kind.upper()} {int(number)}")
        except parse.ShapeChanged:
            continue
        if ref.identifier not in seen:
            seen.add(ref.identifier)
            out.append(ref)
    return tuple(out)


def parse_house(body: bytes) -> list[HearingRef]:
    root = _xml(body)
    out: list[HearingRef] = []
    for h in root.iter("HearingInfo"):
        raw_day = _t(h, "HearingDate")
        try:
            day = datetime.strptime(raw_day, "%m/%d/%Y").date()
        except ValueError as e:
            raise parse.ShapeChanged(f"hearing date {raw_day!r}") from e
        name = _t(h, "CommitteeName") or "Committee"
        at = _clock(_t(h, "HearingTime"))
        status = "cancelled" if _CANCEL.search(_t(h, "HearingStatus")) else "scheduled"
        text = " ".join((_t(h, "Comments"), name, _t(h, "HearingLocation")))
        bills = _bills(text)
        for b in h.iter("HearingBill"):
            try:
                ref = parse.bill_ref(f"{_t(b, 'BillType')}{_t(b, 'BillNumber')}")
            except parse.ShapeChanged:
                continue
            if ref not in bills:
                bills += (ref,)
        hid = _t(h, "HearingID")
        out.append(
            HearingRef(
                chamber="house",
                committee=name,
                chamber_id=_chamber(name, _t(h, "CommitteeChairChamber")),
                starts_at=datetime.combine(day, at, ZONE),
                location=_t(h, "HearingLocation") or None,
                status=status,
                agenda_url=f"https://house.mo.gov/NoticeDetails{hid}" if hid else None,
                title=name,
                bills=bills,
                key=hid or f"{day.isoformat()}-{at.isoformat()}",
            )
        )
    return out


def _year(month: int, day: int, today: date) -> int:
    for year in (today.year, today.year + 1, today.year - 1):
        candidate = date(year, month, day)
        if -40 <= (candidate - today).days <= 200:
            return year
    return today.year


def parse_senate(body: bytes, today: date) -> list[HearingRef]:
    text = body.decode("utf-8", "replace")
    starts = [m.start() for m in _SENATE_ENTRY.finditer(text)]
    if not starts:
        if "Hearing Schedule" in text:
            return []
        raise parse.ShapeChanged("a Senate hearing page with no entries")
    out: list[HearingRef] = []
    for i, start in enumerate(starts):
        block = text[start : starts[i + 1] if i + 1 < len(starts) else len(text)]
        committee_m = re.search(r"Committee:\s*<a[^>]*>(.*?)</a>", block, re.I | re.S) or re.search(
            r"Committee:\s*([^<]+)", block, re.I
        )
        if committee_m is None:
            continue
        committee = " ".join(re.sub(r"<[^>]+>", " ", committee_m[1]).split())
        day_m = re.search(
            r"Date:</b>(?:&nbsp;)*\s*([A-Za-z]+),\s*([A-Za-z]+)\s+(\d{1,2})", block, re.I
        )
        if day_m is None:
            continue
        day = date(
            _year(_MONTHS[day_m[2].capitalize()], int(day_m[3]), today),
            _MONTHS[day_m[2].capitalize()],
            int(day_m[3]),
        )
        time_m = re.search(r"Time:</b>(?:&nbsp;)*\s*([^<]+)", block, re.I)
        at = _clock(time_m[1] if time_m else "")
        loc_m = re.search(r"Room:</b>(?:&nbsp;)*\s*([^<]+)", block, re.I)
        location = " ".join(loc_m[1].split()) if loc_m else None
        status = (
            "cancelled"
            if _CANCEL.search(block)
            else ("changed" if "Amended" in block or _CHANGED.search(block) else "scheduled")
        )
        plain = " ".join(re.sub(r"<[^>]+>", " ", block).split())
        bills = _bills(plain)
        key = hashlib.sha1(
            f"{committee}|{datetime.combine(day, at, ZONE).isoformat()}".encode()
        ).hexdigest()[:12]
        out.append(
            HearingRef(
                chamber="senate",
                committee=committee,
                chamber_id=_chamber(committee, "Senate"),
                starts_at=datetime.combine(day, at, ZONE),
                location=location,
                status=status,
                agenda_url=SENATE,
                title=committee,
                bills=bills,
                key=key,
            )
        )
    return out


def _dedupe(found: list[HearingRef]) -> list[HearingRef]:
    """One row for a meeting both chambers list: keyed by committee and start time. The first
    source's row keeps the key; a changed status or a measure the other names is merged in."""
    out: dict[tuple[str, datetime], HearingRef] = {}
    for ref in found:
        key = (" ".join(ref.committee.lower().split()), ref.starts_at)
        held = out.get(key)
        if held is None:
            out[key] = ref
            continue
        bills = held.bills + tuple(b for b in ref.bills if b not in held.bills)
        status = "changed" if "changed" in (held.status, ref.status) else held.status
        out[key] = replace(held, bills=bills, status=status)
    return list(out.values())


def meeting(ref: HearingRef, today: date) -> Meeting:
    return Meeting(
        source_key=ref.source_key,
        session_identifier=str(ep.session_year(ref.starts_at.date())),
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
            Item(bill=b, item_kind="public_hearing", description=b.identifier) for b in ref.bills
        ),
    )


def _state(value: dict[str, Any]) -> dict[str, Any]:
    return {
        "house": value.get("house"),
        "senate": value.get("senate"),
        "done": bool(value.get("done")),
        "checked_at": value.get("checked_at"),
    }


def _read(ctx: RunContext, state: dict[str, Any], today: date) -> list[HearingRef]:
    found: list[HearingRef] = []
    try:
        house = fast.get_part(ctx.client, "house-hearings", house_url(today))
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": "hearings/house", "error": str(e)})
    else:
        sha = house.sha256.hex()
        if state["house"] != sha:
            ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, "house"), (house,)))
            state["house"] = sha
        try:
            found += parse_house(house.body)
        except Exception as e:  # noqa: BLE001 - one bad page is a partial run
            ctx.conn.rollback()
            ctx.errors.append({"ref": "hearings/house", "error": f"{type(e).__name__}: {e}"})
    try:
        senate = fast.get_part(ctx.client, "senate-hearings", SENATE)
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": "hearings/senate", "error": str(e)})
    else:
        sha = senate.sha256.hex()
        if state["senate"] != sha:
            ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, "senate"), (senate,)))
            state["senate"] = sha
        try:
            found += parse_senate(senate.body, today)
        except Exception as e:  # noqa: BLE001 - one bad page is a partial run
            ctx.conn.rollback()
            ctx.errors.append({"ref": "hearings/senate", "error": f"{type(e).__name__}: {e}"})
    return found


def run_live(ctx: RunContext, today: date) -> None:
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, MO).value)
    live = ctx.kind == "live" and bool(state["house"] or state["senate"])
    found = _dedupe(_read(ctx, state, today))
    for ref in found:
        counts = commit_meeting(
            ctx.conn.cursor(),
            meeting(ref, today),
            jurisdiction_id=MO,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=None,
            run_id=ctx.run_id,
            live=live,
        )
        for name, n in counts.items():
            ctx.counts[name] += n
    ctx.conn.commit()
    for chamber in ("house", "senate"):
        keys = {r.source_key for r in found if r.chamber == chamber}
        if not keys and not any(r.chamber == chamber for r in found):
            continue
        counts = cancel_missing_meetings(
            ctx.conn.cursor(),
            prefix=f"{PREFIX}{chamber}:",
            present=keys,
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
    save_cursor(ctx.conn, HEARINGS_SOURCE, MO, Cursor(state))


def run_backfill(ctx: RunContext, today: date) -> None:
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, MO).value)
    if state["done"]:
        state["checked_at"] = ctx.now.isoformat()
        save_cursor(ctx.conn, HEARINGS_SOURCE, MO, Cursor(state))
        return
    found = _dedupe(_read(ctx, state, today))
    for ref in found:
        counts = commit_meeting(
            ctx.conn.cursor(),
            meeting(ref, today),
            jurisdiction_id=MO,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=None,
            run_id=ctx.run_id,
            live=False,
        )
        for name, n in counts.items():
            ctx.counts[name] += n
    ctx.conn.commit()
    state["done"] = True
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, MO, Cursor(state))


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
            run_backfill(ctx, today)
        else:
            run_live(ctx, today)

    return fast.run_cycle(
        conn,
        client,
        store,
        source=HEARINGS_SOURCE,
        jurisdiction_id=MO,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


def run_hearings_live(conn: Any, client: Any, store: Any, *, now: datetime | None = None) -> Any:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, HEARINGS_SOURCE, MO).value
    session = fast.in_session(conn, MO, today) or fast.prefiling(conn, MO, today)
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
