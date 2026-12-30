"""Pennsylvania committee meetings (K-510, decision 0560).

The General Assembly publishes each chamber's committee schedule as RSS
(`palegis.us/house/rss/committee/schedule` and the Senate's), and keeps the past meetings in
its archive JSON (`resources/cfc/committees/archives.cfc`) with one detail page per meeting. The
RSS item names the date, time, room, committee and the measures on the agenda; the archive
detail page says "Cancelled." and links the bills. Both are free, public and keyless.

A meeting's source key is its chamber, date, committee and time, so the RSS and the archive
name the same row. The RSS is the live source; the archive is the backfill. A past archive
meeting the source does not mark cancelled is stored as held, the archive being the record that
it happened.
"""

from __future__ import annotations

import html
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.pa_palegis.parse import LOWER, PA, SOURCE, TZ, UPPER
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

HOST = "https://www.palegis.us"
RSS = {
    "H": f"{HOST}/house/rss/committee/schedule",
    "S": f"{HOST}/senate/rss/committee/schedule",
}
ARCHIVE = (
    f"{HOST}/resources/cfc/committees/archives.cfc?method=getAllCommitteeMeetings"
    "&returnformat=json&url={url}"
)
DETAIL = {
    "H": f"{HOST}/house/committees/meeting-archive?MeetingId={{identifier}}",
    "S": f"{HOST}/senate/committees/meeting-archive?MeetingId={{identifier}}",
}
HEARINGS_SOURCE = f"{SOURCE}-hearings"
PREFIX = f"{SOURCE}:hearing:"
ZONE = ZoneInfo(TZ)
CHAMBERS = {"H": LOWER, "S": UPPER}
CHAMBER_NAME = {"H": "house", "S": "senate"}
BILL_TYPES = {"hb": "HB", "sb": "SB", "hr": "HR", "sr": "SR"}
_BILL = re.compile(r"\b(HB|SB|HR|SR)\s*(\d+)\b", re.I)
_DETAIL_BILL = re.compile(r"/legislation/bills/\d+/(hb|sb|hr|sr)(\d+)", re.I)
_PARSS = "https://www.legis.state.pa.us/RSS"
_SMALL = {"and", "of", "the", "on", "for", "in", "to"}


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


@dataclass(frozen=True)
class ArchiveRow:
    identifier: str
    chamber: str
    day: date
    at: time
    committee: str
    description: str
    location: str | None
    agenda_url: str | None


def _clean(text: str | None) -> str:
    return " ".join(html.unescape(text or "").split())


def _title(text: str) -> str:
    words = []
    for word in _clean(text).split():
        if word in {"&", "PA"}:
            words.append(word)
        elif word.lower() in _SMALL:
            words.append(word.lower())
        else:
            words.append(word.title())
    out = " ".join(words)
    return out[:1].upper() + out[1:] if out else out


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", _clean(text).lower()).strip("-")


def _clock(text: str) -> time:
    m = re.search(r"(\d{1,2}):(\d{2})\s*([AP])", _clean(text), re.I)
    if not m:
        return time(0, 0)
    hour, minute, half = int(m[1]), int(m[2]), m[3].upper()
    if half == "P" and hour != 12:
        hour += 12
    if half == "A" and hour == 12:
        hour = 0
    return time(hour, minute)


def _session(day: date) -> str:
    start = day.year if day.year % 2 else day.year - 1
    return f"{start}-{start + 1}"


def _key(chamber: str, day: date, committee: str, at: time) -> str:
    return f"{PREFIX}{CHAMBER_NAME[chamber]}:{day.isoformat()}:{_slug(committee)}:{at:%H%M}"


def _bills(text: str) -> tuple[Item, ...]:
    out: list[Item] = []
    seen: set[tuple[str, int]] = set()
    for kind, number in _BILL.findall(_clean(text)):
        bill = BillRef(kind.upper(), int(number))
        if (bill.bill_type, bill.base_number) in seen:
            continue
        seen.add((bill.bill_type, bill.base_number))
        out.append(Item(bill, "executive_action", bill.identifier))
    return tuple(out)


def _item_kind(description: str) -> str:
    text = _clean(description).lower()
    if "public hearing" in text:
        return "public_hearing"
    if "voting meeting" in text or "markup" in text:
        return "executive_action"
    return "other"


