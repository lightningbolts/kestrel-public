"""The Virginia LIS live runner (K-116, decision 0233).

    python -m kestrel_ingest.adapters.va_lis.live

Virginia is Kestrel's first push source. The LIS hub (`hub.py`) tells the runner within
seconds that a bill has a new history event; the runner then reads that bill's whole history
from the keyless public API (`parse.py`) and commits it through the shared committer, so the
event reaches `core.bill_events` in under a minute.

**One process, one connection, under cron and flock.** Cron starts the runner every 5 minutes
under `flock -n` (infra/cron/crontab), as every other runner. A start that finds the lock held
exits at once, so at most one runner, and one hub connection, exists. In session a started
runner stays up for `LIFETIME` (55 minutes): a listener thread holds the hub connection and
reconnects with backoff (1 s doubling to 60 s), and the main thread commits what it hears. It
then exits, and the next cron start opens a fresh connection on the code then deployed. A crash
costs at most 5 minutes of push, and the gap fill below repairs it.

**Each cycle is one `ingest.runs` row** (`fast.run_cycle`). A cycle runs when the hub delivers
a message, after each (re)connect, and every `CSV_EVERY` (5 minutes):

1. Each hub message body is stored raw (rule 3), then read. Each bill it names joins `pending`,
   and its LegislationID is kept in the cursor (`ids`).
2. **Gap fill.** A conditional GET of the session's BILLS.CSV and HISTORY.CSV (an unchanged file
   answers 304 and costs no body). A changed file is stored raw, and every bill whose row or
   history lines changed joins `pending`. LIS rewrites the CSVs hourly in session, so an event
   the hub missed during a disconnect is filled within about an hour of LIS posting it.
3. A pending bill with no known LegislationID is looked for by reading the ids just past the
   highest one known (`probe_new`, up to `PROBE_MISSES` misses in a row), on gap fill cycles
   only.
4. Each pending bill with an id is read from the history API (one request) and committed. A bill
   not yet in BILLS.CSV waits there for its title. Work stops at `BUDGET` seconds; the rest stay
   pending for the next cycle.

**First run.** With no cursor (or a new session code each July, `current_session`) the run is a
backfill (rule 5): no events, no deliveries. LIS has no keyless list of LegislationIDs, so the
backfill walks the ids from `SCAN_FROM` upward, one history request each, and commits every bill
of the session it finds. Progress is saved every chunk; a stopped backfill resumes, and later
cron starts continue it until `SCAN_MISSES` ids in a row past the highest are missing. That is
about 4,100 requests (70 minutes at 1 a second) once per session.

Out of session the runner runs once a day (`fast.is_due`), as a gap fill cycle with no hub.

The partner API and its `VIRGINIA_API_KEY` are not used: the hub, the public API and the CSVs
carry every bill field this adapter writes. Roll calls stay with Open States, which reads the
partner API with that key (decision 0045). Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_*
(else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL (rule 13).
"""

from __future__ import annotations

import queue
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.va_lis import hearings
from kestrel_ingest.adapters.va_lis.hub import HUB, POLL_TIMEOUT, HubConnection, read_frames
from kestrel_ingest.adapters.va_lis.parse import (
    SOURCE,
    TZ,
    VA,
    BillRow,
    Event,
    csv_url,
    events_url,
    history_fingerprints,
    parse_bills_csv,
    parse_events,
    parse_history,
    session_identifier,
    snapshot,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.http import PoliteClient
from kestrel_ingest.openstates.numbering import ensure_term
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore, object_key
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

LIFETIME = timedelta(minutes=55)
CSV_EVERY = timedelta(minutes=5)
BUDGET = 240.0  # seconds of bill reads per cycle
SCAN_FROM = {"20271": 98400}  # the first LegislationID the 2027 backfill reads (decision 0233)
SCAN_CHUNK = 50  # ids between saved backfill progress
SCAN_MISSES = 25  # missing ids in a row past the highest found that end the backfill walk
PROBE_MISSES = 5  # the same, for new bills in a live cycle
BACKOFF = (1, 2, 4, 8, 15, 30, 60)

# The 2027 regular session, for `in_session` when Open States has not dated it yet: it convenes
# on the second Wednesday in January (Constitution of Virginia, Article IV, section 6); the end
# covers the reconvened session in April. Open States' own dates win (insert, do nothing).
SESSIONS: dict[str, tuple[date, date]] = {"20271": (date(2027, 1, 13), date(2027, 4, 30))}


def current_session(today: date) -> str:
    """The regular session whose bills are moving: from July on, next year's. LIS carries the
    year's continued bills into it in July (HB 68: "Continued from last session", 2026-07-21)
    and prefiling follows."""
    year = today.year + 1 if today.month >= 7 else today.year
    return f"{year}1"


def ensure_session(conn: Any, session: str) -> None:
    ensure_state(conn, "va")
    identifier = session_identifier(session)
    start, end = SESSIONS.get(session, (None, None))
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, %s, 'regular', true, %s, %s)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (VA, identifier, f"{identifier} Regular Session", start, end),
    )
    # The two-year term that numbers the year's bills, with the year as its child (decision
    # 0389).
    ensure_term(conn.cursor(), VA, "va", int(identifier))
    conn.commit()


