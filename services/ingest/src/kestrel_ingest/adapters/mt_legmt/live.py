"""The Montana live runner (K-141, decision 0241).

    python -m kestrel_ingest.adapters.mt_legmt.live

Cron starts it every 5 minutes under `flock -n`. `api.legmt.gov` asks for 10 seconds between
requests (`Crawl-delay: 10`), and `PoliteClient` keeps to it. Each start:

1. Reads the session list (1 request) and takes the active session. The session's
   `core.sessions` row is made from it when Open States has not made it yet, and its dates
   are filled in when they are empty, so "in session" follows the legislature's own calendar.
2. A live run reads the change list: the bill search for every bill with a status stamped since
   the last poll, less `LOOKBACK` (1 request per 100 changed bills). A quiet poll is 2 requests.
3. Once a day, and on the first run, it sweeps every bill of the session, `SWEEP_PAGES_PER_RUN`
   pages per start; the sweep's page number is kept in the cursor, so a stopped sweep resumes.
   The sweep catches a status the change list cannot see (decision 0241: a status with no
   progress category, such as "Transmitted to Senate", alone).
4. A bill whose bytes differ from the last ones seen is committed. Its floor roll calls,
   hearings and versions are fetched only when the statuses that bring them changed; otherwise
   the last stored payload of that URL is read back from the raw store. Every payload is stored
   raw before it is parsed (rule 3), each bill's cut byte for byte from its page.

The first run (no cursor) is a backfill: a full sweep that writes no events (rule 5). It lasts
until the sweep ends, and the first live poll then looks back to the sweep's start.
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.mt_legmt import parse as P
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

DAY = timedelta(days=1)
LOOKBACK = timedelta(hours=3)  # a status entered late, under its earlier floor time
SWEEP_EVERY = timedelta(hours=24) - fast.SLACK
CHANGE_PAGE = 100
SWEEP_PAGE = 100
SWEEP_PAGES_PER_RUN = 6
JSON = "application/json"


@dataclass
class Plan:
    """What one start does, settable by tests."""

    session_id: int | None = None  # None: the legislature's active session
    change_page: int = CHANGE_PAGE
    sweep_page: int = SWEEP_PAGE
    sweep_pages_per_run: int = SWEEP_PAGES_PER_RUN


@dataclass
class Work:
    """The bills one start commits, with what each needs fetched."""

    session: P.Session
    session_ended: bool
    bills: dict[int, tuple[RawPart, P.BillHead, list[Any]]] = field(default_factory=dict)


def ensure_session(conn: Any, session: P.Session) -> None:
    """The session's core.sessions row, as Open States names it ('2025'). Dates from the
    legislature fill only empty ones, so an Open States row keeps its own."""
    ensure_state(conn, "mt")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, %s, 'regular', true, %s, %s)"
        " on conflict (jurisdiction_id, identifier) do update"
        " set start_date = coalesce(sessions.start_date, excluded.start_date),"
        " end_date = coalesce(sessions.end_date, excluded.end_date)"
        " where sessions.start_date is null"
        " or (sessions.end_date is null and excluded.end_date is not null)",
        (P.MT, session.identifier, session.name, session.start, session.sine_die),
    )
    conn.commit()


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def _stored(conn: Any, store: RawStore, url: str) -> RawPart | None:
    """The last payload stored for `url`, read back from the raw store."""
    getter = getattr(store, "get", None)
    if getter is None:
        return None
    cur = conn.cursor()
    cur.execute(
        "select object_key, fetched_at, media_type from ingest.raw_objects"
        " where url = %s and source = %s and http_status = 200"
        " order by fetched_at desc, id desc limit 1",
        (url, P.SOURCE),
    )
    row = cur.fetchone()
    conn.commit()
    if row is None:
        return None
    try:
        body = getter(row[0])
    except (OSError, RuntimeError):
        return None
    return RawPart("", url, row[1], 200, row[2], body)


class MontanaBills:
    """The `run_refs` adapter for one start: `fetch` builds each changed bill's raw object
    from its cut payload and its detail parts, fetching only what changed."""

    name = P.SOURCE
    jurisdictions = [P.MT]

    def __init__(self, ctx: RunContext, work: Work, held: dict[str, list[Any]]) -> None:
        self.ctx = ctx
        self.work = work
        self.held = held
        self.raw_sink: Any = None
        self.skipped: list[str] = []
        self._ref: P.Reference | None = None

    def changed_since(self, cursor: Cursor) -> list[RawRef]:
        return []

    def next_cursor(self) -> Cursor:
        return Cursor()

    def refs(self) -> list[RawRef]:
        ident = self.work.session.identifier
        return [
            RawRef(P.SOURCE, f"{ident}/{head.identifier}", {"bill_id": bill_id})
            for bill_id, (_, head, _) in sorted(self.work.bills.items())
        ]

    def reference(self) -> P.Reference:
        if self._ref is None:
            bodies = {}
            for name, url in (("legislators", P.LEGISLATORS_URL), ("committees", P.COMMITTEES_URL)):
                part = fast.get_part(self.ctx.client, name, url)
                self.ctx.sink(RawObject(RawRef(P.SOURCE, name), (part,)))  # raw first
                bodies[name] = part.body
            self._ref = P.Reference(
                P.parse_legislators(bodies["legislators"]), P.parse_committees(bodies["committees"])
            )
        return self._ref

    def _detail(self, name: str, url: str, changed: bool) -> RawPart:
        if not changed:
            kept = _stored(self.ctx.conn, self.ctx.store, url)
            if kept is not None:
                self.ctx.counts["details_reused"] += 1
                return RawPart(name, kept.url, kept.fetched_at, 200, kept.media_type, kept.body)
        self.ctx.counts["details_fetched"] += 1
        return fast.get_part(self.ctx.client, name, url)

    def fetch(self, ref: RawRef) -> RawObject:
        bill_id = int(ref.params["bill_id"])
        legislation, head, marks = self.work.bills[bill_id]
        before = self.held.get(str(bill_id)) or [None, None, None, None]
        s = self.work.session
        parts = [legislation]
        if head.vote_ids:
            parts.append(self._detail("votes", P.votes_url(bill_id), before[1] != marks[1]))
        if head.hearing_marks:
            parts.append(self._detail("hearings", P.hearings_url(bill_id), before[2] != marks[2]))
        url = P.versions_url(s.legislature, s.ordinals, head.bill_type, head.number)
        parts.append(self._detail("versions", url, before[3] != marks[3]))
        return RawObject(ref, tuple(parts))

    def parse(self, raw: RawObject) -> list[Any]:
        snap = P.snapshot(
            raw, self.work.session, self.reference(), session_ended=self.work.session_ended
        )
        return [] if snap is None else [snap]


def _marks(body: bytes, head: P.BillHead) -> list[Any]:
    """The cursor's record of one bill: its bytes, and the statuses that bring its votes,
    hearings and versions."""
    return [
        _sha(body)[:16],
        P.sig(head.vote_ids),
        P.sig(head.hearing_marks),
        P.sig(head.version_marks),
    ]


@dataclass(frozen=True)
class Fetched(P.Page):
    url: str
    fetched_at: datetime


def _search(ctx: RunContext, name: str, url: str, body: bytes, key: str) -> Fetched:
    resp = ctx.client.post(url, body, JSON)
    if resp.status != 200:
        raise fast.FetchFailed(f"{url}: HTTP {resp.status}")
    part = fast.part_of(name, resp)
    ctx.sink(RawObject(RawRef(P.SOURCE, key), (part,)))  # the page, raw, before it is cut
    page = P.parse_page(resp.body)
    return Fetched(page.items, page.last, page.total, part.url, part.fetched_at)


def _take(page: Fetched, work: Work, held: dict[str, list[Any]], ctx: RunContext) -> None:
    for bill_id, body in page.items:
        head = P.bill_head(P.bill_doc(body))
        if head is None:
            ctx.counts["drafts"] += 1
            continue
        marks = _marks(body, head)
        if (held.get(str(bill_id)) or [None])[0] == marks[0]:
            ctx.counts["seen"] += 1
            continue
        part = RawPart(
            "legislation", f"{page.url}#billId={bill_id}", page.fetched_at, 200, JSON, body
        )
        work.bills[bill_id] = (part, head, marks)


def _reference_lists(ctx: RunContext, held: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Bill type ids and progress category ids, re-read once a day. Each is stored raw when it
    differs from the last one read."""
    stamp = held.get("at")
    if held.get("types") and stamp and now - datetime.fromisoformat(stamp) < SWEEP_EVERY:
        return held
    out: dict[str, Any] = {"at": now.isoformat()}
    for name, url in (("types", P.BILL_TYPES_URL), ("categories", P.CATEGORIES_URL)):
        part = fast.get_part(ctx.client, name, url)
        sha = _sha(part.body)[:16]
        if sha != held.get(f"{name}_sha"):
            ctx.sink(RawObject(RawRef(P.SOURCE, name), (part,)))
        out[f"{name}_sha"] = sha
        if name == "types":
            out["types"] = sorted(P.parse_bill_types(part.body))
        else:
            out["categories"] = P.parse_categories(part.body)
    return out


