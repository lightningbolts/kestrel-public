"""New York Senate standing committee meetings (K-546, decision 0600).

The Senate publishes its weekly committee agendas through Open Legislation (v3), the same
legislature-issued, free API the bill adapter reads with `NEW_YORK_API_KEY` (decision 0045).
`/agendas/meetings/{from}/{to}` lists each committee's meeting in a window, and one
`/agendas/{year}/{number}/{committee}` response holds every addendum's meeting time and the
bills on its agenda. Every call goes through `KeyedClient`, so the key stays out of the stored
URL, the raw object, the run log and every error.

Each meeting is a standalone `core.hearings` row written through
`pipeline.commit.commit_meeting`: the Senate's chamber, the committee by its printed name
(resolved to the stored roster row, never written here), its New York start time, room and
status, and one agenda item per bill linked by its base print number. A meeting more than 14
days past is not re-read on a live run: its agenda cannot change once its week ends.

An addendum is not always a meeting of its own. The Senate posts a change to a meeting as an
addendum on the same agenda: "The meeting of the Committee on Health previously scheduled for
12:00 noon ... will now occur at 11:45 am", a new room, a postponement, or a note at the very same
time. Such a notice revises the committee's meeting it follows and is stored on that meeting's
row: its new time and room, or `cancelled` when it says the meeting is postponed or cancelled.
An off-the-floor addendum (no set time, listed at midnight) with no notice is its own meeting.
The notice's own key still counts as listed, so a row stored under it before K-622 is never
cancelled for it (decision 0647).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.ny_nysenate import endpoints
from kestrel_ingest.adapters.ny_nysenate.hearings import BillRef, Item, Meeting
from kestrel_ingest.adapters.ny_nysenate.parse import (
    NY,
    SOURCE,
    TZ,
    UPPER,
    ShapeChanged,
    loads,
    session_identifier,
)
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import cancel_missing_meetings, commit_meeting
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

MEETINGS_SOURCE = f"{SOURCE}-senate-meetings"
PREFIX = f"{SOURCE}:senate-meeting:"
AGENDA_WEB = "https://www.nysenate.gov/legislation/agendas/{year}/{number}"
ZONE = ZoneInfo(TZ)
LIVE_PAST = timedelta(days=7)
LIVE_AHEAD = timedelta(days=21)
STALE = timedelta(days=14)  # an agenda this far past its meeting cannot change
_PRINT_NO = re.compile(r"^([A-Z]+)(\d+)$")
# "The meeting of the Committee on X (that was) previously/originally scheduled ..." (K-622).
_NOTICE = re.compile(
    r"^the meeting of the committee on .+?\b(?:previously |originally )?scheduled\b", re.I | re.S
)
_CALLED_OFF = re.compile(r"\b(?:postponed|cancell?ed)\b", re.I)


@dataclass(frozen=True)
class SenateMeeting:
    """One committee's meeting on one agenda and addendum: a list row plus its agenda."""

    year: int
    number: int
    committee: str
    addendum: str
    starts_at: datetime
    location: str | None
    notes: str

    @property
    def source_key(self) -> str:
        marker = self.addendum or "-"
        return f"{PREFIX}{self.year}/{self.number}/{self.committee}/{marker}"

    @property
    def session_identifier(self) -> str:
        return session_identifier(self.year)

    @property
    def agenda_url(self) -> str:
        return AGENDA_WEB.format(year=self.year, number=self.number)

    @property
    def group(self) -> str:
        """The agenda response that holds this meeting: year, number and committee."""
        return f"{self.year}/{self.number}/{self.committee}"


@dataclass(frozen=True)
class Folded:
    """One meeting of a committee on one agenda: the addendum that posted it, with the notices
    that revised it folded in (K-622). `ref` carries the meeting's latest time and room."""

    ref: SenateMeeting
    addenda: tuple[str, ...]
    cancelled: bool = False


def _is_notice(ref: SenateMeeting) -> bool:
    return bool(_NOTICE.match(ref.notes))


def _off_the_floor(ref: SenateMeeting) -> bool:
    return ref.starts_at.time() == time(0, 0)


