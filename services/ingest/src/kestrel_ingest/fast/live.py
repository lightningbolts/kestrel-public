"""The live runner skeleton every fast adapter shares (decision 0149, section 1).

A fast adapter's `live.py` keeps what is its own (the change list, the cursor's shape, what to
fetch) and takes the rest from here:

* `local_today`: the legislative day in the jurisdiction's time zone (rule 7).
* `in_session` and `is_due`: run on every cron start while a dated session covers today, else
  at the adapter's idle pace, `idle_every` in its registry entry (decision 0461: 5 minutes, or
  once a day for an adapter whose idle start is a full sweep; decision 0107 for a biennium with
  dated children).
* `CountingClient` and `get_part`: count requests for the run's counts and turn a 200 into a
  `RawPart`; anything else raises `FetchFailed`.
* `fetch_if_changed`: a conditional GET that keeps each URL's ETag and Last-Modified in the
  cursor, so a poll of an unchanged file costs a 304 and stores nothing.
* `run_cycle`: start the run, call the adapter's work, and close the run as failed (re-raising),
  partial, or succeeded. The first run with no cursor is a backfill: no events, no deliveries
  (rule 5), which the adapter's work passes to `run_refs` as the run kind.
* `main`: the command line every runner shares: the rule 13 User-Agent or no start, the
  normalizer's connection, and one printed line per run.
* `serve` (K-762, decision 0726): poll mode. With `--hours`, a runner stays up and every
  `--every` seconds asks its `probe` whether the source may have changed. A probe that says no
  opens no run and writes no row of its own; a probe that says yes runs one cycle exactly as
  a cron start would. A safety sweep runs a full cycle every `SWEEP` seconds, so the parts the
  probe does not watch stay as fresh as they are today.

The connection `main` opens is a `lease.LeasedConnection` (K-232, decision 0310): it is closed
while a request outlasts its grace and opened again for the next statement, so a run holds a
pooler connection only while it writes. A backfill run also stops at its first saved cursor
after `backfill_seconds()` (`KESTREL_BACKFILL_SECONDS`, default 900), and the next start resumes
it, so a first load gives its `kc-slot` slot back every quarter hour instead of keeping it for
hours. Between poll cycles `serve` releases the lease, so an idle poller holds no connection.
"""

from __future__ import annotations

import hashlib
import os
import signal
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from kestrel_ingest.db import connect
from kestrel_ingest.http import PoliteClient, Response, live_user_agent
from kestrel_ingest.lease import LeasedConnection, OutOfTime
from kestrel_ingest.pipeline.adapter import RawObject, RawPart
from kestrel_ingest.pipeline.raw_store import LocalRawStore, R2RawStore, RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, finish_run, start_run, store_raw

DAILY = timedelta(hours=24)
SLACK = timedelta(minutes=30)  # cron jitter, as in K-06
IDLE = timedelta(minutes=5)  # the default idle pace between sessions (decision 0461)
BACKFILL_SECONDS = 900.0  # a backfill run stops at its first saved cursor after this

# Poll mode (K-762, decision 0726; tightened in K-878, decision 0783).
DEFAULT_EVERY = 10.0  # seconds between probes, the default of `--every`
MIN_EVERY = 10.0  # the fastest a probe may run, whatever `--every` says
SWEEP = 120.0  # seconds between safety sweeps in session: a full cycle at least this often
SESSION_CHECK = 600.0  # seconds between `in_session` reads: a session starting is seen this soon
BACKOFF = (30.0, 60.0, 120.0, 300.0)  # a failing probe's waits; the last is the cap
_UNSEEN = object()


class Fetcher(Protocol):
    def get(self, url: str) -> Response: ...


class FetchFailed(Exception):
    pass


def local_today(now: datetime, timezone: str) -> date:
    return now.astimezone(ZoneInfo(timezone)).date()


def in_session(conn: Any, jurisdiction_id: str, today: date) -> bool:
    """A dated core.sessions row of the jurisdiction covers today (K-06 and K-13). A session
    with a dated regular child session counts only through its children, so the interim
    between two sessions is out of session (decision 0107)."""
    cur = conn.cursor()
    cur.execute(
        "select exists (select 1 from core.sessions s where s.jurisdiction_id = %s"
        " and s.start_date <= %s and (s.end_date is null or s.end_date >= %s)"
        " and not exists (select 1 from core.sessions c where c.parent_id = s.id"
        " and c.kind = 'regular' and c.start_date is not null))",
        (jurisdiction_id, today, today),
    )
    found = bool(cur.fetchone()[0])
    conn.commit()
    return found


