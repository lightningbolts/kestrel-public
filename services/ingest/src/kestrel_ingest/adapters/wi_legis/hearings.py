"""Wisconsin committee meetings (K-512, decision 0562).

The Legislature's committee schedule (`committeeschedule.legis.wisconsin.gov`) has a print view
for any week:

    /?StartDate=YYYY-MM-DD&CommitteeID=-1&CommItemVisibleName=&TopicID=-1&
      ViewType=listWeek&Print=true

It is the same page the live bill runner already reads for today's meetings, but the print view
is small (about 10 KB), gives every meeting of the week, its committee, kind, time, room, and the
proposals on its agenda. The source marks a meeting `REVISED:` or `CANCELED:` in its notice.

The live step reads the current week and the following five; the backfill walks every week from
January 2025 to this week. A meeting's source key includes its week, so `cancel_missing_meetings`
touches only the week it has just read. A meeting that passed stays stored as the source left it:
the source does not say a past meeting was held.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.wi_legis import parse
from kestrel_ingest.adapters.wi_legis.parse import WI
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
ZONE = ZoneInfo(TZ)
LIVE_WEEKS = 6
FLOOR = date(2025, 1, 1)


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


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _key(week: date, m: parse.ScheduleMeeting) -> str:
    digest = hashlib.sha256(
        f"{m.committee}|{m.starts_at.isoformat()}|{m.kind}".encode()
    ).hexdigest()[:16]
    return f"{PREFIX}{week.isoformat()}:{digest}"


def meetings(body: bytes, week: date, *, floors: date = FLOOR) -> list[Meeting]:
    """The week's print view as Kestrel meetings, in the source's order."""
    out: list[Meeting] = []
    for found in parse.schedule_meetings(body):
        if found.day < floors:
            continue
        items = tuple(
            Item(bill=b, item_kind="public_hearing", description=b.identifier) for b in found.bills
        )
        out.append(
            Meeting(
                source_key=_key(week, found),
                session_identifier=str(parse.session_year(found.day)),
                chamber_id=found.chamber_id,
                committee_code=None,
                committee_name=found.committee,
                kind="joint_committee" if found.chamber_id is None else "committee",
                starts_at=found.starts_at,
                location=found.location,
                status=found.status,
                agenda_url=parse.schedule_url(week),
                title=f"{found.committee}: {found.kind}",
                items=items,
            )
        )
    return out


def _state(value: dict[str, Any]) -> dict[str, Any]:
    return {
        "weeks": dict(value.get("weeks") or {}),
        "next_week": value.get("next_week"),
        "checked_at": value.get("checked_at"),
    }


def _read(ctx: RunContext, week: date, state: dict[str, Any]) -> bool:
    """Read one week, storing the payload only when its bytes changed (rule 4)."""
    try:
        part = fast.get_part(ctx.client, f"schedule-{week.isoformat()}", parse.schedule_url(week))
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": f"hearings/{week.isoformat()}", "error": str(e)})
        return False
    live = ctx.kind == "live" and bool(state["weeks"])
    # Compared without the name of the server that answered (decision 0975).
    if volatile.changed(state["weeks"], week.isoformat(), HEARINGS_SOURCE, part.body):
        ctx.sink(RawObject(RawRef(HEARINGS_SOURCE, f"week/{week.isoformat()}"), (part,)))
    try:
        found = meetings(part.body, week)
    except Exception as e:  # noqa: BLE001 - one bad week is a partial run
        ctx.conn.rollback()
        ctx.errors.append(
            {"ref": f"hearings/{week.isoformat()}", "error": f"{type(e).__name__}: {e}"}
        )
        return False
    for meeting in found:
        counts = commit_meeting(
            ctx.conn.cursor(),
            meeting,
            jurisdiction_id=WI,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=None,
            run_id=ctx.run_id,
            live=live,
        )
        for name, n in counts.items():
            ctx.counts[name] += n
    ctx.conn.commit()
    if ctx.kind == "live":
        counts = cancel_missing_meetings(
            ctx.conn.cursor(),
            prefix=f"{PREFIX}{week.isoformat()}:",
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
        ctx.conn.commit()
    return True


def run_live(ctx: RunContext, *, today: date) -> None:
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, WI).value)
    start = monday(today)
    for i in range(LIVE_WEEKS):
        _read(ctx, start + timedelta(days=7 * i), state)
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, WI, Cursor(state))


def run_backfill(ctx: RunContext, *, today: date) -> None:
    state = _state(load_cursor(ctx.conn, HEARINGS_SOURCE, WI).value)
    week = date.fromisoformat(state["next_week"]) if state["next_week"] else monday(FLOOR)
    end = monday(today)
    while week <= end:
        if not _read(ctx, week, state):
            save_cursor(ctx.conn, HEARINGS_SOURCE, WI, Cursor(state))
            return
        week += timedelta(days=7)
        state["next_week"] = week.isoformat()
        save_cursor(ctx.conn, HEARINGS_SOURCE, WI, Cursor(state))
    state["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, HEARINGS_SOURCE, WI, Cursor(state))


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
            run_backfill(ctx, today=today)
        else:
            run_live(ctx, today=today)

    return fast.run_cycle(
        conn,
        client,
        store,
        source=HEARINGS_SOURCE,
        jurisdiction_id=WI,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


def run_hearings_live(conn: Any, client: Any, store: Any, *, now: datetime | None = None) -> Any:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, HEARINGS_SOURCE, WI).value
    session = fast.in_session(conn, WI, today)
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