def fold(rows: list[SenateMeeting]) -> list[Folded]:
    """The meetings of one committee's agenda, each once. Addenda are read in order; a notice
    revises the latest meeting before it, and an addendum at the same set time as an earlier
    meeting adds to that meeting. Anything else is a meeting of its own."""
    out: list[Folded] = []
    for ref in sorted(rows, key=lambda r: (r.addendum, r.source_key)):
        same_time = [
            i
            for i, f in enumerate(out)
            if f.ref.starts_at == ref.starts_at and not _off_the_floor(ref)
        ]
        if out and _is_notice(ref):
            i = len(out) - 1
        elif same_time:
            i = same_time[-1]
        else:
            out.append(Folded(ref, (ref.addendum,)))
            continue
        target = out[i]
        if _is_notice(ref) and _CALLED_OFF.search(ref.notes):
            out[i] = replace(target, addenda=(*target.addenda, ref.addendum), cancelled=True)
            continue
        moved = replace(
            target.ref,
            starts_at=ref.starts_at if _is_notice(ref) else target.ref.starts_at,
            location=ref.location or target.ref.location,
        )
        out[i] = Folded(moved, (*target.addenda, ref.addendum), cancelled=False)
    return out


def _clean(text: Any) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(text or ""))).split())


def _get(obj: Any, *path: str) -> Any:
    for name in path:
        if not isinstance(obj, dict) or name not in obj:
            raise ShapeChanged(f"no {'.'.join(path)} in the Open Legislation response")
        obj = obj[name]
    return obj


def _items(obj: Any, *path: str) -> list[Any]:
    block = _get(obj, *path) if path else obj
    if block is None:
        return []
    items = _get(block, "items")
    if not isinstance(items, list):
        raise ShapeChanged(f"{'.'.join(path)}.items is not a list")
    return items


def _local(value: Any) -> datetime:
    """An Open Legislation local date-time, as New York wall time."""
    try:
        found = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as e:
        raise ShapeChanged(f"not a date-time: {value!r}") from e
    return found.replace(tzinfo=ZONE) if found.tzinfo is None else found.astimezone(ZONE)


def _bill_ref(base_print_no: str) -> BillRef:
    m = _PRINT_NO.match(base_print_no.strip())
    if not m:
        raise ShapeChanged(f"not a base print number: {base_print_no!r}")
    return BillRef(m[1], int(m[2]))


def parse_meetings(body: bytes) -> list[SenateMeeting]:
    """Every Senate committee meeting on the list, each once, in start-time order."""
    found: dict[str, SenateMeeting] = {}
    for item in _items(loads(body), "result"):
        committee = _get(item, "committeeId")
        if str(_get(committee, "chamber")) != "SENATE":
            continue
        agenda = _get(item, "agendaId")
        meeting = _get(item, "meeting")
        starts_at = _local(_get(meeting, "meetingDateTime"))
        ref = SenateMeeting(
            year=int(_get(agenda, "year")),
            number=int(_get(agenda, "number")),
            committee=str(_get(committee, "name")),
            addendum=str(item.get("addendum") or "").strip(),
            starts_at=starts_at,
            location=_clean(meeting.get("location")) or None,
            notes=_clean(meeting.get("notes")),
        )
        found[ref.source_key] = ref
    return sorted(found.values(), key=lambda m: (m.starts_at, m.source_key))


def parse_agenda(body: bytes) -> dict[str, tuple[Item, ...]]:
    """The bills of each addendum on one committee's agenda, by addendum id ('' is the first)."""
    addenda: dict[str, tuple[Item, ...]] = {}
    result = _get(loads(body), "result")
    for entry in _items(result, "committee", "addenda"):
        addendum = str(entry.get("addendumId") or "").strip()
        items: list[Item] = []
        seen: set[str] = set()
        for bill in _items(entry, "bills"):
            info = bill.get("billInfo") if isinstance(bill.get("billInfo"), dict) else {}
            ref = _bill_ref(str(_get(bill, "billId", "basePrintNo")))
            if ref.identifier in seen:
                continue
            seen.add(ref.identifier)
            description = _clean(info.get("title")) or ref.identifier
            items.append(Item(bill=ref, item_kind="other", description=description))
        addenda[addendum] = tuple(items)
    return addenda