class ChangesProbe:
    """The cheap check of poll mode (decision 0772): page 0 of the change-list POST search,
    through the shared PoliteClient (respecting api.legmt.gov's 10-second Crawl-delay).
    Fingerprinted by each returned bill's id and body hash plus the total count; the first
    sight of a window is its baseline."""

    def __init__(self) -> None:
        self.params: tuple[int, tuple[int, ...], tuple[int, ...], datetime] | None = None
        self.seen: tuple[int, tuple[tuple[int, str], ...]] | None = None

    def note(
        self,
        session_id: int,
        types: list[int],
        categories: list[int],
        since: datetime,
    ) -> None:
        fresh = (session_id, tuple(types), tuple(categories), since)
        if fresh != self.params:
            self.params = fresh
            self.seen = None

    def __call__(self, client: Any) -> bool:
        if self.params is None:
            return False
        session_id, types, categories, since = self.params
        url = P.search_url(CHANGE_PAGE, 0)
        body = P.change_body(session_id, list(types), list(categories), since)
        resp = client.post(url, body, JSON)
        if resp.status != 200:
            raise fast.FetchFailed(f"{url}: HTTP {resp.status}")
        page = P.parse_page(resp.body)
        digest = (page.total, tuple((bid, _sha(raw)[:16]) for bid, raw in page.items))
        before = self.seen
        self.seen = digest
        if before is None:
            return False
        return before != digest