def prefiling(conn: Any, jurisdiction_id: str, today: date) -> bool:
    """A numbering session of the jurisdiction has not convened yet but already holds bills:
    it is taking prefiled bills (K-250, decision 0325). An adapter that discovers its next
    session polls it at the in-session pace from its first bill, not once a day."""
    cur = conn.cursor()
    cur.execute(
        "select exists (select 1 from core.sessions s where s.jurisdiction_id = %s"
        " and s.bill_numbering and s.start_date > %s"
        " and exists (select 1 from core.bills b where b.session_id = s.id))",
        (jurisdiction_id, today),
    )
    found = bool(cur.fetchone()[0])
    conn.commit()
    return found


def slack(every: timedelta) -> timedelta:
    """How early a start may come and still count: cron jitter. A tenth of the pace, at most
    `SLACK` (30 minutes on once a day, as before). A 5-minute cron never skips a start that came
    a few seconds early, and no cron runs a 5-minute pace more than 288 times a day (a 2-minute
    cron runs it every 6 minutes)."""
    return min(SLACK, every / 10)


def is_due(
    *,
    has_cursor: bool,
    backfill_open: bool,
    checked_at: str | None,
    session: bool,
    now: datetime,
    idle_every: timedelta = DAILY,
) -> bool:
    """Always with no cursor or an unfinished backfill, and always in session. Out of session,
    once `idle_every` has passed since the last check (decision 0461). A runner passes its
    registry entry's pace, `registry.idle_every(source)`; the default is the old once a day."""
    if not has_cursor or backfill_open or session or checked_at is None:
        return True
    return now - datetime.fromisoformat(checked_at) >= idle_every - slack(idle_every)


class CountingClient:
    """Counts requests, for the run's counts (the request budget). With `lease` set (run_cycle
    sets it), each request runs inside the lease's `waiting()`, so a long wait gives the
    database connection back."""

    def __init__(self, client: Any) -> None:
        self.client = client
        self.requests = 0
        self.lease: LeasedConnection | None = None

    def _waiting(self) -> AbstractContextManager[None]:
        return self.lease.waiting() if self.lease is not None else nullcontext()

    def get(self, url: str, **kw: Any) -> Response:
        self.requests += 1
        with self._waiting():
            result: Response = self.client.get(url, **kw)
        return result

    def __getattr__(self, name: str) -> Any:  # head, post, and the like pass through, counted
        attr = getattr(self.client, name)
        if not callable(attr):
            return attr

        def counted(*args: Any, **kw: Any) -> Any:
            self.requests += 1
            with self._waiting():
                return attr(*args, **kw)

        return counted


def part_of(name: str, resp: Response) -> RawPart:
    return RawPart(name, resp.url, datetime.now(UTC), resp.status, resp.media_type, resp.body)


def get_part(client: Fetcher, name: str, url: str) -> RawPart:
    resp = client.get(url)
    if resp.status != 200:
        raise FetchFailed(f"{url}: HTTP {resp.status}")
    return part_of(name, resp)


def fetch_if_changed(
    client: Any, name: str, url: str, validators: dict[str, dict[str, str]]
) -> RawPart | None:
    """A conditional GET. `validators` (kept in the adapter's cursor) maps a URL to the ETag and
    Last-Modified of its last 200. Returns None on 304; on 200, updates `validators` and
    returns the part. The caller stores the part raw before it parses it (rule 3)."""
    held = validators.get(url, {})
    resp = client.get(url, etag=held.get("etag"), last_modified=held.get("last_modified"))
    if resp.status == 304:
        return None
    if resp.status != 200:
        raise FetchFailed(f"{url}: HTTP {resp.status}")
    fresh = {k: v for k, v in (("etag", resp.etag), ("last_modified", resp.last_modified)) if v}
    if fresh:
        validators[url] = fresh
    else:
        validators.pop(url, None)
    return part_of(name, resp)


