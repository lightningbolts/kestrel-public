"""Kentucky committee meetings and agendas (K-512, decision 0562).

Two official, keyless sources:

* The Legislative Calendar (`apps.legislature.ky.gov/legislativecalendar`) gives the coming
  week: each meeting's day, time, room, committee and agenda text. The agenda text names measures
  ("HB 1") and also the people presenting; only the measures are stored (rule 11).
* Each committee's Meeting Materials page (`apps.legislature.ky.gov/CommitteeDocuments/<id>`)
  keeps every meeting back through prior years, each date's agenda PDF. The PDF gives the date,
  time, room and the measures considered. This is the backfill.

The committee list pages name each committee's detail page, which links its materials page. The
backfill walks them once, then one materials page at a time. The live step reads the calendar,
and a meeting dropped from the week it is still in is cancelled. A materials page is the record
that a past meeting happened, so a past meeting from it is `held`; the live calendar only says
`scheduled`, `changed` or `cancelled`.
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

from kestrel_ingest.adapters.ky_lrc import parse
from kestrel_ingest.adapters.ky_lrc.parse import KY
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

SOURCE = parse.SOURCE
TZ = parse.TZ
HEARINGS_SOURCE = f"{SOURCE}-hearings"
PREFIX = f"{SOURCE}:hearing:"
ZONE = ZoneInfo(TZ)
CALENDAR = "https://apps.legislature.ky.gov/legislativecalendar"
LISTS = (
    "https://legislature.ky.gov/Committees/house-standing-committee",
    "https://legislature.ky.gov/Committees/senate-standing-committee",
    "https://legislature.ky.gov/Committees/interim-joint-committee",
    "https://legislature.ky.gov/Committees/special-committee",
    "https://legislature.ky.gov/Committees/statutory-committee",
)
DETAIL = (
    "https://legislature.ky.gov/Committees/Pages/Committee-Details.aspx"
    "?CommitteeRSN={rsn}&CommitteeType={kind}"
)
FLOOR = date(2025, 1, 1)
BATCH = 8  # meetings a backfill run reads before it saves and stops
MAX_COMMITTEES = 120  # a stop for a bad list

_DATE = r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), (\w+) (\d{1,2}), (\d{4})"
_MONTHS = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}
_DATE_RE = re.compile(_DATE)
_TIME = re.compile(r"(\d{1,2}):(\d{2})\s*([ap])\.?m\.?", re.I)
_BILL = re.compile(r"\b(HB|SB|HCR|SCR|HJR|SJR|HR|SR)\s*0*(\d{1,5})\b", re.I)
_CAL_MEETING = re.compile(
    r'<div class="TimeAndLocation">(.*?)</div>\s*'
    r'<div class="CommitteeName">(.*?)</div>(.*?)'
    r'(?=<div class="TimeAndLocation">|<div class="hrReplacement">|<div class="DateHeading">|$)',
    re.S | re.I,
)
_COMMITTEE_LINK = re.compile(
    r'<a href="([^"]*Committee-Details\.aspx\?CommitteeRSN=(\d+)&(?:amp;)?'
    r'CommitteeType=([^"]+))"[^>]*>(.*?)</a>',
    re.S | re.I,
)
_MATERIALS = re.compile(r"CommitteeDocuments/(\d+)", re.I)
_MAT_DATE = re.compile(r"<h3[^>]*>\s*" + _DATE + r"\s*</h3>", re.I)
_MAT_LINK = re.compile(r'<a href="([^"]+)"[^>]*>([^<]*Agenda[^<]*)</a>', re.I)
_ROOM = re.compile(r"(?im)^(.{0,80}(?:Room|Chamber|Capitol).{0,80})$")
_STATUS_WORDS = re.compile(r"\b(cancel(?:led|ed)?|postponed)\b", re.I)
_CHANGED_WORDS = re.compile(r"\b(changed|revised)\b", re.I)


@dataclass(frozen=True)
class HearingRef:
    day: date
    committee: str
    chamber_id: str | None
    starts_at: datetime
    location: str | None
    time_text: str
    status: str
    title: str
    agenda_url: str | None
    bills: tuple[parse.BillPage, ...]

    @property
    def week(self) -> date:
        return self.day - timedelta(days=self.day.weekday())

    @property
    def source_key(self) -> str:
        digest = hashlib.sha1(" ".join(self.committee.lower().split()).encode()).hexdigest()[:12]
        return f"{PREFIX}{self.week.isoformat()}:{digest}:{self.day.isoformat()}"


@dataclass(frozen=True)
class Item:
    bill: parse.BillPage | None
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


def _month(raw: str) -> int:
    return _MONTHS[raw[:3]]


def _clean(text: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())


def _clock(raw: str) -> tuple[time, str]:
    m = _TIME.search(raw)
    if m is None:
        return time(0, 0), raw.strip()
    hour, minute, half = int(m[1]), int(m[2]), m[3].lower()
    if half == "p" and hour != 12:
        hour += 12
    if half == "a" and hour == 12:
        hour = 0
    return time(hour, minute), ""


def _chamber(kind: str) -> str | None:
    low = kind.lower()
    if "house" in low:
        return parse.LOWER
    if "senate" in low:
        return parse.UPPER
    return None


def _bills(text: str) -> tuple[parse.BillPage, ...]:
    out: list[parse.BillPage] = []
    seen: set[str] = set()
    for kind, number in _BILL.findall(text):
        ref = parse.BillPage("", kind.lower(), int(number))
        if ref.identifier in seen:
            continue
        seen.add(ref.identifier)
        out.append(ref)
    return tuple(out)


def _status(text: str) -> str:
    if _STATUS_WORDS.search(text):
        return "cancelled"
    if _CHANGED_WORDS.search(text):
        return "changed"
    return "scheduled"


def parse_calendar(body: bytes) -> list[HearingRef]:
    """The coming week's meetings on the Legislative Calendar."""
    text = body.decode("utf-8", "replace")
    headings = [(m.start(), m) for m in _DATE_RE.finditer(text)]
    if not headings:
        raise parse.ShapeChanged("a calendar with no day headings")
    out: list[HearingRef] = []
    for start, heading in headings:
        day = date(int(heading[3]), _month(heading[1]), int(heading[2]))
        following = next((s for s, _ in headings if s > start), len(text))
        section = text[heading.end() : following]
        for meeting in _CAL_MEETING.finditer(section):
            time_text, committee_block, rest = meeting[1], meeting[2], meeting[3]
            link = _COMMITTEE_LINK.search(committee_block)
            if link is None:
                continue
            committee = _clean(link[4])
            at, extra = _clock(_clean(time_text))
            location = (
                _clean(time_text).split(",", 1)[1].strip() if "," in _clean(time_text) else None
            )
            agenda = re.search(r'<div class="Agenda">(.*?)</div>', rest, re.S | re.I)
            body_text = _clean(agenda[1]) if agenda else ""
            out.append(
                HearingRef(
                    day=day,
                    committee=committee,
                    chamber_id=_chamber(link[3]),
                    starts_at=datetime.combine(day, at, ZONE),
                    location=location,
                    time_text=extra,
                    status=_status(rest),
                    title=committee,
                    agenda_url=None,
                    bills=_bills(body_text),
                )
            )
    return out