# --- the cursor ---------------------------------------------------------------------------------


@dataclass
class State:
    session: str
    ids: dict[str, int] = field(default_factory=dict)  # bill number -> LegislationID
    top: int = 0  # the highest LegislationID found
    scan_next: int = 0  # the backfill walk's next id
    scan_misses: int = 0
    scan_done: bool = False
    rows: dict[str, str] = field(default_factory=dict)  # bill number -> BILLS.CSV fingerprint
    hist: dict[str, str] = field(default_factory=dict)  # bill number -> HISTORY.CSV fingerprint
    pending: set[str] = field(default_factory=set)
    validators: dict[str, dict[str, str]] = field(default_factory=dict)
    shas: dict[str, str] = field(default_factory=dict)  # url -> sha256 of its last body
    checked_at: str | None = None
    csv_at: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any], session: str) -> State:
        if value.get("session") != session:
            return cls(session, scan_next=SCAN_FROM.get(session, 0))
        return cls(
            session=session,
            ids={k: int(v) for k, v in (value.get("ids") or {}).items()},
            top=int(value.get("top") or 0),
            scan_next=int(value.get("scan_next") or 0),
            scan_misses=int(value.get("scan_misses") or 0),
            scan_done=bool(value.get("scan_done")),
            rows=dict(value.get("rows") or {}),
            hist=dict(value.get("hist") or {}),
            pending=set(value.get("pending") or ()),
            validators=dict(value.get("validators") or {}),
            shas=dict(value.get("shas") or {}),
            checked_at=value.get("checked_at"),
            csv_at=value.get("csv_at"),
        )

    def dump(self) -> dict[str, Any]:
        return {
            "session": self.session,
            "ids": self.ids,
            "top": self.top,
            "scan_next": self.scan_next,
            "scan_misses": self.scan_misses,
            "scan_done": self.scan_done,
            "rows": self.rows,
            "hist": self.hist,
            "pending": sorted(self.pending),
            "validators": self.validators,
            "shas": self.shas,
            "checked_at": self.checked_at,
            "csv_at": self.csv_at,
        }


# --- the adapter that run_refs drives ------------------------------------------------------------