@dataclass
class RunContext:
    """One open run, handed to an adapter's work."""

    conn: Any
    client: CountingClient
    store: RawStore
    run_id: int
    kind: RunKind
    now: datetime
    today: date
    session: bool
    counts: Counter[str] = field(default_factory=Counter)
    errors: list[dict[str, str]] = field(default_factory=list)

    def sink(self, raw: RawObject) -> dict[str, int]:
        return store_raw(self.conn, self.store, self.run_id, raw)


def backfill_seconds() -> float:
    """How long a backfill run works before it stops at a saved cursor (0: no limit)."""
    raw = os.environ.get("KESTREL_BACKFILL_SECONDS")
    return float(raw) if raw else BACKFILL_SECONDS


ContextFactory = Callable[
    [Any, CountingClient, RawStore, int, RunKind, datetime, date, bool], RunContext
]


def run_cycle(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    source: str,
    jurisdiction_id: str,
    kind: RunKind,
    now: datetime,
    today: date,
    session: bool,
    work: Callable[[RunContext], None],
    make_context: ContextFactory = RunContext,
) -> RunResult:
    """Start a run, call `work`, and close the run. A failure in `work` rolls back, closes the
    run as failed with the error, and re-raises. Otherwise the run is partial when `work`
    logged errors, else succeeded. `work` saves its own cursor before it returns.

    On a `LeasedConnection`, a request that waits long gives the idle connection back, and a
    backfill run stops at its first commit after `backfill_seconds()` that saved a cursor. The
    run closes as usual, with `stopped_for_time` 1, and `OutOfTime` (carrying the RunResult)
    is raised to the caller, so the process ends as if it had exited right after that commit,
    and the next start goes on from that cursor as a backfill again."""
    counting = client if isinstance(client, CountingClient) else CountingClient(client)
    run_id = start_run(conn, source, jurisdiction_id, kind)
    ctx = make_context(conn, counting, store, run_id, kind, now, today, session)
    lease = conn if isinstance(conn, LeasedConnection) else None
    if lease is not None:
        counting.lease = lease
        budget = backfill_seconds()
        if kind == "backfill" and budget > 0:
            lease.deadline = lease.clock() + budget
    stopped = False
    try:
        work(ctx)
    except OutOfTime:
        ctx.counts["stopped_for_time"] = 1
        stopped = True
    except Exception as e:
        conn.rollback()
        _end_lease(lease, counting, ctx.counts)
        ctx.counts["requests"] = counting.requests
        finish_run(
            conn,
            run_id,
            "failed",
            dict(ctx.counts),
            [*ctx.errors, {"ref": "", "error": f"{type(e).__name__}: {e}"}],
        )
        raise
    _end_lease(lease, counting, ctx.counts)
    ctx.counts["requests"] = counting.requests
    status = "partial" if ctx.errors else "succeeded"
    finish_run(conn, run_id, status, dict(ctx.counts), ctx.errors)
    result = RunResult(run_id, status, ctx.counts, ctx.errors)
    if stopped:
        # Out of the caller too: nothing after run_cycle (a "backfill finished" mark, the next
        # session) may run, so the stop is exactly a clean exit right after the saved cursor.
        raise OutOfTime(result)
    return result


def _end_lease(
    lease: LeasedConnection | None, counting: CountingClient, counts: Counter[str]
) -> None:
    """The work is over: the run's closing update needs no deadline and no release."""
    counting.lease = None
    if lease is not None:
        lease.deadline = None
        counts["db_connects"] = lease.connects


# --- poll mode (K-762, decision 0726) ----------------------------------------------------------