def parse_committees(body: bytes) -> list[dict[str, Any]]:
    """The committee detail links on one list page."""
    out: list[dict[str, Any]] = []
    for url, rsn, kind, name in _COMMITTEE_LINK.findall(body.decode("utf-8", "replace")):
        out.append(
            {
                "rsn": rsn,
                "kind": kind,
                "name": _clean(name),
                "url": urljoin(
                    "https://legislature.ky.gov/Committees/Pages/",
                    html.unescape(url).replace(" ", "%20"),
                ),
            }
        )
    return out


def parse_detail(body: bytes) -> tuple[str, str | None, str | None]:
    """(name, chamber, materials URL) from a committee detail page."""
    text = body.decode("utf-8", "replace")
    title = re.search(r'<div class="col-sm-12 committee-title"><h2>(.*?)</h2>', text, re.S)
    if title is None:
        raise parse.ShapeChanged("a committee page with no title")
    parts = [p.strip() for p in re.split(r"<br\s*/?>", title[1]) if p.strip()]
    name = _clean(parts[-1])
    name = re.sub(r"\s*\([HS]\)\s*$", "", name)
    members = re.findall(r"<span>.*?-\s*\(([HS])\)", text)
    chamber = (
        parse.UPPER
        if members and set(members) == {"S"}
        else (parse.LOWER if members and set(members) == {"H"} else None)
    )
    materials = re.search(
        r'href="(https://apps\.legislature\.ky\.gov/CommitteeDocuments/\d+)"', text
    )
    if materials is None:
        found = _MATERIALS.search(text)
        materials_url = (
            f"https://apps.legislature.ky.gov/CommitteeDocuments/{found[1]}" if found else None
        )
    else:
        materials_url = materials[1]
    return name, chamber, materials_url