class VirginiaAdapter:
    """A ref is one LegislationID: fetch reads its history, parse builds the snapshot when the
    id is a bill of this session that BILLS.CSV lists."""

    name = SOURCE
    jurisdictions = [VA]

    def __init__(self, client: Any, session: str, bills: dict[str, BillRow]) -> None:
        self.client = client
        self.session = session
        self.bills = bills
        self.raw_sink: Callable[[RawObject], None] | None = None
        self.skipped: list[str] = []
        self.found: dict[str, int] = {}  # bill number -> id, for every bill of the session seen
        self.missing: set[int] = set()  # ids with no bill
        self.waiting: set[str] = set()  # bills of the session not yet in BILLS.CSV
        self.done: set[int] = set()  # ids read

    def changed_since(self, cursor: Cursor) -> list[RawRef]:
        return []

    def next_cursor(self) -> Cursor:
        return Cursor()

    def ref(self, legislation_id: int, number: str = "") -> RawRef:
        return RawRef(SOURCE, f"{self.session}/{number or legislation_id}", {"id": legislation_id})

    def fetch(self, ref: RawRef) -> RawObject:
        url = events_url(int(ref.params["id"]), self.session)
        resp = self.client.get(url)
        if resp.status not in (200, 204, 400):
            raise fast.FetchFailed(f"{url}: HTTP {resp.status}")
        return RawObject(ref, (fast.part_of("legislation", resp),))

    def ours(self, events: list[Event]) -> str | None:
        """The bill number when the events are a bill of this session: it has an event of the
        session (a carried-over bill keeps its id), or its first event is."""
        for e in events:
            if e.session == self.session:
                return e.number
        return None

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        legislation_id = int(raw.ref.params["id"])
        part = raw.part("legislation")
        self.done.add(legislation_id)
        events = parse_history(part.http_status, part.body)
        if events is None:
            self.missing.add(legislation_id)
            return []
        number = self.ours(events)
        if number is None:
            self.skipped.append(f"{legislation_id}: another session")
            return []
        self.found[number] = legislation_id
        row = self.bills.get(number)
        if row is None:
            self.waiting.add(number)
            return []
        return [snapshot(self.session, row, events)]


# --- one cycle ------------------------------------------------------------------------------------