def parse_rss(body: bytes, chamber: str, url: str) -> list[Meeting]:
    root = ET.fromstring(body)
    out: list[Meeting] = []
    for item in root.iter("item"):
        day_text = item.findtext(f"{{{_PARSS}}}MeetingDate") or ""
        clock_text = item.findtext(f"{{{_PARSS}}}MeetingTime") or ""
        committee = _title(item.findtext(f"{{{_PARSS}}}Committee") or "Committee")
        description = _clean(item.findtext("description"))
        location = _clean(item.findtext(f"{{{_PARSS}}}Location")) or None
        try:
            day = datetime.strptime(day_text.strip(), "%m/%d/%Y").date()
        except ValueError:
            continue
        at = _clock(clock_text)
        items = _bills(description + " " + _clean(item.findtext(f"{{{_PARSS}}}Bills")))
        if not items:
            items = ()
        out.append(
            Meeting(
                source_key=_key(chamber, day, committee, at),
                session_identifier=_session(day),
                chamber_id=CHAMBERS[chamber],
                committee_name=committee,
                kind="committee",
                starts_at=datetime.combine(day, at, ZONE),
                location=location,
                status="scheduled",
                agenda_url=url,
                title=description or committee,
                items=items,
            )
        )
    return out


def archive_url(year: int, chamber: str) -> str:
    wanted = json.dumps({"year": str(year), "chamber": chamber}, separators=(",", ":"))
    return ARCHIVE.format(url=quote(wanted, safe=""))


def _at(value: Any) -> time:
    text = _clean(str(value or ""))
    try:
        parsed = datetime.strptime(text, "%B, %d %Y %H:%M:%S")
    except ValueError:
        return time(0, 0)
    return parsed.time()


def parse_archive(body: bytes) -> list[ArchiveRow]:
    data = json.loads(body)
    columns = data["COLUMNS"]
    out: list[ArchiveRow] = []
    for row in data["DATA"]:
        values = dict(zip(columns, row, strict=False))
        try:
            day = datetime.strptime(_clean(values.get("MEETINGDATE")), "%B, %d %Y %H:%M:%S").date()
        except (TypeError, ValueError):
            continue
        chamber = str(values.get("BODY") or "").strip().upper()
        if chamber not in CHAMBERS:
            continue
        committee = _title(
            str(values.get("ATTENDEENAME") or values.get("COMMITTEEBODY") or "Committee")
        )
        identifier = str(values.get("MEETINGID") or "")
        out.append(
            ArchiveRow(
                identifier=identifier,
                chamber=chamber,
                day=day,
                at=_at(values.get("MEETINGTIME")),
                committee=committee,
                description=_clean(str(values.get("MEETINGDESC") or "")),
                location=_clean(str(values.get("LOCATION") or "").replace("|", ", ")) or None,
                agenda_url=DETAIL[chamber].format(identifier=identifier),
            )
        )
    return out


def parse_detail(body: bytes) -> tuple[bool, tuple[Item, ...]]:
    text = body.decode("utf-8", "replace")
    cancelled = bool(re.search(r"\bCancelled\.", text, re.I))
    found: list[Item] = []
    seen: set[tuple[str, int]] = set()
    for kind, number in _DETAIL_BILL.findall(text):
        bill = BillRef(BILL_TYPES[kind.lower()], int(number))
        if (bill.bill_type, bill.base_number) in seen:
            continue
        seen.add((bill.bill_type, bill.base_number))
        found.append(Item(bill, "executive_action", bill.identifier))
    return cancelled, tuple(found)


def meeting(row: ArchiveRow, detail: bytes | None, today: date) -> Meeting:
    cancelled, bills = parse_detail(detail) if detail is not None else (False, ())
    if not bills:
        bills = _bills(row.description)
    kind = _item_kind(row.description)
    if bills:
        bills = tuple(Item(i.bill, kind, i.description) for i in bills)
    status = "cancelled" if cancelled else ("held" if row.day < today else "scheduled")
    return Meeting(
        source_key=_key(row.chamber, row.day, row.committee, row.at),
        session_identifier=_session(row.day),
        chamber_id=CHAMBERS[row.chamber],
        committee_name=row.committee,
        kind="committee",
        starts_at=datetime.combine(row.day, row.at, ZONE),
        location=row.location,
        status=status,
        agenda_url=row.agenda_url,
        title=row.description or row.committee,
        items=bills,
    )


def commit(
    cur: Any, meeting: Meeting, raw_object_id: int | None, run_id: int, live: bool
) -> dict[str, int]:
    counts = commit_meeting(
        cur,
        meeting,
        jurisdiction_id=PA,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_object_id,
        run_id=run_id,
        live=live,
    )
    return counts


def _state(value: dict[str, Any]) -> dict[str, Any]:
    return {
        "feeds": dict(value.get("feeds") or {}),
        "tasks": value.get("tasks"),
        "task": int(value.get("task") or 0),
        "row": int(value.get("row") or 0),
        "checked_at": value.get("checked_at"),
    }