class SourceProbe:
    """A probe's memory: one conditional GET per URL, with the SHA-256 of the last body kept in
    memory. An unchanged URL answers 304 and costs nothing. A 200 whose bytes differ is a change;
    a 200 under a new ETag but the same bytes is not (some hosts move the ETag every answer). A
    file that was missing (404, or a 200 "file not found" page the source serves with per-request
    bytes) is the missing state, and the first sight of a URL is its baseline, because the start
    run has just read it.

    A `digest` may replace the SHA-256 when the bytes carry a per-request field and only part of
    the body says whether anything changed: the vote numbers of a menu, the guids of a feed, the
    roll calls of a floor summary (K-762, decision 0726).

    A probe writes no run row, cursor, or raw object (rule 4), and stores nothing. It uses the
    same `PoliteClient` as the runs, so rule 12's pacing, robots.txt and the rule 13 User-Agent
    apply; under `KESTREL_SHARED_PACING` its request reserves a slot in `ingest.host_pacing`, as
    every polite request does (decision 0079).
    """

    def __init__(self) -> None:
        self.validators: dict[str, dict[str, str]] = {}
        self.seen: dict[str, Any] = {}

    def check(
        self,
        client: Any,
        url: str,
        *,
        missing: Callable[[Response], bool] | None = None,
        digest: Callable[[bytes], Any] | None = None,
    ) -> bool:
        held = self.validators.get(url, {})
        resp = client.get(url, etag=held.get("etag"), last_modified=held.get("last_modified"))
        if resp.status == 304:
            return False
        if resp.status in (404, 410) or (
            resp.status == 200 and missing is not None and missing(resp)
        ):
            self.seen[url] = None
            return False
        if resp.status != 200:
            raise FetchFailed(f"{url}: HTTP {resp.status}")
        fresh = {k: v for k, v in (("etag", resp.etag), ("last_modified", resp.last_modified)) if v}
        if fresh:
            self.validators[url] = fresh
        else:
            self.validators.pop(url, None)
        sha = digest(resp.body) if digest is not None else hashlib.sha256(resp.body).hexdigest()
        before = self.seen[url] if url in self.seen else _UNSEEN
        self.seen[url] = sha
        if before is _UNSEEN:
            return False
        return before is None or before != sha

    def changed(self, client: Any, urls: Iterable[str]) -> bool:
        """Whether any of these URLs changed. Every one is read, so each keeps its validators."""
        changed = False
        for url in urls:
            if self.check(client, url):
                changed = True
        return changed


def probe_args(argv: list[str]) -> tuple[float, float] | None:
    """`--hours H [--every S]`, or None when the arguments are not a poll start. No arguments
    mean one cron start, as before."""
    hours: float | None = None
    every = DEFAULT_EVERY
    args = list(argv)
    while args:
        arg = args.pop(0)
        if arg == "--hours" and args:
            try:
                hours = float(args.pop(0))
            except ValueError:
                return None
        elif arg == "--every" and args:
            try:
                every = max(MIN_EVERY, float(args.pop(0)))
            except ValueError:
                return None
        else:
            return None
    if hours is None:
        return None
    return hours, every


def stop_on_sigterm() -> tuple[threading.Event, Callable[[], None]]:
    """A flag SIGTERM sets, and a function that puts the previous handler back. In a thread other
    than the main one, or where signals are unavailable, it does nothing."""
    event = threading.Event()
    previous: Any = None
    try:
        previous = signal.signal(signal.SIGTERM, lambda *_: event.set())
    except (ValueError, AttributeError):
        previous = None

    def restore() -> None:
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)

    return event, restore


def idle_seconds(source: str) -> float:
    """The source's out-of-session pace (decision 0461), in seconds."""
    from kestrel_ingest.fast.registry import idle_every

    return idle_every(source).total_seconds()


