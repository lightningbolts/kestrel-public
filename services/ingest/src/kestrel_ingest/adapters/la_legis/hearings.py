"""Louisiana committee meetings (K-512, decision 0562).

The Legislature's own Scheduled Meetings page (`legis.la.gov/legis/ByCmte.aspx`) lists the House,
Senate and joint committee meetings still ahead, each with its date, time, room, status and
agenda link (`Agenda.aspx?m=<id>`). The agenda page gives the committee, date, time, room,
status and the business lines, which name the measures. Both are free, public and keyless.

The source keeps only the meetings still ahead: there is no past-meeting list on `legis.la.gov`
(the House's weekly schedule is the same list, and the agendas directory has no index). The live
step stores the upcoming meetings and cancels one dropped before its day; the backfill reads the
same page once, silently. Louisiana history therefore starts at the merge date; decision 0562
records that rather than inventing a past source.

The agenda text names people who present; only the measures are stored (rule 11).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.la_legis.parse import LA, SOURCE, TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

HEARINGS_SOURCE = f"{SOURCE}-hearings"
PREFIX = f"{SOURCE}:hearing:"
BYCMTE = "https://legis.la.gov/legis/ByCmte.aspx"
ZONE = ZoneInfo(TZ)
FLOOR = date(2025, 1, 1)
_MONTHS = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}
_ROW = re.compile(r"<tr[^>]*valign=\"top\"[^>]*>(.*?)</tr>", re.S | re.I)
_GROUP = re.compile(r"<th[^>]*>(.*?)</th>", re.S | re.I)
_LINK = re.compile(r'<a href="Agenda\.aspx\?m=(\d+)"[^>]*>(.*?)</a>', re.S | re.I)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.S | re.I)
_STAMP = re.compile(
    r"([A-Za-z]{3})&nbsp;(\d{1,2})/(\d{1,2})&nbsp;(\d{1,2}):(\d{2})\s*([ap])\.?m\.?", re.I
)
_BILL = re.compile(r"\b(HB|SB|HCR|SCR|HJR|SJR|HR|SR|HCSR|SCSR)\s*0*(\d{1,4})\b", re.I)
_CANCEL = re.compile(r"\bcancel(?:led|ed)?\b", re.I)
_CHANGED = re.compile(r"\b(revised|changed|rescheduled)\b", re.I)
_HEAD_DATE = re.compile(r"([A-Za-z]+ \d{1,2}, \d{4})")
_HEAD_TIME = re.compile(r"(\d{1,2}):(\d{2})\s*([ap])\.?m\.?", re.I)


@dataclass(frozen=True)
class BillRef:
    bill_type: str
    base_number: int

    @property
    def identifier(self) -> str:
        return f"{self.bill_type} {self.base_number}"


@dataclass(frozen=True)
class HearingRef:
    meeting_id: str
    committee: str
    chamber_id: str | None
    starts_at: datetime
    location: str | None
    status: str
    agenda_url: str
    bills: tuple[BillRef, ...]

    @property
    def source_key(self) -> str:
        return f"{PREFIX}{self.meeting_id}"

    @property
    def week(self) -> date:
        return self.starts_at.date() - timedelta(days=self.starts_at.date().weekday())


@dataclass(frozen=True)
class Item:
    bill: BillRef | None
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
    return " ".join(re.sub(r"<[^>]+>", " ", text).replace("&nbsp;", " ").split())


def _clock(raw: str) -> time:
    m = re.search(r"(\d{1,2}):(\d{2})\s*([ap])", raw, re.I)
    if m is None:
        return time(0, 0)
    hour, minute, half = int(m[1]), int(m[2]), m[3].lower()
    if half == "p" and hour != 12:
        hour += 12
    if half == "a" and hour == 12:
        hour = 0
    return time(hour, minute)


def _year(month: int, day: int, today: date) -> int:
    for year in (today.year, today.year + 1, today.year - 1):
        candidate = date(year, month, day)
        if -40 <= (candidate - today).days <= 300:
            return year
    return today.year


def _bills(text: str) -> tuple[BillRef, ...]:
    out: list[BillRef] = []
    seen: set[str] = set()
    for kind, number in _BILL.findall(text):
        ref = BillRef(kind.upper(), int(number))
        if ref.identifier not in seen:
            seen.add(ref.identifier)
            out.append(ref)
    return tuple(out)


def _chamber(group: str) -> str | None:
    low = group.lower()
    if "house" in low and "joint" not in low:
        return "la-lower"
    if "senate" in low and "joint" not in low:
        return "la-upper"
    return None


def parse_bycmte(body: bytes, today: date) -> list[HearingRef]:
    text = body.decode("utf-8", "replace")
    out: list[HearingRef] = []
    group = ""
    for m in re.finditer(
        r'(<th[^>]*class="title2"[^>]*>(.*?)</th>)|(<tr[^>]*valign="top"[^>]*>(.*?)</tr>)',
        text,
        re.S | re.I,
    ):
        if m[1]:
            group = _clean(m[2])
            continue
        row = m[4]
        link = _LINK.search(row)
        if link is None:
            continue
        cells = [_clean(c) for c in _CELL.findall(row)]
        if len(cells) < 4:
            continue
        stamp = _STAMP.search(row)
        if stamp is None:
            continue
        month = int(stamp[2])
        day = int(stamp[3])
        at = time(
            int(stamp[4])
            + (12 if stamp[6].lower() == "p" and int(stamp[4]) != 12 else 0)
            - (12 if stamp[6].lower() == "a" and int(stamp[4]) == 12 else 0),
            int(stamp[5]),
        )
        status = (
            "cancelled"
            if _CANCEL.search(cells[-1])
            else ("changed" if _CHANGED.search(cells[-1]) else "scheduled")
        )
        out.append(
            HearingRef(
                meeting_id=link[1],
                committee=_clean(link[2]),
                chamber_id=_chamber(group),
                starts_at=datetime.combine(date(_year(month, day, today), month, day), at, ZONE),
                location=cells[2] or None,
                status=status,
                agenda_url=f"https://legis.la.gov/legis/Agenda.aspx?m={link[1]}",
                bills=(),
            )
        )
    if not out and "Scheduled Committee Meetings" in text:
        return []
    if not out:
        raise ValueError("a scheduled-meetings page with no meetings")
    return out


def _status(text: str) -> str:
    if _CANCEL.search(text):
        return "cancelled"
    if _CHANGED.search(text):
        return "changed"
    return "scheduled"


def parse_agenda(body: bytes, ref: HearingRef) -> HearingRef:
    """Read the agenda page's own date, time, room, status and measures."""
    text = _clean(body.decode("utf-8", "replace"))
    head = _HEAD_DATE.search(text)
    day = ref.starts_at.date()
    at = ref.starts_at.timetz().replace(tzinfo=None)
    if head is not None:
        try:
            parsed = datetime.strptime(head[1], "%B %d, %Y").date()
        except ValueError:
            parsed = None
        if parsed is not None:
            day = parsed
    clock = _HEAD_TIME.search(text)
    if clock is not None:
        at = _clock(clock[0])
    room = re.search(r"\bRoom\s+([A-Za-z0-9-]+)", text)
    location = f"Room {room[1]}" if room else ref.location
    if head is not None:
        status = _status(text[head.start() : head.start() + 600])
    else:
        status = _status(text[:600])
    return HearingRef(
        meeting_id=ref.meeting_id,
        committee=ref.committee,
        chamber_id=ref.chamber_id,
        starts_at=datetime.combine(day, at, ZONE),
        location=location,
        status=status if status != "scheduled" else ref.status,
        agenda_url=ref.agenda_url,
        bills=_bills(text),
    )


