"""Kansas committee hearings into core.hearings (K-513, decision 0563).

The Legislature's KLISS API is the source: `kslegislature.gov/api/v1/hearings/?biennium=b2025_26`
lists every committee hearing of the biennium, newest first, in pages of 500. Each row is one
bill on an agenda: the committee (`committee_kpid`, `committee_title`), chamber, legislative date,
printed time, room, status (`scheduled` or `canceled`), hearing type, and the measure numbers. The
page's HTML twin is behind a Cloudflare challenge; the API is the same data and needs no key.

* **Live** (`step`), called from the fast adapter's own run after its bills: read from the newest
  row back until the page is older than `LOOKBACK` days. The rows ahead of that are all the
  meetings still to come, plus the recent past; a meeting still ahead that leaves the list is
  marked cancelled by the shared helper. A past meeting keeps its row.
* **Backfill** (`hearings_backfill`): every page of every biennium from `b2025_26` to the current
  one, silent and resumable (decision 0563).

**Skipping unchanged meetings** (K-1200, decision 0975). Every live run compared every meeting
row by row and changed none (325,523 rows a week). A meeting whose digest (every field the commit
reads) is the one committed before is not committed again. The memo of those digests is the cursor
`ks-kslegislature-hearings`. A meeting is remembered only when its commit found its session,
committee and every bill, so a bill loaded later is still linked; only the meetings seen in the run
are kept, so a meeting that left the list (and may have been cancelled) is committed in full when it
returns; the memo is cleared on each new Central day. It is crash safe: before the run's first real
commit (or cancel), an empty memo is written in that commit's own transaction, and the full memo is
saved only at the end of a clean step. A process killed in between leaves an empty memo, never one
naming a version the database no longer holds. The backfill empties it too.

A meeting is one committee, date and time; its rows' bills become the agenda. The API prints a
bogus `Z` on `hearing_datetime`, so the clock is read in Central (rule 7, as decision 0166). Every
payload is stored raw before it is parsed (rule 3). A measure Kestrel does not hold keeps its
printed number as a loose line (rule 6). No individual's name is stored (rule 11).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.ks_kslegislature import parse as P
from kestrel_ingest.adapters.ks_kslegislature.parse import KS, SOURCE, TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext, part_of
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import (
    cancel_missing_meetings,
    commit_meeting,
    commit_meeting_resolved,
)
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

API = P.API
PREFIX = f"{SOURCE}:hearing:"
MEMO = f"{SOURCE}-hearings"  # cursor: the digests of meetings committed whole (decision 0975)
CENTRAL = ZoneInfo(TZ)
PAGE = 500
LOOKBACK = 7  # days of past hearings a live read keeps, so a late change is seen
LIVE_PAGES = 8  # at most 4,000 rows a live run
FIRST_BIENNIUM = "b2025_26"
CHAMBERS = {"House": "ks-lower", "Senate": "ks-upper"}

_WHEN = "%I:%M %p"


class ShapeChanged(ValueError):
    """The API answered in a shape this parser does not know."""


@dataclass(frozen=True)
class Bill:
    bill_type: str
    base_number: int
    identifier: str


@dataclass(frozen=True)
class Item:
    bill: Bill | None
    item_kind: str
    description: str
    removed: bool = False


@dataclass(frozen=True)
class Meeting:
    key: str
    biennium: str
    chamber_id: str
    committee_name: str
    kind: str
    starts_at: datetime
    location: str | None
    status: str
    agenda_url: str | None
    title: str
    items: tuple[Item, ...]

    @property
    def source_key(self) -> str:
        return f"{PREFIX}{self.key}"

    @property
    def session_identifier(self) -> str:
        return P.session_identifier(self.biennium)

    @property
    def committee_code(self) -> None:
        return None


def hearings_url(biennium: str, offset: int = 0, limit: int = PAGE) -> str:
    return f"{API}/hearings/?biennium={biennium}&limit={limit}&offset={offset}"


def next_biennium(biennium: str) -> str:
    start = int(biennium[1:5]) + 2
    return f"b{start}_{(start + 1) % 100:02d}"


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _moment(row: dict[str, Any]) -> datetime:
    try:
        day = date.fromisoformat(str(row["hearing_date"]))
        clock = datetime.strptime(_text(row["hearing_time"]).upper(), _WHEN)
    except (KeyError, TypeError, ValueError) as e:
        raise ShapeChanged(f"Kansas hearing without a date or time: {e}") from e
    return datetime.combine(day, clock.time(), CENTRAL)


def _bills(row: dict[str, Any]) -> list[Bill]:
    out: list[Bill] = []
    for number in row.get("bill_numbers") or ():
        try:
            bill_type, base_number = P.split_billno(_text(number))
        except P.ShapeError:
            continue
        out.append(Bill(bill_type, base_number, f"{bill_type} {base_number}"))
    return out


def parse(body: bytes, biennium: str) -> list[Meeting]:
    try:
        data = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"hearings is not JSON: {e}") from e
    rows = data.get("results") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise ShapeChanged("hearings answer without results")
    found: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ShapeChanged("a hearings row is not an object")
        name = _text(row.get("committee_title"))
        key_pid = _text(row.get("committee_kpid"))
        if not name or not key_pid:
            continue  # no committee to link the meeting to
        chamber = CHAMBERS.get(_text(row.get("chamber")))
        if chamber is None:
            continue
        starts = _moment(row)
        key = f"{key_pid}:{starts:%Y%m%d}:{starts:%H%M}"
        slot = found.setdefault(
            key,
            {
                "biennium": biennium,
                "chamber_id": chamber,
                "committee_name": name,
                "starts_at": starts,
                "location": _text(row.get("room")) or None,
                "status": "scheduled",
                "bills": [],
            },
        )
        # One cancelled bill does not cancel the meeting; every row cancelled does (below).
        slot.setdefault("cancelled", True)
        if _text(row.get("status")).lower() != "canceled":
            slot["cancelled"] = False
        for bill in _bills(row):
            if all(b.identifier != bill.identifier for b in slot["bills"]):
                slot["bills"].append(bill)
    out: list[Meeting] = []
    for key, slot in found.items():
        items = tuple(Item(bill, "public_hearing", bill.identifier) for bill in slot["bills"])
        out.append(
            Meeting(
                key=key,
                biennium=slot["biennium"],
                chamber_id=slot["chamber_id"],
                committee_name=slot["committee_name"],
                kind="committee",
                starts_at=slot["starts_at"],
                location=slot["location"],
                status="cancelled" if slot["cancelled"] else "scheduled",
                agenda_url=None,
                title=f"{slot['committee_name']} hearing",
                items=items,
            )
        )
    return out


def _get(
    ctx: RunContext, biennium: str, offset: int, limit: int
) -> tuple[list[dict[str, Any]], int | None, int | None]:
    ref = f"hearings/{biennium}/{offset}"
    try:
        part = ctx.client.get(hearings_url(biennium, offset, limit))
    except Exception as e:
        ctx.errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})
        return [], None, None
    if part.status != 200:
        ctx.errors.append({"ref": ref, "error": f"HTTP {part.status}"})
        return [], None, None
    raw_id = ctx.sink(RawObject(RawRef(SOURCE, ref), (part_of("hearings", part),)))["hearings"]
    try:
        data = json.loads(part.body)
    except ValueError as e:
        ctx.errors.append({"ref": ref, "error": f"not JSON: {e}"})
        return [], None, raw_id
    rows = data.get("results") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        ctx.errors.append({"ref": ref, "error": "hearings answer without results"})
        return [], None, raw_id
    nxt = data.get("next_offset")
    ctx.counts["hearings_pages"] += 1
    ctx.counts["hearings_rows"] += len(rows)
    return rows, (int(nxt) if nxt is not None else None), raw_id


def _commit(ctx: RunContext, meeting: Meeting, raw_id: int | None, *, live: bool) -> None:
    from kestrel_ingest.adapters.ks_kslegislature.live import ensure_ks

    ensure_ks(ctx.conn, meeting.biennium)
    counts = commit_meeting(
        ctx.conn.cursor(),
        meeting,
        jurisdiction_id=KS,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_id,
        run_id=ctx.run_id,
        live=live and meeting.starts_at > ctx.now,
    )
    for name, n in counts.items():
        ctx.counts[name] += n
    ctx.conn.commit()


def digest(m: Meeting) -> str:
    """Everything the commit reads from a meeting, hashed."""
    items = [
        (
            None if i.bill is None else (i.bill.bill_type, i.bill.base_number, i.bill.identifier),
            i.item_kind,
            i.description,
            bool(getattr(i, "removed", False)),
        )
        for i in m.items
    ]
    fields = [
        m.source_key, m.session_identifier, m.chamber_id, m.committee_code, m.committee_name,
        m.kind, m.starts_at.isoformat(), m.location, m.status, m.agenda_url, m.title, items,
    ]  # fmt: skip
    return hashlib.sha256(json.dumps(fields, default=str).encode()).hexdigest()[:20]


def _write_memo(cur: Any, value: dict[str, Any]) -> None:
    """The memo cursor, written inside the caller's transaction (no commit)."""
    cur.execute(
        "insert into ingest.cursors (adapter, jurisdiction_id, cursor) values (%s, %s, %s::jsonb)"
        " on conflict (adapter, jurisdiction_id)"
        " do update set cursor = excluded.cursor, updated_at = now()",
        (MEMO, KS, json.dumps(value, sort_keys=True)),
    )