def serve(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    source: str,
    jurisdiction_id: str | None,
    run: Callable[[Any, Any, RawStore], RunResult | list[RunResult] | None],
    probe: Callable[[Any], bool] | None = None,
    seconds: float,
    every: float = DEFAULT_EVERY,
    sweep: float = SWEEP,
    sweep_from_start: bool = False,
    timezone: str = "UTC",
    idle: float | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    session: Callable[[], bool] | None = None,
    stop: Callable[[], bool] = lambda: False,
    log: Callable[[str], None] = print,
) -> dict[str, int]:
    """Stay up for `seconds` in poll mode (K-762, decision 0726).

    The start run is a cron start. In session, every `every` seconds the probe is asked whether
    the source changed; a True runs one cycle, exactly as a cron start would (same cursor, same
    `run_cycle`, same events). A False opens no run and writes no row of its own. Every `sweep`
    seconds without a run, a full cycle runs anyway. Out of session neither probes nor sweeps run
    faster than the source's `idle_every`, and the runner's own `is_due` decides. A failing probe
    waits 30, 60, 120, then 300 seconds, and at the cap opens a failed run so the health check
    still sees it. A run that raises is logged, and the next sweep and probe wait on its own ladder
    (30, 60, 120, then 300 seconds), which only a successful run resets, so a 429 or a dropped
    network never ends the poller and a probe that recovers cannot restart the failing run at the
    base wait. After `seconds`, or when `stop` says so, the current cycle finishes and it returns
    its counts. `idle` overrides the source's registry idle pace for a runner whose old cron
    cadence between sessions must stay as it was (K-762's Congress and New Jersey vote runners).
    """
    every = max(MIN_EVERY, float(every))
    sweep = max(every, float(sweep))
    idle = idle if idle is not None else idle_seconds(source)
    idle_grace = min(SLACK.total_seconds(), idle / 10)
    started = clock()
    end = started + seconds
    out: dict[str, int] = {"probes": 0, "changes": 0, "runs": 0, "sweeps": 0}
    pending: list[dict[str, str]] = []
    attempts = 0
    failed_runs = 0
    next_probe_at = 0.0
    next_sweep_at = 0.0

    def release() -> None:
        closer = getattr(conn, "release", None)
        if callable(closer):
            closer()

    def in_session_now() -> bool:
        if session is not None:
            return session()
        if jurisdiction_id is None:
            return False
        found = in_session(conn, jurisdiction_id, local_today(now(), timezone))
        release()
        return found

    def cycle() -> bool:
        """One run. `run_cycle` has already written the failed run row when it raised, so this
        only logs the failure; the caller backs off."""
        out["runs"] += 1
        try:
            try:
                result = run(conn, client, store)
            except OutOfTime as stopped:
                result = stopped.result
        except Exception as e:  # noqa: BLE001 - any failed run backs off
            log(f"{source}: run failed: {type(e).__name__}: {e}")
            return False
        finally:
            release()
        results = result if isinstance(result, list) else [result]
        if not results:
            log(f"{source}: not due (out of session, checked within its idle pace)")
        for one in results:
            if one is None:
                log(f"{source}: not due (out of session, checked within its idle pace)")
                continue
            log(f"run {one.run_id} {source}: {one.status} {dict(one.counts)}")
            for error in one.errors:
                log(f"  {error['ref']}: {error['error']}")
        return True

    def ran() -> bool:
        """One cycle, then the next sweep and probe through the same backoff ladder a failing
        probe uses. A run that keeps failing has its own count, which only a successful run
        resets: a probe that recovers must not send the run back to the base wait. A successful
        run clears the errors waiting on it."""
        nonlocal failed_runs, next_probe_at, next_sweep_at
        started = clock()
        if cycle():
            failed_runs = 0
            pending.clear()
            # `sweep_from_start` times sweeps start to start, as a cron line did (K-900).
            next_sweep_at = (
                # Never back to back: a run longer than the sweep still leaves `every` seconds.
                max(started + sweep, clock() + every) if sweep_from_start else clock() + sweep
            )
            next_probe_at = max(next_probe_at, clock() + every)
            return True
        failed_runs += 1
        wait = BACKOFF[min(failed_runs, len(BACKOFF)) - 1]
        next_sweep_at = clock() + wait
        next_probe_at = max(next_probe_at, clock() + wait)
        return False

    def report_failure(errors: list[dict[str, str]]) -> None:
        """A probe that keeps failing gets a failed run at the backoff cap, so the health check
        (decision 0303) sees a source that is failing, not one that silently polls."""
        out["runs"] += 1
        run_id = start_run(conn, source, jurisdiction_id, "live")
        finish_run(conn, run_id, "failed", {}, list(errors))
        release()
        log(f"run {run_id} {source}: failed {{}}")
        for error in errors:
            log(f"  {error['ref']}: {error['error']}")

    ran()  # the start run: a cron start, exactly
    next_idle_at = next_sweep_at if attempts else clock() + idle - idle_grace
    next_session_at = started + SESSION_CHECK
    in_sess = in_session_now()

    while not stop() and clock() < end:
        at = clock()
        if at >= next_session_at:
            in_sess = in_session_now()
            next_session_at = at + SESSION_CHECK
        if in_sess:
            if at >= next_sweep_at:
                out["sweeps"] += 1
                ran()
            elif probe is not None and at >= next_probe_at:
                out["probes"] += 1
                try:
                    changed = probe(client)
                except Exception as e:  # noqa: BLE001 - any probe failure backs off
                    attempts += 1
                    wait = BACKOFF[min(attempts, len(BACKOFF)) - 1]
                    pending.append({"ref": "", "error": f"{type(e).__name__}: {e}"})
                    next_probe_at = at + wait
                    if wait >= BACKOFF[-1]:
                        report_failure(pending)
                        pending.clear()
                else:
                    attempts = 0
                    pending.clear()
                    if changed:
                        out["changes"] += 1
                        ran()
                    else:
                        next_probe_at = at + every
        elif at >= next_idle_at:
            next_idle_at = clock() + idle - idle_grace if ran() else next_sweep_at

        wake = min(end, next_session_at)
        if in_sess:
            wake = min(wake, next_sweep_at)
            if probe is not None:
                wake = min(wake, next_probe_at)
        else:
            wake = min(wake, next_idle_at)
        # Sleep in short steps, so a SIGTERM is seen within a second and the current cycle, not
        # the sleep, is what the process finishes.
        while not stop() and clock() < wake:
            sleep(min(1.0, max(0.01, wake - clock())))
    return out