def folded_items(found: Folded, addenda: dict[str, tuple[Item, ...]]) -> tuple[Item, ...]:
    """The bills of every addendum folded into one meeting, each once, in agenda order."""
    out: list[Item] = []
    seen: set[str] = set()
    for addendum in found.addenda:
        for item in addenda.get(addendum, ()):
            key = item.bill.identifier if item.bill is not None else item.description
            if key not in seen:
                seen.add(key)
                out.append(item)
    return tuple(out)


def meeting(
    ref: SenateMeeting, items: tuple[Item, ...], *, now: datetime, cancelled: bool = False
) -> Meeting:
    """A list row and its agenda, as the shared meeting writer takes it."""
    status = "cancelled" if cancelled else "held" if ref.starts_at < now else "scheduled"
    return Meeting(
        source_key=ref.source_key,
        session_identifier=ref.session_identifier,
        chamber_id=UPPER,
        committee_name=ref.committee,
        kind="committee",
        starts_at=ref.starts_at,
        location=ref.location,
        status=status,
        agenda_url=ref.agenda_url,
        title=ref.notes or f"{ref.committee} committee meeting",
        items=items,
    )


def commit(
    cur: Any, found: Meeting, raw_object_id: int | None, run_id: int, live: bool
) -> dict[str, int]:
    return commit_meeting(
        cur,
        found,
        jurisdiction_id=NY,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_object_id,
        run_id=run_id,
        live=live,
    )


def _state(value: dict[str, Any]) -> dict[str, Any]:
    backfill = value.get("backfill")
    return {
        "lists": dict(value.get("lists") or {}),
        "agendas": dict(value.get("agendas") or {}),
        "backfill": str(backfill) if backfill else None,
        "backfill_done": bool(value.get("backfill_done")),
        "checked_at": value.get("checked_at"),
    }


def _save(ctx: RunContext, state: dict[str, Any]) -> None:
    save_cursor(ctx.conn, MEETINGS_SOURCE, NY, Cursor(state))


def _window(
    ctx: RunContext,
    client: Any,
    state: dict[str, Any],
    *,
    start: date,
    end: date,
    live: bool,
) -> bool:
    """Read one complete window: the meeting list, then each changed agenda. False when the
    list could not be read, so a cancellation never runs on a partial window."""
    try:
        listing = fast.get_part(client, "meetings", endpoints.meetings(start, end))
    except endpoints.KeyRejected:
        ctx.conn.rollback()
        ctx.counts["key_rejected"] += 1
        return False
    except fast.FetchFailed as e:
        ctx.conn.rollback()
        ctx.errors.append({"ref": f"senate-meetings/{start}/{end}", "error": str(e)})
        return False
    sha = listing.sha256.hex()
    window_key = f"{start}/{end}"
    list_id: int | None = None
    if state["lists"].get(window_key) != sha:
        list_id = ctx.sink(
            RawObject(RawRef(MEETINGS_SOURCE, f"meetings/{window_key}"), (listing,))
        )["meetings"]
        state["lists"][window_key] = sha
    try:
        found = parse_meetings(listing.body)
    except Exception as e:  # noqa: BLE001 - a changed shape is a partial run, not a guess
        ctx.conn.rollback()
        ctx.errors.append(
            {"ref": f"senate-meetings/{start}/{end}", "error": f"{type(e).__name__}: {e}"}
        )
        return False

    groups: dict[str, list[SenateMeeting]] = {}
    for ref in found:
        groups.setdefault(ref.group, []).append(ref)
    # Every listed addendum's key, a folded notice's too: a row stored under a notice's key
    # before K-622 is listed, not dropped (decision 0647).
    present = {ref.source_key for ref in found}
    stale_before = ctx.now - STALE

    for group, rows in sorted(groups.items(), key=lambda g: g[1][0].starts_at):
        if live and state["agendas"].get(group) and max(r.starts_at for r in rows) < stale_before:
            continue
        first = rows[0]
        try:
            part = fast.get_part(
                client, "agenda", endpoints.agenda(first.year, first.number, first.committee)
            )
        except endpoints.KeyRejected:
            ctx.conn.rollback()
            ctx.counts["key_rejected"] += 1
            return False
        except fast.FetchFailed as e:
            ctx.conn.rollback()
            ctx.errors.append({"ref": f"senate-agenda/{group}", "error": str(e)})
            continue
        agenda_sha = part.sha256.hex()
        agenda_id: int | None = None
        if state["agendas"].get(group) != agenda_sha:
            agenda_id = ctx.sink(RawObject(RawRef(MEETINGS_SOURCE, f"agenda/{group}"), (part,)))[
                "agenda"
            ]
            state["agendas"][group] = agenda_sha
        try:
            addenda = parse_agenda(part.body)
        except Exception as e:  # noqa: BLE001 - one bad agenda is a partial run
            ctx.conn.rollback()
            ctx.errors.append(
                {"ref": f"senate-agenda/{group}", "error": f"{type(e).__name__}: {e}"}
            )
            continue
        for found_meeting in fold(rows):
            ref = found_meeting.ref
            try:
                counts = commit(
                    ctx.conn.cursor(),
                    meeting(
                        ref,
                        folded_items(found_meeting, addenda),
                        now=ctx.now,
                        cancelled=found_meeting.cancelled,
                    ),
                    agenda_id or list_id,
                    ctx.run_id,
                    live,
                )
                ctx.conn.commit()
            except Exception as e:  # noqa: BLE001 - one bad meeting is a partial run
                ctx.conn.rollback()
                ctx.errors.append({"ref": ref.source_key, "error": f"{type(e).__name__}: {e}"})
                continue
            for name, n in counts.items():
                ctx.counts[name] += n
            ctx.counts["senate_meetings"] += 1

    counts = cancel_missing_meetings(
        ctx.conn.cursor(),
        prefix=PREFIX,
        present=present,
        now=ctx.now,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=list_id,
        run_id=ctx.run_id,
        live=live,
    )
    for name, n in counts.items():
        ctx.counts[name] += n
    ctx.conn.commit()
    return True