def forget_memo(conn: Any) -> None:
    """Empty the memo (the backfill writes meetings the memo does not know)."""
    _write_memo(conn.cursor(), {})
    conn.commit()


class _Memo:
    """The run's view of the memo: what was held, what this run committed whole or skipped."""

    def __init__(self, conn: Any, today: date) -> None:
        value = load_cursor(conn, MEMO, KS).value
        self.day = today.isoformat()
        digests = value.get("digests") if value.get("on") == self.day else None
        self.held: dict[str, str] = dict(digests) if isinstance(digests, dict) else {}
        self.kept: dict[str, str] = {}
        self.emptied = False


def _commit_step(
    ctx: RunContext, meeting: Meeting, raw_id: int | None, *, live: bool, memo: _Memo
) -> None:
    """Commit one meeting of the live step, or skip it when it was committed whole before."""
    d = digest(meeting)
    if memo.held.get(meeting.source_key) == d:
        memo.kept[meeting.source_key] = d
        ctx.counts["hearings_unchanged"] += 1
        return
    cur = ctx.conn.cursor()
    if not memo.emptied:
        # Crash safety: from this commit on, the stored memo names nothing.
        _write_memo(cur, {})
        memo.emptied = True
    counts, resolved = commit_meeting_resolved(
        cur,
        meeting,
        jurisdiction_id=KS,
        timezone=TZ,
        source=SOURCE,
        raw_object_id=raw_id,
        run_id=ctx.run_id,
        live=live and meeting.starts_at > ctx.now,
    )
    for name, n in counts.items():
        ctx.counts[name] += n
    ctx.conn.commit()
    if resolved:
        memo.kept[meeting.source_key] = d