def run_live(ctx: RunContext, *, today: date) -> None:
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, PA).value)
    live = ctx.kind == "live" and bool(state["feeds"])
    for chamber, url in RSS.items():
        try:
            part = fast.get_part(ctx.client, f"schedule-{chamber}", url)
        except fast.FetchFailed as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": f"hearings/{chamber}", "error": str(e)})
            continue
        sha = part.sha256.hex()
        if state["feeds"].get(url) == sha:
            continue
        ids = ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"schedule/{chamber}"), (part,)))
        try:
            found = parse_rss(part.body, chamber, url)
        except ET.ParseError as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": f"hearings/{chamber}", "error": f"not XML: {e}"})
            continue
        for meeting in found:
            for name, n in commit(
                ctx.conn.cursor(), meeting, ids[f"schedule-{chamber}"], ctx.run_id, live
            ).items():
                ctx.counts[name] += n
        ctx.conn.commit()
        if found:
            counts = cancel_missing_meetings(
                ctx.conn.cursor(),
                prefix=f"{PREFIX}{CHAMBER_NAME[chamber]}:",
                present={m.source_key for m in found},
                now=ctx.now,
                timezone=TZ,
                source=SOURCE,
                raw_object_id=None,
                run_id=ctx.run_id,
                live=live,
            )
            for name, n in counts.items():
                ctx.counts[name] += n
        state["feeds"][url] = sha
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, PA, Cursor(state))


def _tasks(today: date) -> list[list[Any]]:
    years = list(range(2025, today.year + 1))
    return [[chamber, year] for chamber in ("H", "S") for year in years]


def run_backfill(ctx: RunContext, *, floors: date, today: date) -> None:
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, PA).value)
    if state["tasks"] is None:
        state["tasks"] = _tasks(today)
        save_cursor(ctx.conn, HEARINGS_SOURCE, PA, Cursor(state))
    tasks = state["tasks"] or []
    while state["task"] < len(tasks):
        chamber, year = tasks[state["task"]]
        url = archive_url(int(year), str(chamber))
        try:
            part = fast.get_part(ctx.client, f"archive-{chamber}-{year}", url)
        except fast.FetchFailed as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": f"archive/{chamber}/{year}", "error": str(e)})
            state["task"] += 1
            state["row"] = 0
            save_cursor(ctx.conn, HEARINGS_SOURCE, PA, Cursor(state))
            continue
        if state["row"] == 0:
            ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"archive/{chamber}/{year}"), (part,)))
        try:
            rows = parse_archive(part.body)
        except (KeyError, TypeError, ValueError) as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": f"archive/{chamber}/{year}", "error": f"bad archive: {e}"})
            state["task"] += 1
            state["row"] = 0
            save_cursor(ctx.conn, HEARINGS_SOURCE, PA, Cursor(state))
            continue
        while state["row"] < len(rows):
            row = rows[state["row"]]
            if row.day >= floors:
                cur = ctx.conn.cursor()
                cur.execute(
                    "select 1 from core.hearings where source_key = %s",
                    (_key(row.chamber, row.day, row.committee, row.at),),
                )
                if cur.fetchone() is None:
                    detail = None
                    raw_id = None
                    try:
                        detail_part = fast.get_part(ctx.client, "meeting", row.agenda_url or "")
                    except fast.FetchFailed as e:
                        ctx.conn.rollback()
                        ctx.errors.append(
                            {"ref": row.agenda_url or row.identifier, "error": str(e)}
                        )
                    else:
                        ids = ctx.sink(
                            RawObject(
                                RawRef(HEARINGS_SOURCE, f"meeting/{row.identifier}"),
                                (detail_part,),
                            )
                        )
                        detail = detail_part.body
                        raw_id = ids.get("meeting")
                    found = meeting(row, detail, today)
                    for name, n in commit(
                        ctx.conn.cursor(), found, raw_id, ctx.run_id, False
                    ).items():
                        ctx.counts[name] += n
            state["row"] += 1
            save_cursor(ctx.conn, HEARINGS_SOURCE, PA, Cursor(state))
        state["task"] += 1
        state["row"] = 0
        save_cursor(ctx.conn, HEARINGS_SOURCE, PA, Cursor(state))
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, PA, Cursor(state))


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
        jurisdiction_id=PA,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


def run_hearings_live(conn: Any, client: Any, store: Any, *, now: datetime | None = None) -> Any:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, HEARINGS_SOURCE, PA).value
    session = fast.in_session(conn, PA, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=False,
        checked_at=cursor.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("pa-palegis"),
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
