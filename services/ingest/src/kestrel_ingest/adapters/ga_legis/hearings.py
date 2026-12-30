"""Georgia committee meetings (K-510, decision 0560).

The General Assembly's own API answers `GET /api/meetings?startDate=YYYY-MM-DD&endDate=...` with
every committee meeting in the range, an opaque id, its start, subject, location, chamber and
an agenda PDF. The API is the same public, keyless service the site's Angular app reads
(`api.py`). The agenda PDFs name the bills on each agenda.

The live step reads today through the next 60 days; the backfill reads one month at a time from
January 2025. A meeting that leaves the upcoming list is cancelled; a past one is left alone.

The API can list one meeting twice, under two calendar item ids: same chamber, start, subject,
room and agenda (a copy made to add the video link). Those rows are one meeting, stored once
under the smaller id; the other id still counts as listed, so a meeting stored under it before
K-622 is never cancelled for it (decision 0647).
"""

from __future__ import annotations

import hashlib
import io
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode, urljoin, urlsplit
from zoneinfo import ZoneInfo

import pypdf

from kestrel_ingest.adapters.ga_legis import api
from kestrel_ingest.adapters.ga_legis.parse import LOWER, UPPER
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

GA = "ocd-jurisdiction/country:us/state:ga/government"
SOURCE = api.SOURCE
TZ = api.TZ
HEARINGS_SOURCE = f"{SOURCE}-hearings"
PREFIX = f"{SOURCE}:hearing:"
ZONE = ZoneInfo(TZ)
CHAMBER = {1: LOWER, 2: UPPER}
LIVE_DAYS = 60
_BILL = re.compile(r"\b(HB|SB|HR|SR)\s*(\d+)\b", re.I)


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
    identifier: str
    subject: str
    committee: str
    chamber_id: str
    starts_at: datetime
    location: str | None
    agenda_url: str | None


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
    return " ".join((text or "").split())


def _session(day: date) -> str:
    start = day.year if day.year % 2 else day.year - 1
    return f"{start}_{str(start + 1)[2:]}"


def _committee(subject: str) -> str:
    return re.sub(r"\s+Committee$", "", _clean(subject), flags=re.I)


def meetings_url(start: date, end: date, chamber: int | None = None) -> str:
    params: dict[str, str] = {"startDate": start.isoformat(), "endDate": end.isoformat()}
    if chamber is not None:
        params["chamber"] = str(chamber)
    return f"{api.API}meetings?{urlencode(params)}"


AGENDA_BASE = "https://www.legis.ga.gov/"


def agenda_url(uri: str) -> str | None:
    """The agenda's absolute URL. A relative link is read against the legislature's site; a link
    that still names no web host is not a document the source points to, so the meeting is kept
    without an agenda instead of failing the run."""
    if not uri.strip():
        return None
    url = urljoin(AGENDA_BASE, quote(uri.strip(), safe=":/?&=%,"))
    parts = urlsplit(url)
    return url if parts.scheme in ("http", "https") and parts.netloc else None


def _same_meeting(ref: HearingRef) -> tuple[str, str, str, str, str]:
    """What makes two listed rows one meeting: the source copies a calendar item under a new id
    (K-622)."""
    return (
        ref.chamber_id,
        ref.starts_at.isoformat(),
        ref.subject.casefold(),
        (ref.location or "").casefold(),
        ref.agenda_url or "",
    )


def listed_keys(body: bytes) -> set[str]:
    """Every source key the answer lists, copies included: a meeting stored under a copy's id is
    still listed, so a cancellation never fires for it."""
    return {
        f"{PREFIX}{row['id']}"
        for row in json.loads(body)
        if isinstance(row, dict) and row.get("id")
    }


def parse_meetings(body: bytes) -> list[HearingRef]:
    """Each listed meeting once. A copy of a meeting under a second id folds into the copy with
    the smaller id, so the key does not depend on the order the API answers in."""
    found: dict[tuple[str, str, str, str, str], HearingRef] = {}
    for ref in _parse_rows(body):
        same = _same_meeting(ref)
        if same not in found or ref.identifier < found[same].identifier:
            found[same] = ref
    return list(found.values())


def _parse_rows(body: bytes) -> list[HearingRef]:
    rows = json.loads(body)
    out: list[HearingRef] = []
    for row in rows:
        try:
            identifier = str(row["id"])
            started = datetime.fromisoformat(str(row["start"]))
            chamber = int(row["chamber"])
            subject = _clean(str(row.get("subject") or "Committee"))
        except (KeyError, TypeError, ValueError):
            continue
        if chamber not in CHAMBER:
            continue
        uri = row.get("agendaUri")
        out.append(
            HearingRef(
                source_key=f"{PREFIX}{identifier}",
                identifier=identifier,
                subject=subject,
                committee=_committee(subject),
                chamber_id=CHAMBER[chamber],
                starts_at=started,
                location=_clean(row.get("location")) or None,
                agenda_url=agenda_url(str(uri)) if uri else None,
            )
        )
    return out


def _pdf_text(body: bytes) -> str:
    try:
        reader = pypdf.PdfReader(io.BytesIO(body))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception:  # noqa: BLE001 - a broken PDF is a logged failure, not a guess
        return ""