def step(ctx: RunContext, *, live: bool, force: bool = False) -> None:
    """Read the current biennium from the newest hearing back past the lookback."""
    biennium = P.biennium_of(ctx.today)
    floor = ctx.today - timedelta(days=LOOKBACK)
    errors = len(ctx.errors)  # a clean step adds none
    offset = 0
    rows: list[dict[str, Any]] = []
    raw_id: int | None = None
    pages = 0
    complete = True
    while True:
        page, nxt, page_raw = _get(ctx, biennium, offset, PAGE)
        rows.extend(page)
        pages += 1
        raw_id = page_raw if raw_id is None else raw_id
        if not page:
            break
        try:
            oldest = date.fromisoformat(str(page[-1]["hearing_date"]))
        except (KeyError, ValueError) as e:
            ctx.errors.append({"ref": f"hearings/{biennium}/{offset}", "error": f"bad date: {e}"})
            complete = False
            break
        if nxt is None or oldest < floor:
            break
        if pages >= LIVE_PAGES:
            complete = False
            ctx.errors.append(
                {"ref": "hearings", "error": f"more than {LIVE_PAGES} pages; not cancelling"}
            )
            break
        offset = nxt
    try:
        meetings = parse(json.dumps({"results": rows}).encode(), biennium)
    except ShapeChanged as e:
        ctx.errors.append({"ref": "hearings/live", "error": str(e)})
        return
    from kestrel_ingest.adapters.ks_kslegislature.live import ensure_ks

    memo = _Memo(ctx.conn, ctx.today)
    for b in sorted({m.biennium for m in meetings}):
        ensure_ks(ctx.conn, b)  # once a run, not once a meeting
    for meeting in meetings:
        _commit_step(ctx, meeting, raw_id, live=live, memo=memo)
    ctx.counts["hearings_seen"] += len(meetings)
    if live and complete and meetings:
        counts = cancel_missing_meetings(
            ctx.conn.cursor(),
            prefix=PREFIX,
            present={m.source_key for m in meetings},
            now=ctx.now,
            timezone=TZ,
            source=SOURCE,
            raw_object_id=raw_id,
            run_id=ctx.run_id,
            live=True,
        )
        for name, n in counts.items():
            ctx.counts[name] += n
        if any(counts.values()) and not memo.emptied:
            # A cancelled meeting changed too: were this run killed before the save below, the old
            # memo would skip the meeting when it returns.
            _write_memo(ctx.conn.cursor(), {})
            memo.emptied = True
        ctx.conn.commit()
    if complete and len(ctx.errors) == errors:
        # A clean step: the meetings seen this run, committed whole or skipped.
        value = {"on": memo.day, "digests": dict(sorted(memo.kept.items()))}
        if memo.emptied or value["digests"] != memo.held:
            save_cursor(ctx.conn, MEMO, KS, Cursor(value))


def run_live(
    conn: Any,
    client: Any,
    store: Any,
    *,
    now: datetime | None = None,
    live: bool = True,
) -> RunResult:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    session = fast.in_session(conn, KS, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=f"{SOURCE}-hearings",
        jurisdiction_id=KS,
        kind="live" if live else "backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: step(ctx, live=live),
    )