class Runner:
    def __init__(
        self,
        conn: Any,
        client: Any,
        store: RawStore,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        clock: Callable[[], float] = time.monotonic,
        with_hearings: bool = False,
    ) -> None:
        self.conn = conn
        self.client = client
        self.store = store
        self.with_hearings = with_hearings
        self.now = now
        self.clock = clock
        self.bills: dict[str, BillRow] = {}  # BILLS.CSV, kept for the life of the process

    def state(self, today: date) -> State:
        return State.load(load_cursor(self.conn, SOURCE, VA).value, current_session(today))

    def _reload(self, state: State, url: str) -> bytes | None:
        """The last body of `url`, read back from the raw store by its hash."""
        getter = getattr(self.store, "get", None)
        sha = state.shas.get(url)
        if getter is None or sha is None:
            return None
        return bytes(getter(object_key(SOURCE, bytes.fromhex(sha))))

    def _csv(self, ctx: RunContext, state: State, file: str) -> bytes | None:
        """The session's CSV when it changed. BILLS.CSV is also returned unchanged when this
        process has not read it yet, from the raw store, or whole when the store lacks it."""
        url = csv_url(state.session, file)
        need = file == "BILLS.CSV" and not self.bills
        if need and (state.shas.get(url) is None or getattr(self.store, "get", None) is None):
            state.validators.pop(url, None)
        part = fast.fetch_if_changed(ctx.client, file.lower(), url, state.validators)
        if part is None:
            return self._reload(state, url) if need else None
        ctx.sink(RawObject(RawRef(SOURCE, f"{state.session}/{file}"), (part,)))  # raw first
        state.shas[url] = part.sha256.hex()
        ctx.counts["csv_changed"] += 1
        return part.body

    def gap_fill(self, ctx: RunContext, state: State) -> None:
        bills = self._csv(ctx, state, "BILLS.CSV")
        if bills is not None:
            self.bills = parse_bills_csv(bills)
            for number, row in self.bills.items():
                if state.rows.get(number) != row.fingerprint:
                    state.pending.add(number)
                    state.rows[number] = row.fingerprint
        history = self._csv(ctx, state, "HISTORY.CSV")
        if history is not None:
            for number, fp in history_fingerprints(history).items():
                if state.hist.get(number) != fp:
                    state.pending.add(number)
                    state.hist[number] = fp
        state.csv_at = ctx.now.isoformat()

    def hear(self, ctx: RunContext, state: State, bodies: list[bytes]) -> None:
        for n, body in enumerate(bodies):
            part = RawPart("hub", HUB, datetime.now(UTC), 200, "text/plain", body)
            key = f"{state.session}/hub/{ctx.now:%Y%m%dT%H%M%S}/{n}"
            ctx.sink(RawObject(RawRef(SOURCE, key), (part,)))  # raw first
            frames = read_frames(body)
            for event in parse_events(frames.rows):
                ctx.counts["hub_events"] += 1
                if event.session != state.session and event.number not in state.ids:
                    continue  # another session's bill
                state.ids.setdefault(event.number, event.legislation_id)
                state.pending.add(event.number)

    def _refs(self, adapter: VirginiaAdapter, state: State, deadline: float) -> Iterator[RawRef]:
        for number in sorted(state.pending):
            if self.clock() >= deadline:
                return
            if number in state.ids and number in self.bills:
                yield adapter.ref(state.ids[number], number)

    def _walk(
        self, adapter: VirginiaAdapter, start: int, misses: int, budget: int, deadline: float
    ) -> Iterator[RawRef]:
        """Ids from `start` upward until `misses` missing ids in a row, `budget` ids, or the
        deadline. run_refs reads each ref before it asks for the next, so the adapter already
        knows whether the last id was missing."""
        run = 0
        for legislation_id in range(start, start + budget):
            if self.clock() >= deadline:
                return
            yield adapter.ref(legislation_id)
            run = run + 1 if legislation_id in adapter.missing else 0
            if run >= misses:
                return

    def _commit(self, ctx: RunContext, adapter: VirginiaAdapter, refs: Iterator[RawRef]) -> None:
        result = run_refs(self.conn, adapter, ctx.store, ctx.run_id, ctx.kind, refs, timezone=TZ)
        ctx.counts.update(result.counts)
        ctx.errors.extend(result.errors)

    def _settle(self, state: State, adapter: VirginiaAdapter, failed: set[str]) -> None:
        for number, legislation_id in adapter.found.items():
            state.ids[number] = legislation_id
            state.top = max(state.top, legislation_id)
            if number not in adapter.waiting and f"{state.session}/{number}" not in failed:
                state.pending.discard(number)
            elif number in adapter.waiting:
                state.pending.add(number)

    def cycle(self, *, bodies: Sequence[bytes] = (), refresh: bool = True) -> RunResult:
        now = self.now()
        today = fast.local_today(now, TZ)
        state = self.state(today)
        ensure_session(self.conn, state.session)
        kind = "live" if state.scan_done else "backfill"
        session = fast.in_session(self.conn, VA, today)

        def work(ctx: RunContext) -> None:
            deadline = self.clock() + BUDGET
            if bodies:
                self.hear(ctx, state, list(bodies))
            if refresh or not self.bills:
                self.gap_fill(ctx, state)
            adapter = VirginiaAdapter(ctx.client, state.session, self.bills)
            if not state.scan_done:
                start = state.scan_next
                walk = self._walk(adapter, start, SCAN_MISSES, SCAN_CHUNK, deadline)
                self._commit(ctx, adapter, walk)
                read = sorted(adapter.done)
                state.scan_next = (read[-1] + 1) if read else start
                for legislation_id in read:
                    missed = legislation_id in adapter.missing
                    state.scan_misses = state.scan_misses + 1 if missed else 0
                state.scan_done = state.scan_misses >= SCAN_MISSES
            else:
                self._commit(ctx, adapter, self._refs(adapter, state, deadline))
                unknown = [n for n in state.pending if n not in state.ids and n in self.bills]
                if refresh and unknown and state.top:
                    probe = self._walk(adapter, state.top + 1, PROBE_MISSES, 200, deadline)
                    self._commit(ctx, adapter, probe)
            failed = {e["ref"] for e in ctx.errors}
            self._settle(state, adapter, failed)
            ctx.counts["pending"] = len(state.pending)
            state.checked_at = ctx.now.isoformat()
            save_cursor(self.conn, SOURCE, VA, Cursor(state.dump()))
            if self.with_hearings and kind == "live" and refresh:
                # Committee meetings follow the CSV refresh pace (K-511, decision 0561).
                hearings.step(ctx, live=True)

        return fast.run_cycle(
            self.conn,
            self.client,
            self.store,
            source=SOURCE,
            jurisdiction_id=VA,
            kind=kind,  # type: ignore[arg-type]
            now=now,
            today=today,
            session=session,
            work=work,
        )


# --- the long-lived process ---------------------------------------------------------------------