# --- command line ------------------------------------------------------------------------------


def normalizer_url() -> str:
    url = os.environ.get("KESTREL_NORMALIZER_DATABASE_URL")
    if url:
        return url
    db = os.environ.get("KESTREL_DB_NAME", "kestrel")
    return f"postgres://kestrel_normalizer:kestrel_normalizer@localhost:5432/{db}"


def raw_store() -> RawStore:
    if os.environ.get("R2_ACCOUNT_ID"):
        return R2RawStore.from_env()
    return LocalRawStore(Path(os.environ.get("KESTREL_RAW_DIR", "data/raw")))


def main(
    argv: list[str],
    *,
    source: str,
    module: str,
    run: Callable[[Any, PoliteClient, RawStore], RunResult | None],
    probe: Callable[[Any], bool] | None = None,
    jurisdiction_id: str | None = None,
    timezone: str = "UTC",
    idle: float | None = None,
    sweep_from_start: bool = False,
) -> int:
    """The shared command line: `python -m <module>` with no arguments is one cron start, as
    before. `python -m <module> --hours H [--every S]` is poll mode (K-762, decision 0726); a
    runner that polls passes its `probe` and its `jurisdiction_id`. Refuses to start without the
    rule 13 settings."""
    options = probe_args(argv)
    if argv and options is None:
        advertised = " [--hours H [--every S]]" if probe is not None else ""
        print(f"usage: python -m {module}{advertised}", file=sys.stderr)
        return 2
    if options is not None and jurisdiction_id is None:
        print(f"{module}: --hours needs a jurisdiction", file=sys.stderr)
        return 2
    agent = live_user_agent()
    url = normalizer_url()
    conn = LeasedConnection(lambda: connect(url))
    if options is not None:
        hours, every = options
        stopping, restore = stop_on_sigterm()
        try:
            counts = serve(
                conn,
                PoliteClient(agent),
                raw_store(),
                source=source,
                jurisdiction_id=jurisdiction_id,
                run=run,
                probe=probe,
                seconds=hours * 3600,
                every=every,
                timezone=timezone,
                idle=idle,
                sweep_from_start=sweep_from_start,
                stop=stopping.is_set,
            )
        finally:
            restore()
            conn.close()
        print(
            f"{source}: {counts['probes']} probes, {counts['changes']} changes,"
            f" {counts['runs']} runs"
        )
        return 0
    try:
        result = run(conn, PoliteClient(agent), raw_store())
    except OutOfTime as stop:
        result = stop.result
        print(f"{source}: backfill stopped for time; the next start resumes it")
    finally:
        conn.close()
    if result is None:
        print(f"{source}: not due (out of session, checked within its idle pace)")
        return 0
    print(f"run {result.run_id} {source}: {result.status} {dict(result.counts)}")
    for error in result.errors:
        print(f"  {error['ref']}: {error['error']}")
    return 0