def meeting(ref: HearingRef) -> Meeting:
    return Meeting(
        source_key=ref.source_key,
        session_identifier=str(ref.starts_at.year),
        chamber_id=ref.chamber_id,
        committee_code=None,
        committee_name=ref.committee,
        kind="joint_committee" if ref.chamber_id is None else "committee",
        starts_at=ref.starts_at,
        location=ref.location,
        status=ref.status,
        agenda_url=ref.agenda_url,
        title=ref.committee,
        items=tuple(
            Item(bill=b, item_kind="public_hearing", description=b.identifier) for b in ref.bills
        ),
    )


def _state(value: dict[str, Any]) -> dict[str, Any]:
    return {
        "page": value.get("page"),
        "agendas": dict(value.get("agendas") or {}),
        "done": bool(value.get("done")),
        "checked_at": value.get("checked_at"),
    }


def _read(ctx: RunContext, state: dict[str, Any], today: date) -> list[HearingRef]:
    try:
        part = fast.get_part(ctx.client, "bycmte", BYCMTE)
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": "hearings/bycmte", "error": str(e)})
        return []
    sha = part.sha256.hex()
    if state["page"] != sha:
        ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, "bycmte"), (part,)))
        state["page"] = sha
    try:
        found = parse_bycmte(part.body, today)
    except Exception as e:  # noqa: BLE001 - one bad page is a partial run
        ctx.conn.rollback()
        ctx.errors.append({"ref": "hearings/bycmte", "error": f"{type(e).__name__}: {e}"})
        return []
    for i, ref in enumerate(found):
        try:
            agenda = fast.get_part(ctx.client, "agenda", ref.agenda_url)
        except fast.FetchFailed as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": ref.source_key, "error": str(e)})
            continue
        asha = agenda.sha256.hex()
        if state["agendas"].get(ref.meeting_id) != asha:
            ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"agenda/{ref.meeting_id}"), (agenda,)))
            state["agendas"][ref.meeting_id] = asha
        try:
            found[i] = parse_agenda(agenda.body, ref)
        except Exception as e:  # noqa: BLE001 - one bad agenda is a partial run
            ctx.conn.rollback()
            ctx.errors.append({"ref": ref.source_key, "error": f"{type(e).__name__}: {e}"})
    return found


def _commit(ctx: RunContext, ref: HearingRef, live: bool) -> None:
    counts = commit_meeting(
        ctx.conn.cursor(),
        meeting(ref),
        jurisdiction_id=LA,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=None,
        run_id=ctx.run_id,
        live=live,
    )
    for name, n in counts.items():
        ctx.counts[name] += n
    ctx.conn.commit()


def run_live(ctx: RunContext, today: date) -> None:
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, LA).value)
    live = ctx.kind == "live" and bool(state["page"])
    found = _read(ctx, state, today)
    for ref in found:
        _commit(ctx, ref, live)
    if found:
        counts = cancel_missing_meetings(
            ctx.conn.cursor(),
            prefix=PREFIX,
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
        ctx.conn.commit()
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, LA, Cursor(state))


def run_backfill(ctx: RunContext, today: date) -> None:
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, LA).value)
    if state["done"]:
        state["checked_at"] = ctx.now.isoformat()
        save_cursor(ctx.conn, HEARINGS_SOURCE, LA, Cursor(state))
        return
    found = _read(ctx, state, today)
    for ref in found:
        _commit(ctx, ref, False)
    state["done"] = True
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, LA, Cursor(state))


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
        jurisdiction_id=LA,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


def run_hearings_live(conn: Any, client: Any, store: Any, *, now: datetime | None = None) -> Any:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, HEARINGS_SOURCE, LA).value
    session = fast.in_session(conn, LA, today)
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
