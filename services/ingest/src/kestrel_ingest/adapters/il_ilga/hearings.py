"""Illinois committee hearings (K-510, decision 0560).

The House and Senate publish a committee hearing schedule at `/House/Schedules` and
`/Senate/Schedules` (the Today, Week and Month tabs are rendered in the page), each committee
keeps a Hearings page at `/Committees/Hearings/<id>` with every hearing it still lists, and a
hearing detail page gives the date, room, bills and any cancellation. All are free, public and
keyless; the site asks for a 10 second crawl delay, which `PoliteClient` reads from its
robots.txt.

The schedule is the live source; the committee pages are the backfill. The detail page names
each bill (`DocTypeID=HB&DocNum=1072`), which is linked by bill identity. The source is not
read as an API: `/API/...` is disallowed by robots.txt, so the HTML pages are used.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.il_ilga.parse import IL, SOURCE, TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

SCHEDULE = {
    "H": "https://www.ilga.gov/House/Schedules",
    "S": "https://www.ilga.gov/Senate/Schedules",
}
COMMITTEES = {
    "H": "https://www.ilga.gov/House/Committees",
    "S": "https://www.ilga.gov/Senate/Committees",
}
HEARINGS = {
    "H": "https://www.ilga.gov/House/Committees/Hearings/{committee}",
    "S": "https://www.ilga.gov/Senate/Committees/Hearings/{committee}",
}
CHAMBER = {"H": "il-lower", "S": "il-upper"}
CHAMBER_NAME = {"H": "house", "S": "senate"}
HEARINGS_SOURCE = f"{SOURCE}-hearings"
PREFIX = f"{SOURCE}:hearing:"
ZONE = ZoneInfo(TZ)
MAX_DETAILS = 8  # detail pages a live run reads; the rest wait for the next start

_ROW = re.compile(r"<tr>(.*?)</tr>", re.S)
_DETAIL = re.compile(
    r'href="(https://ilga\.gov/(House|Senate)/hearings/details/(\d+)/(\d+))"', re.I
)
_BOLD = re.compile(r'<span class="fw-bold">(.*?)</span>', re.S)
_STATUS = re.compile(r'<span id="status-\d+"[^>]*>(.*?)</span>', re.S)
_SUBJECT = re.compile(r'<span class="fw-bold">Subject Matter:</span>\s*<span>(.*?)</span>', re.S)
_COMMITTEE_LINK = re.compile(r'href="/House/Committees/Members/(\d+)"[^>]*>(.*?)</a>', re.S | re.I)
_COMMITTEE_LINK_S = re.compile(
    r'href="/Senate/Committees/Members/(\d+)"[^>]*>(.*?)</a>', re.S | re.I
)
_STAMP = re.compile(r"(\d{1,2}/\d{1,2}/\d{4})\s+(\d{1,2}:\d{2}\s*[AP]M)", re.I)
_BILL = re.compile(r"DocTypeID=([A-Z]+)&(?:amp;)?DocNum=(\d+)", re.I)
_DATE_FIELD = re.compile(r'<span class="fw-bold">Date:\s*</span>\s*(.*?)</td>', re.S)
_LOCATION_FIELD = re.compile(r'<span class="fw-bold">Location:\s*</span>\s*(.*?)</td>', re.S)


@dataclass(frozen=True)
class BillRef:
    bill_type: str
    base_number: int

    @property
    def identifier(self) -> str:
        return f"{self.bill_type}{self.base_number}"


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
    committee_id: str
    hearing_id: str
    committee: str
    day: date
    at: time
    location: str | None
    title: str
    status: str
    detail_url: str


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


def _committee(text: str) -> str:
    name = _clean(text)
    name = re.sub(r"\s*-\s*$", "", name)
    name = re.sub(r"\s+Committee$", "", name, flags=re.I)
    return name.strip(" -")


def _session(day: date) -> str:
    return f"{104 + (day.year - 2025) // 2}th"


def _key(chamber: str, hearing_id: str) -> str:
    return f"{PREFIX}{CHAMBER_NAME[chamber]}:{hearing_id}"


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


def _status(text: str) -> str:
    low = _clean(text).lower()
    if "cancel" in low:
        return "cancelled"
    if "chang" in low:
        return "changed"
    return "scheduled"


def _parse_row(block: str, chamber: str, committee: str = "") -> HearingRef | None:
    link = _DETAIL.search(block)
    if link is None:
        return None
    stamp = _STAMP.search(_clean(block))
    if stamp is None:
        return None
    day = datetime.strptime(stamp[1], "%m/%d/%Y").date()
    at = _clock(stamp[2])
    bold = _BOLD.search(block)
    if bold is not None:
        head = _clean(bold[1])
        m = re.match(r"\d{1,2}/\d{1,2}/\d{4}\s+\d{1,2}:\d{2}\s*[AP]M\s*-\s*(.+)$", head, re.I)
        if m:
            committee = _committee(m[1])
    if not committee:
        committee = "Committee"
    status_text = _STATUS.search(block)
    status = _status(status_text[1]) if status_text and _clean(status_text[1]) else "scheduled"
    if not status_text:
        status = _status(block) if "**** Changed ****" in block else "scheduled"
    # The room is the second cell on a committee page, or in the first cell before the
    # subject on the schedule page.
    cells = [_clean(cell) for cell in re.findall(r"<td[^>]*>(.*?)</td>", block, re.S)]
    location = None
    if len(cells) >= 2 and cells[1] and cells[1] != "Details":
        location = cells[1]
    if location is None and cells:
        m = re.search(r"Room\s+.*?(?=\s+Subject Matter:|\s+Details|$)", cells[0])
        location = m.group(0).strip() if m else None
    subject = _SUBJECT.search(block)
    title = _clean(subject[1]) if subject else ""
    title = re.sub(r"^SUBJECT MATTER:\s*", "", title, flags=re.I)
    return HearingRef(
        source_key=_key(chamber, link[4]),
        chamber=chamber,
        committee_id=link[3],
        hearing_id=link[4],
        committee=committee,
        day=day,
        at=at,
        location=location,
        title=title or committee,
        status=status,
        detail_url=link[1],
    )


def _rows(body: bytes, chamber: str) -> list[HearingRef]:
    found: dict[str, HearingRef] = {}
    text = body.decode("utf-8", "replace")
    for block in _ROW.findall(text):
        ref = _parse_row(block, chamber)
        if ref is not None and ref.source_key not in found:
            found[ref.source_key] = ref
    return list(found.values())


def parse_schedule(body: bytes, chamber: str) -> list[HearingRef]:
    """The Today, Week and Month tabs, one row per hearing, each once."""
    return _rows(body, chamber)


def parse_committees(body: bytes, chamber: str) -> list[tuple[str, str]]:
    pattern = _COMMITTEE_LINK if chamber == "H" else _COMMITTEE_LINK_S
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    for identifier, name in pattern.findall(body.decode("utf-8", "replace")):
        if identifier in seen:
            continue
        clean = _committee(name)
        if not clean:
            continue
        seen.add(identifier)
        out.append((identifier, clean))
    return out


def parse_committee_hearings(body: bytes, chamber: str, committee: str) -> list[HearingRef]:
    found: dict[str, HearingRef] = {}
    for block in _ROW.findall(body.decode("utf-8", "replace")):
        ref = _parse_row(block, chamber, committee)
        if ref is not None and ref.source_key not in found:
            found[ref.source_key] = ref
    return list(found.values())


def parse_detail(body: bytes, ref: HearingRef) -> Meeting:
    text = body.decode("utf-8", "replace")
    day_text = _DATE_FIELD.search(text)
    day, at = ref.day, ref.at
    if day_text is not None:
        stamp = _STAMP.search(_clean(day_text[1]))
        if stamp is not None:
            day = datetime.strptime(stamp[1], "%m/%d/%Y").date()
            at = _clock(stamp[2])
    location = _LOCATION_FIELD.search(text)
    subject = _SUBJECT.search(text)
    title = _clean(subject[1]) if subject else ""
    title = re.sub(r"^SUBJECT MATTER:\s*", "", title, flags=re.I) or ref.title
    bills: list[Item] = []
    seen: set[tuple[str, int]] = set()
    for kind, number in _BILL.findall(text):
        key = (kind.upper(), int(number))
        if key in seen:
            continue
        seen.add(key)
        bills.append(Item(BillRef(key[0], key[1]), "public_hearing", f"{key[0]}{key[1]}"))
    status = ref.status
    low = _clean(text).lower()
    if "cancelled" in low:
        status = "cancelled"
    elif "**** changed ****" in low:
        status = "changed"
    return Meeting(
        source_key=ref.source_key,
        session_identifier=_session(day),
        chamber_id=CHAMBER[ref.chamber],
        committee_name=ref.committee,
        kind="committee",
        starts_at=datetime.combine(day, at, ZONE),
        location=_clean(location[1]) if location is not None else ref.location,
        status=status,
        agenda_url=ref.detail_url,
        title=title,
        items=tuple(bills),
    )


def commit(
    cur: Any, meeting: Meeting, raw_object_id: int | None, run_id: int, live: bool
) -> dict[str, int]:
    counts = commit_meeting(
        cur,
        meeting,
        jurisdiction_id=IL,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_object_id,
        run_id=run_id,
        live=live,
    )
    return counts


def _state(value: dict[str, Any]) -> dict[str, Any]:
    return {
        "schedule": dict(value.get("schedule") or {}),
        "details": dict(value.get("details") or {}),
        "committees": value.get("committees"),
        "page": value.get("page"),
        "chamber": value.get("chamber") or "H",
        "committee": int(value.get("committee") or 0),
        "row": int(value.get("row") or 0),
        "checked_at": value.get("checked_at"),
    }


def _read_detail(
    ctx: RunContext, ref: HearingRef, live: bool, previous: str | None
) -> tuple[bool, str | None]:
    try:
        part = fast.get_part(ctx.client, "hearing", ref.detail_url)
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": ref.source_key, "error": str(e)})
        return False, previous
    sha = part.sha256.hex()
    if previous == sha:
        return True, previous
    ids = ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"hearing/{ref.hearing_id}"), (part,)))
    try:
        found = parse_detail(part.body, ref)
        for name, n in commit(ctx.conn.cursor(), found, ids["hearing"], ctx.run_id, live).items():
            ctx.counts[name] += n
        ctx.conn.commit()
    except Exception as e:  # noqa: BLE001 - one bad page is a partial run
        ctx.conn.rollback()
        ctx.errors.append({"ref": ref.source_key, "error": f"{type(e).__name__}: {e}"})
        return False, previous
    return True, sha


def run_live(ctx: RunContext, *, today: date) -> None:
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, IL).value)
    live = ctx.kind == "live" and bool(state["schedule"])
    for chamber, url in SCHEDULE.items():
        try:
            part = fast.get_part(ctx.client, f"schedule-{chamber}", url)
        except fast.FetchFailed as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": f"hearings/{chamber}", "error": str(e)})
            continue
        sha = part.sha256.hex()
        if state["schedule"].get(chamber) != sha:
            ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"schedule/{chamber}"), (part,)))
            state["schedule"][chamber] = sha
        found = parse_schedule(part.body, chamber)
        # A detail page is read for each hearing, newest first, within the run's budget.
        ordered = sorted(found, key=lambda r: r.day, reverse=True)
        for ref in ordered[:MAX_DETAILS]:
            previous = (state["details"].get(ref.source_key) or {}).get("sha")
            ok, stamp = _read_detail(ctx, ref, live, previous)
            if ok:
                state["details"][ref.source_key] = {
                    "sha": stamp,
                    "checked": ctx.now.isoformat(),
                }
        if found:
            counts = cancel_missing_meetings(
                ctx.conn.cursor(),
                prefix=f"{PREFIX}{CHAMBER_NAME[chamber]}:",
                present={r.source_key for r in found},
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
    save_cursor(ctx.conn, HEARINGS_SOURCE, IL, Cursor(state))


def _row_record(ref: HearingRef) -> dict[str, Any]:
    return {
        "source_key": ref.source_key,
        "chamber": ref.chamber,
        "committee_id": ref.committee_id,
        "hearing_id": ref.hearing_id,
        "committee": ref.committee,
        "day": ref.day.isoformat(),
        "at": ref.at.isoformat(),
        "location": ref.location,
        "title": ref.title,
        "status": ref.status,
        "detail_url": ref.detail_url,
    }


def _row_from_record(value: dict[str, Any]) -> HearingRef:
    return HearingRef(
        source_key=str(value["source_key"]),
        chamber=str(value["chamber"]),
        committee_id=str(value["committee_id"]),
        hearing_id=str(value["hearing_id"]),
        committee=str(value["committee"]),
        day=date.fromisoformat(str(value["day"])),
        at=time.fromisoformat(str(value["at"])),
        location=value.get("location"),
        title=str(value.get("title") or value["committee"]),
        status=str(value.get("status") or "scheduled"),
        detail_url=str(value["detail_url"]),
    )


def run_backfill(ctx: RunContext, *, floors: date) -> None:
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, IL).value)
    if state["committees"] is None:
        by_chamber: dict[str, list[tuple[str, str]]] = {}
        for chamber, url in COMMITTEES.items():
            try:
                part = fast.get_part(ctx.client, f"committees-{chamber}", url)
            except fast.FetchFailed as e:
                ctx.conn.rollback()
                ctx.errors.append({"ref": f"committees/{chamber}", "error": str(e)})
                continue
            ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"committees/{chamber}"), (part,)))
            by_chamber[chamber] = parse_committees(part.body, chamber)
        state["committees"] = by_chamber
        state["chamber"], state["committee"], state["row"] = "H", 0, 0
        save_cursor(ctx.conn, HEARINGS_SOURCE, IL, Cursor(state))
    committees: dict[str, list[tuple[str, str]]] = state["committees"] or {}
    for chamber in ("H", "S"):
        rows = committees.get(chamber) or []
        start = state["committee"] if state["chamber"] == chamber else 0
        for index in range(start, len(rows)):
            committee_id, committee_name = rows[index]
            if state["row"] == 0:
                try:
                    page = fast.get_part(
                        ctx.client,
                        f"committee-{committee_id}",
                        HEARINGS[chamber].format(committee=committee_id),
                    )
                except fast.FetchFailed as e:
                    ctx.conn.rollback()
                    ctx.errors.append({"ref": f"committee/{committee_id}", "error": str(e)})
                    state["chamber"], state["committee"], state["row"] = chamber, index + 1, 0
                    save_cursor(ctx.conn, HEARINGS_SOURCE, IL, Cursor(state))
                    continue
                ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"committee/{committee_id}"), (page,)))
                state["page"] = [
                    _row_record(r)
                    for r in parse_committee_hearings(page.body, chamber, committee_name)
                ]
            page_rows = state.get("page") or []
            while state["row"] < len(page_rows):
                ref = _row_from_record(page_rows[state["row"]])
                if ref.day >= floors:
                    cur = ctx.conn.cursor()
                    cur.execute(
                        "select 1 from core.hearings where source_key = %s", (ref.source_key,)
                    )
                    if cur.fetchone() is None:
                        try:
                            part = fast.get_part(ctx.client, "hearing", ref.detail_url)
                        except fast.FetchFailed as e:
                            ctx.conn.rollback()
                            ctx.errors.append({"ref": ref.source_key, "error": str(e)})
                        else:
                            ids = ctx.sink(
                                RawObject(
                                    RawRef(HEARINGS_SOURCE, f"hearing/{ref.hearing_id}"),
                                    (part,),
                                )
                            )
                            found = parse_detail(part.body, ref)
                            for name, n in commit(
                                ctx.conn.cursor(), found, ids["hearing"], ctx.run_id, False
                            ).items():
                                ctx.counts[name] += n
                state["row"] += 1
                save_cursor(ctx.conn, HEARINGS_SOURCE, IL, Cursor(state))
            state["chamber"], state["committee"], state["row"] = chamber, index + 1, 0
            state.pop("page", None)
            save_cursor(ctx.conn, HEARINGS_SOURCE, IL, Cursor(state))
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, IL, Cursor(state))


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
            run_backfill(ctx, floors=floors)
        else:
            run_live(ctx, today=today)

    return fast.run_cycle(
        conn,
        client,
        store,
        source=HEARINGS_SOURCE,
        jurisdiction_id=IL,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


def run_hearings_live(conn: Any, client: Any, store: Any, *, now: datetime | None = None) -> Any:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, HEARINGS_SOURCE, IL).value
    session = fast.in_session(conn, IL, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=False,
        checked_at=cursor.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("il-ilga"),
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