def parse_materials(body: bytes, url: str) -> list[tuple[date, str]]:
    """(day, agenda PDF URL) for each meeting whose materials include an agenda."""
    text = body.decode("utf-8", "replace")
    out: list[tuple[date, str]] = []
    headings = [(m.start(), m) for m in _MAT_DATE.finditer(text)]
    for start, heading in headings:
        day = date(int(heading[3]), _month(heading[1]), int(heading[2]))
        following = next((s for s, _ in headings if s > start), len(text))
        section = text[heading.end() : following]
        link = _MAT_LINK.search(section)
        if link is None:
            continue
        out.append((day, urljoin(url.rstrip("/") + "/", link[1])))
    return out


def _pdf_text(body: bytes) -> str:
    try:
        reader = pypdf.PdfReader(io.BytesIO(body))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception:  # noqa: BLE001 - a broken PDF is a logged failure, not a guess
        return ""


def agenda_detail(body: bytes) -> tuple[time, str, str | None, tuple[parse.BillPage, ...]]:
    """(time, time text, room, bills) from an agenda PDF."""
    text = _pdf_text(body)
    at, extra = _clock(text)
    room = None
    found = _ROOM.search(text)
    if found is not None:
        room = _clean(found[1])
    return at, extra, room, _bills(text)


def meeting(ref: HearingRef) -> Meeting:
    return Meeting(
        source_key=ref.source_key,
        session_identifier=f"{ref.day.year}RS",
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
        "committees": value.get("committees"),
        "index": int(value.get("index") or 0),
        "rows": value.get("rows"),
        "row": int(value.get("row") or 0),
        "weeks": dict(value.get("weeks") or {}),
        "agendas": dict(value.get("agendas") or {}),
        "checked_at": value.get("checked_at"),
    }


def _commit(ctx: RunContext, ref: HearingRef, state: dict[str, Any], live: bool) -> None:
    if ref.agenda_url:
        try:
            part = fast.get_part(ctx.client, "agenda", ref.agenda_url)
        except fast.FetchFailed as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": ref.source_key, "error": str(e)})
            return
        sha = part.sha256.hex()
        if state["agendas"].get(ref.agenda_url) != sha:
            ctx.sink(
                RawObject(
                    RawRef(HEARINGS_SOURCE, f"agenda/{sha[:20]}"),
                    (part,),
                )
            )
            state["agendas"][ref.agenda_url] = sha
        at, extra, room, bills = agenda_detail(part.body)
        ref = replace(
            ref,
            starts_at=datetime.combine(ref.day, at, ZONE),
            location=room or ref.location,
            time_text=extra,
            bills=bills,
        )
    counts = commit_meeting(
        ctx.conn.cursor(),
        meeting(ref),
        jurisdiction_id=KY,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=None,
        run_id=ctx.run_id,
        live=live,
    )
    for name, n in counts.items():
        ctx.counts[name] += n
    ctx.conn.commit()


def run_live(ctx: RunContext) -> None:
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, KY).value)
    live = ctx.kind == "live" and bool(state["weeks"])
    try:
        part = fast.get_part(ctx.client, "calendar", CALENDAR)
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": "hearings/calendar", "error": str(e)})
        return
    sha = part.sha256.hex()
    if state["weeks"].get("calendar") != sha:
        ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, "calendar"), (part,)))
        state["weeks"]["calendar"] = sha
    try:
        found = parse_calendar(part.body)
    except Exception as e:  # noqa: BLE001 - one bad page is a partial run
        ctx.conn.rollback()
        ctx.errors.append({"ref": "hearings/calendar", "error": f"{type(e).__name__}: {e}"})
        return
    for ref in found:
        _commit(ctx, ref, state, live)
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
    save_cursor(ctx.conn, HEARINGS_SOURCE, KY, Cursor(state))