class Listener(threading.Thread):
    """Holds the hub connection and hands each body that carried data to the main thread.
    ('body', bytes) for a message, ('connected', None) after each (re)connect, ('lost', text)
    when the connection dropped."""

    def __init__(
        self,
        make: Callable[[], HubConnection],
        out: queue.Queue[tuple[str, Any]],
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        super().__init__(daemon=True, name="va-lis-hub")
        self.make = make
        self.out = out
        self.sleep = sleep
        self.stopping = threading.Event()
        self.requests = 0

    def run(self) -> None:
        failures = 0
        while not self.stopping.is_set():
            hub = self.make()
            try:
                hub.connect()
                self.out.put(("connected", None))
                while not self.stopping.is_set():
                    body = hub.poll()
                    failures = 0  # a poll came back: a hub that drops at once still backs off
                    if body is not None:
                        self.out.put(("body", body))
            except Exception as e:  # HubLost, a network error, a changed shape: reconnect
                self.out.put(("lost", f"{type(e).__name__}: {e}"))
                self.sleep(BACKOFF[min(failures, len(BACKOFF) - 1)])
                failures += 1
            finally:
                self.requests += hub.requests


def serve(
    runner: Runner,
    make_hub: Callable[[], HubConnection],
    *,
    lifetime: timedelta = LIFETIME,
    report: Callable[[RunResult], None] = lambda r: None,
) -> int:
    """Listen for `lifetime`, committing as messages arrive. Returns the number of cycles."""
    inbox: queue.Queue[tuple[str, Any]] = queue.Queue()
    listener = Listener(make_hub, inbox)
    listener.start()
    stop_at = runner.clock() + lifetime.total_seconds()
    last_csv = runner.clock()
    cycles = 0
    connects = 0
    try:
        while runner.clock() < stop_at:
            wait = max(0.0, min(stop_at, last_csv + CSV_EVERY.total_seconds()) - runner.clock())
            try:
                items = [inbox.get(timeout=wait)]
            except queue.Empty:
                items = []
            while True:
                try:
                    items.append(inbox.get_nowait())
                except queue.Empty:
                    break
            bodies = [b for k, b in items if k == "body"]
            connected = sum(1 for k, _ in items if k == "connected")
            reconnected = connected > 0 and connects > 0  # the first connect follows a gap fill
            connects += connected
            for k, text in items:
                if k == "lost":
                    print(f"{SOURCE}: hub lost ({text}); reconnecting", file=sys.stderr)
            due = runner.clock() >= last_csv + CSV_EVERY.total_seconds()
            if not bodies and not reconnected and not due:
                continue
            refresh = reconnected or due
            report(runner.cycle(bodies=bodies, refresh=refresh))
            cycles += 1
            if refresh:
                last_csv = runner.clock()
    finally:
        listener.stopping.set()
    return cycles


def run(conn: Any, client: PoliteClient, store: RawStore) -> RunResult | None:
    runner = Runner(conn, client, store, with_hearings=True)
    now = runner.now()
    today = fast.local_today(now, TZ)
    state = runner.state(today)
    ensure_session(conn, state.session)
    session = fast.in_session(conn, VA, today)
    if not fast.is_due(
        has_cursor=load_cursor(conn, SOURCE, VA).value.get("session") == state.session,
        backfill_open=not state.scan_done,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("va-lis"),
    ):
        return None
    result = runner.cycle(refresh=True)
    if not session:
        return result
    stop_at = runner.clock() + LIFETIME.total_seconds()
    while not runner.state(today).scan_done:  # the backfill walk goes on until done or time
        if runner.clock() >= stop_at:
            return result
        result = runner.cycle(refresh=False)
    poller = PoliteClient(client.user_agent, timeout=POLL_TIMEOUT)

    def show(r: RunResult) -> None:
        print(f"run {r.run_id} {SOURCE}: {r.status} {dict(r.counts)}", flush=True)

    serve(
        runner,
        lambda: HubConnection(poller),
        lifetime=timedelta(seconds=max(0.0, stop_at - runner.clock())),
        report=show,
    )
    return result


# K-762 (decision 0726): no poll probe. In session a run serves the hub for LIFETIME (55
# minutes), so under fast.serve every run a start or probe opens blocks for 55 minutes and the
# probe never runs in the window that matters. The runner is already push-based and does its own
# 5-minute CSV gap fill (CSV_EVERY).


def main(argv: list[str]) -> int:
    return fast.main(argv, source=SOURCE, module="kestrel_ingest.adapters.va_lis.live", run=run)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