def run_live(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    now: datetime | None = None,
    plan: Plan | None = None,
    note: Callable[[int, list[int], list[int], datetime], None] | None = None,
) -> RunResult | None:
    now = now or datetime.now(UTC)
    plan = plan or Plan()
    today = fast.local_today(now, P.TZ)
    value = dict(load_cursor(conn, P.SOURCE, P.MT).value)
    session_open = fast.in_session(conn, P.MT, today)
    backfill = not value or bool(value.get("backfill"))
    due = fast.is_due(
        has_cursor=bool(value),
        backfill_open=backfill,
        checked_at=value.get("checked_at"),
        session=session_open,
        now=now,
        idle_every=idle_every("mt-legmt"),
    )
    if not due:
        return None
    kind: RunKind = "backfill" if backfill else "live"

    def work(ctx: RunContext) -> None:
        sessions_part = fast.get_part(ctx.client, "sessions", P.SESSIONS_URL)
        if _sha(sessions_part.body)[:16] != value.get("sessions_sha"):
            ctx.sink(RawObject(RawRef(P.SOURCE, "sessions"), (sessions_part,)))
        sessions = P.parse_sessions(sessions_part.body)
        if plan.session_id is not None:
            session = next(s for s in sessions if s.id == plan.session_id)
        else:
            active = [s for s in sessions if s.active]
            if len(active) != 1:
                raise P.ShapeError(f"{len(active)} active sessions, not one")
            session = active[0]
        ensure_session(conn, session)
        held: dict[str, list[Any]] = dict(value.get("bills") or {})
        sweep: dict[str, Any] = dict(value.get("sweep") or {})
        started = value.get("backfill_started_at") or now.isoformat()
        if value.get("session_id") not in (None, session.id):
            # A new session: its bills are new, and the old session's marks mean nothing.
            held, sweep = {}, {}
        lists = _reference_lists(ctx, dict(value.get("lists") or {}), now)
        ended = session.sine_die is not None and session.sine_die < today
        job = Work(session, ended)

        # The change list, on a live run.
        if kind == "live":
            since_raw = value.get("polled_at") or value.get("backfill_started_at")
            since = (datetime.fromisoformat(since_raw) if since_raw else now - DAY) - LOOKBACK
            body = P.change_body(session.id, lists["types"], lists["categories"], since)
            page_no = 0
            while True:
                url = P.search_url(plan.change_page, page_no)
                page = _search(ctx, "changes", url, body, f"changes/{since:%Y%m%dT%H%M}/{page_no}")
                ctx.counts["change_pages"] += 1
                _take(page, job, held, ctx)
                if page.last:
                    break
                page_no += 1

        # The sweep: on the first run, then once a day, a few pages per start.
        last_sweep = sweep.get("done_at")
        sweeping = (
            "page" in sweep
            or not last_sweep
            or (now - datetime.fromisoformat(last_sweep) >= SWEEP_EVERY)
        )
        if sweeping:
            body = P.sweep_body(session.id, lists["types"])
            page_no = int(sweep.get("page", 0))
            for _ in range(plan.sweep_pages_per_run):
                url = P.search_url(plan.sweep_page, page_no)
                page = _search(ctx, "sweep", url, body, f"sweep/{session.identifier}/{page_no}")
                ctx.counts["sweep_pages"] += 1
                _take(page, job, held, ctx)
                if page.last:
                    sweep = {"done_at": now.isoformat()}
                    break
                page_no += 1
                sweep["page"] = page_no

        adapter = MontanaBills(ctx, job, held)
        result = run_refs(
            conn, adapter, ctx.store, ctx.run_id, ctx.kind, adapter.refs(), timezone=P.TZ
        )
        ctx.counts.update(result.counts)
        ctx.errors.extend(result.errors)
        failed = {e["ref"] for e in result.errors}
        for ref in adapter.refs():
            if ref.key not in failed:
                held[str(ref.params["bill_id"])] = job.bills[int(ref.params["bill_id"])][2]

        still_backfill = kind == "backfill" and "done_at" not in sweep
        cursor: dict[str, Any] = {
            "session_id": session.id,
            "sessions_sha": _sha(sessions_part.body)[:16],
            "lists": lists,
            "bills": held,
            "sweep": sweep,
            "checked_at": now.isoformat(),
        }
        if still_backfill:
            cursor["backfill"] = True
            cursor["backfill_started_at"] = started
        elif kind == "backfill":
            # The first live poll looks back to the start of the sweep.
            cursor["polled_at"] = started
        else:
            cursor["polled_at"] = now.isoformat()
        save_cursor(conn, P.SOURCE, P.MT, Cursor(cursor))
        if note is not None and not still_backfill:
            polled = datetime.fromisoformat(cursor["polled_at"]) - LOOKBACK
            note(session.id, list(lists["types"]), list(lists["categories"]), polled)

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=P.SOURCE,
        jurisdiction_id=P.MT,
        kind=kind,
        now=now,
        today=today,
        session=session_open,
        work=work,
    )


def main(argv: list[str]) -> int:
    probe = ChangesProbe()
    return fast.main(
        argv,
        source=P.SOURCE,
        module="kestrel_ingest.adapters.mt_legmt.live",
        run=lambda conn, client, store: run_live(conn, client, store, note=probe.note),
        probe=probe,
        jurisdiction_id=P.MT,
        timezone=P.TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