def meeting(ref: HearingRef, pdf: bytes | None) -> Meeting:
    items: list[Item] = []
    seen: set[tuple[str, int]] = set()
    text = _pdf_text(pdf) if pdf else ""
    for kind, number in _BILL.findall(text):
        key = (kind.upper(), int(number))
        if key in seen:
            continue
        seen.add(key)
        items.append(Item(BillRef(key[0], key[1]), "public_hearing", f"{key[0]} {key[1]}"))
    status = "cancelled" if "cancelled" in text.lower() else "scheduled"
    return Meeting(
        source_key=ref.source_key,
        session_identifier=_session(ref.starts_at.date()),
        chamber_id=ref.chamber_id,
        committee_name=ref.committee,
        kind="joint_committee" if "joint" in ref.subject.lower() else "committee",
        starts_at=ref.starts_at,
        location=ref.location,
        status=status,
        agenda_url=ref.agenda_url,
        title=ref.subject,
        items=tuple(items),
    )


def commit(
    cur: Any, meeting: Meeting, raw_object_id: int | None, run_id: int, live: bool
) -> dict[str, int]:
    counts = commit_meeting(
        cur,
        meeting,
        jurisdiction_id=GA,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_object_id,
        run_id=run_id,
        live=live,
    )
    return counts


def _state(value: dict[str, Any]) -> dict[str, Any]:
    return {
        "seen": dict(value.get("seen") or {}),
        "meetings": value.get("meetings"),
        "month": value.get("month"),
        "through": value.get("through"),
        "checked_at": value.get("checked_at"),
    }


def _read_agenda(
    ctx: RunContext, ref: HearingRef, live: bool, previous: str | None
) -> tuple[bool, str | None]:
    if ref.agenda_url is None:
        count = commit(ctx.conn.cursor(), meeting(ref, None), None, ctx.run_id, live)
        for name, n in count.items():
            ctx.counts[name] += n
        ctx.conn.commit()
        return True, None
    try:
        part = fast.get_part(ctx.client, "agenda", ref.agenda_url)
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": ref.source_key, "error": str(e)})
        return False, previous
    sha = part.sha256.hex()
    if previous == sha:
        return True, previous
    key = hashlib.sha256(ref.identifier.encode()).hexdigest()[:16]
    ids = ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"agenda/{key}"), (part,)))
    try:
        for name, n in commit(
            ctx.conn.cursor(), meeting(ref, part.body), ids["agenda"], ctx.run_id, live
        ).items():
            ctx.counts[name] += n
        ctx.conn.commit()
    except Exception as e:  # noqa: BLE001 - one bad agenda is a partial run
        ctx.conn.rollback()
        ctx.errors.append({"ref": ref.source_key, "error": f"{type(e).__name__}: {e}"})
        return False, previous
    return True, sha


def run_live(ctx: RunContext, *, today: date) -> None:
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, GA).value)
    live = ctx.kind == "live" and bool(state["seen"])
    try:
        part = fast.get_part(
            ctx.client, "meetings", meetings_url(today, today + timedelta(days=LIVE_DAYS))
        )
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": "hearings/meetings", "error": str(e)})
        return
    sha = part.sha256.hex()
    if state["meetings"] != sha:
        ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"meetings/{today.isoformat()}"), (part,)))
        state["meetings"] = sha
    found = parse_meetings(part.body)
    for ref in found:
        previous = state["seen"].get(ref.source_key)
        ok, stamp = _read_agenda(ctx, ref, live, previous)
        if ok:
            state["seen"][ref.source_key] = stamp
    if found:
        counts = cancel_missing_meetings(
            ctx.conn.cursor(),
            prefix=PREFIX,
            present={ref.source_key for ref in found} | listed_keys(part.body),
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
    save_cursor(ctx.conn, HEARINGS_SOURCE, GA, Cursor(state))


def _month_end(day: date) -> date:
    if day.month == 12:
        return date(day.year, 12, 31)
    return date(day.year, day.month + 1, 1) - timedelta(days=1)


def _next_month(day: date) -> date:
    return date(day.year + 1, 1, 1) if day.month == 12 else date(day.year, day.month + 1, 1)


def run_backfill(ctx: RunContext, *, floors: date, today: date) -> None:
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, GA).value)
    month = date.fromisoformat(state["month"]) if state["month"] else floors.replace(day=1)
    through = date.fromisoformat(state["through"]) if state["through"] else today.replace(day=1)
    while month <= through:
        end = _month_end(month)
        try:
            part = fast.get_part(ctx.client, "meetings", meetings_url(month, end))
        except fast.FetchFailed as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": f"hearings/{month:%Y-%m}", "error": str(e)})
        else:
            ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"meetings/{month:%Y-%m}"), (part,)))
            for ref in parse_meetings(part.body):
                if ref.starts_at.date() < floors:
                    continue
                cur = ctx.conn.cursor()
                cur.execute("select 1 from core.hearings where source_key = %s", (ref.source_key,))
                if cur.fetchone() is None:
                    _read_agenda(ctx, ref, False, None)
        month = _next_month(month)
        state["month"] = month.isoformat()
        state["through"] = through.isoformat()
        save_cursor(ctx.conn, HEARINGS_SOURCE, GA, Cursor(state))
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, GA, Cursor(state))


def run_cycle(
    conn: Any,
    client: Any,
    store: Any,
    *,
    kind: RunKind,
    now: datetime,
    today: date,
    floors: date,
    clock: Any = None,
) -> Any:
    session = kind == "live"
    georgia = api.GeorgiaClient(client, clock=clock) if clock else api.GeorgiaClient(client)

    def work(ctx: RunContext) -> None:
        if kind == "backfill":
            run_backfill(ctx, floors=floors, today=today)
        else:
            run_live(ctx, today=today)

    return fast.run_cycle(
        conn,
        georgia,
        store,
        source=HEARINGS_SOURCE,
        jurisdiction_id=GA,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


def run_hearings_live(conn: Any, client: Any, store: Any, *, now: datetime | None = None) -> Any:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, HEARINGS_SOURCE, GA).value
    session = fast.in_session(conn, GA, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=False,
        checked_at=cursor.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("ga-legis"),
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