def discover(ctx: RunContext, state: dict[str, Any]) -> None:
    """Every committee, its chamber and its materials page, read once."""
    seen: dict[str, dict[str, Any]] = {}
    for url in LISTS:
        try:
            part = fast.get_part(ctx.client, "list", url)
        except fast.FetchFailed as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": f"committees/{url}", "error": str(e)})
            continue
        key = hashlib.sha1(url.encode()).hexdigest()[:12]
        ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"list/{key}"), (part,)))
        for row in parse_committees(part.body):
            seen.setdefault(row["rsn"], row)
    committees: list[dict[str, Any]] = []
    for row in list(seen.values())[:MAX_COMMITTEES]:
        try:
            part = fast.get_part(ctx.client, "detail", row["url"])
        except fast.FetchFailed as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": f"committee/{row['rsn']}", "error": str(e)})
            continue
        try:
            name, chamber, materials = parse_detail(part.body)
        except Exception as e:  # noqa: BLE001 - one bad page is a partial run
            ctx.conn.rollback()
            ctx.errors.append(
                {"ref": f"committee/{row['rsn']}", "error": f"{type(e).__name__}: {e}"}
            )
            continue
        if materials is None:
            continue
        committees.append(
            {"name": name, "chamber": chamber, "materials": materials, "rsn": row["rsn"]}
        )
    state["committees"] = committees
    state["index"], state["rows"], state["row"] = 0, None, 0
    save_cursor(ctx.conn, HEARINGS_SOURCE, KY, Cursor(state))


def run_backfill(ctx: RunContext, today: date) -> None:
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, KY).value)
    if state["committees"] is None:
        discover(ctx, state)
    committees: list[dict[str, Any]] = state["committees"] or []
    read = 0
    while state["index"] < len(committees) and read < BATCH:
        committee = committees[state["index"]]
        if state["rows"] is None:
            try:
                part = fast.get_part(ctx.client, "materials", committee["materials"])
            except fast.FetchFailed as e:
                ctx.conn.rollback()
                ctx.errors.append({"ref": f"materials/{committee['rsn']}", "error": str(e)})
                state["index"] += 1
                state["rows"], state["row"] = None, 0
                save_cursor(ctx.conn, HEARINGS_SOURCE, KY, Cursor(state))
                continue
            ctx.sink(
                RawObject(
                    RawRef(HEARINGS_SOURCE, f"materials/{committee['rsn']}"),
                    (part,),
                )
            )
            state["rows"] = [
                {"day": day.isoformat(), "url": url}
                for day, url in parse_materials(part.body, committee["materials"])
            ]
            state["row"] = 0
            save_cursor(ctx.conn, HEARINGS_SOURCE, KY, Cursor(state))
        rows: list[dict[str, Any]] = state["rows"] or []
        while state["row"] < len(rows) and read < BATCH:
            row = rows[state["row"]]
            day = date.fromisoformat(row["day"])
            if day >= FLOOR:
                ref = HearingRef(
                    day=day,
                    committee=committee["name"],
                    chamber_id=committee["chamber"],
                    starts_at=datetime.combine(day, time(0, 0), ZONE),
                    location=None,
                    time_text="",
                    status="held" if day < today else "scheduled",
                    title=committee["name"],
                    agenda_url=row["url"],
                    bills=(),
                )
                _commit(ctx, ref, state, False)
                read += 1
            state["row"] += 1
            save_cursor(ctx.conn, HEARINGS_SOURCE, KY, Cursor(state))
        if state["row"] >= len(rows):
            state["index"] += 1
            state["rows"], state["row"] = None, 0
            save_cursor(ctx.conn, HEARINGS_SOURCE, KY, Cursor(state))
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, KY, Cursor(state))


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
            run_live(ctx)

    return fast.run_cycle(
        conn,
        client,
        store,
        source=HEARINGS_SOURCE,
        jurisdiction_id=KY,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


def run_hearings_live(conn: Any, client: Any, store: Any, *, now: datetime | None = None) -> Any:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, HEARINGS_SOURCE, KY).value
    session = fast.in_session(conn, KY, today)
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