def run(ctx: RunContext, *, start: date, end: date, key: str | None = None) -> None:
    """Read one window of Senate meetings. No key skips the Senate part, as decision 0045 says."""
    if key is None:
        key = endpoints.api_key()
    if not key:
        return
    state = _state(load_cursor(ctx.conn, MEETINGS_SOURCE, NY).value)
    live = ctx.kind == "live" and bool(state["lists"])
    if _window(ctx, endpoints.KeyedClient(ctx.client, key), state, start=start, end=end, live=live):
        state["checked_at"] = ctx.now.isoformat()
    _save(ctx, state)


def run_live(ctx: RunContext, *, today: date) -> None:
    """The Senate meeting step of the NY live run: a week behind and three weeks ahead."""
    run(ctx, start=today - LIVE_PAST, end=today + LIVE_AHEAD)


def _next_month(day: date) -> date:
    return date(day.year + (day.month == 12), day.month % 12 + 1, 1)


def _month_end(day: date) -> date:
    return _next_month(date(day.year, day.month, 1)) - timedelta(days=1)


def run_backfill(ctx: RunContext, *, floors: date, today: date, key: str | None = None) -> None:
    """Walk Senate meetings month by month, as a backfill (no events, no deliveries), and
    resume from the saved month on the next start."""
    if key is None:
        key = endpoints.api_key()
    if not key:
        return
    state = _state(load_cursor(ctx.conn, MEETINGS_SOURCE, NY).value)
    if state["backfill_done"]:
        return
    start = date.fromisoformat(state["backfill"]) if state["backfill"] else floors
    if start < floors:
        start = floors
    if start > today:
        state["backfill"] = None
        state["backfill_done"] = True
        _save(ctx, state)
        return
    client = endpoints.KeyedClient(ctx.client, key)
    while start <= today:
        end = min(_month_end(start), today)
        if not _window(ctx, client, state, start=start, end=end, live=False):
            _save(ctx, state)
            return
        nxt = _next_month(start)
        if nxt > today:
            state["backfill"] = None
            state["backfill_done"] = True
        else:
            state["backfill"] = nxt.isoformat()
        _save(ctx, state)
        start = nxt
