"""The text fleet: every site's text jobs at once, on three database connections (K-193).

    python -m kestrel_ingest.text.fleet [--writers 2] [--parsers N] [--hours H]

The job worker (`text/worker.py`) holds a database connection for each job from claim to
commit, through the fetch and the parse. Its jobs share the normalizer's pooled connections
with every other archbox job, so only a few ran at once, and the queue moved about 1,100 jobs
an hour while the sites would take one request a second each. The fleet splits a job across
threads that need no connection while they wait:

* The **claimer** (one connection) claims about a minute of jobs for each selected site in one
  statement and books that time in `ingest.host_pacing`, so no other worker on any machine
  fetches from the site meanwhile (decision 0079). When a site needs more time it books more,
  after whatever another worker booked. It stores each payload's `ingest.raw_objects` row
  before the payload is parsed (AGENTS.md rule 3), settles finished jobs in batches, and queues
  the text backlog itself every hour (decision 0221), so the queue never waits on a free slot.
* One **fetch thread per site** keeps the site's own pace: one request a second, or the
  robots.txt `Crawl-delay` when that is longer (rule 12), inside the time the claimer booked.
  It writes the payload to object storage and hands it on. It has no database connection.
* A **parse pool** of processes reads the PDFs, Word files and pages (`fetch.read_text`).
* A claimed version whose URL another version's text was read from, around when it appeared,
  skips the fetch and the parse: a writer publishes that text for it (`text/reuse.py`, decision
  0367).
* The **writers** (two connections by default) publish the texts in batches with
  `fetch.publish_texts`, which writes for each text what `fetch.publish_text` writes for the
  job worker: text, line map, sections, diffs, follow-up jobs (decision 0313).

A fetched text can wait for a writer, so the claimer renews the lease of every job it still
holds, and holds no more jobs than the fleet settles in WRITE_AHEAD seconds at its measured
pace (decision 0313). A fleet that dies renews nothing, and its leases run out as before.

Each run is one `ingest.runs` row (adapter 'bill-text'), started again every hour. The fleet
runs only `fetch_text` jobs and expires their leases every minute. The scheduled job worker
runs the other text jobs. On SIGTERM or SIGINT the fleet stops claiming, finishes what it
has fetched, and puts the jobs it never fetched back as they were.
"""

from __future__ import annotations

import argparse
import multiprocessing
import os
import queue
import signal
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import Executor, Future, ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from kestrel_ingest.http import PoliteClient, Response, live_user_agent
from kestrel_ingest.jobs import (
    LEASE,
    HostJob,
    Job,
    PermanentJobError,
    claim_host_blocks,
    complete_many,
    expire_leases,
    fail_many,
    pause_host,
    release_many,
    renew_leases,
    requeue_moved,
    reserve_hosts,
    worker_id,
)
from kestrel_ingest.pipeline import run_guard
from kestrel_ingest.pipeline.adapter import RawPart
from kestrel_ingest.pipeline.raw_store import object_key
from kestrel_ingest.pipeline.runs import finish_run, start_run
from kestrel_ingest.text import backfill as text_backfill
from kestrel_ingest.text import reuse
from kestrel_ingest.text.after_enactment import is_session_law
from kestrel_ingest.text.fetch import (
    SOURCE,
    Publish,
    TextStore,
    _backfill_sections,
    bot_challenge,
    disallowed_document,
    publish_texts,
    quote_url,
    read_text,
)
from kestrel_ingest.text.hosts import (
    NO_ANSWER_PAUSE_MINUTES,
    NO_ANSWER_TRIES,
    no_answer,
    no_answer_error,
    not_version_text,
    pause_note,
    robots_disallowed,
    unreachable,
)
from kestrel_ingest.text.pdf_lines import BillText

# A block is about this many seconds of one site's requests.
BLOCK_SECONDS = 60.0
# Added to each booked block: a request can start a moment late, and the next worker's must
# still come a full interval after it.
BLOCK_PAD = 1.0
# At most this many jobs claimed and not yet settled.
MAX_IN_FLIGHT = 3000
# Within that, no more than the fleet settles in this many seconds at its pace over the last
# RATE_WINDOW seconds, and never fewer than MIN_IN_FLIGHT (decision 0313): a claimed job then
# waits minutes for a writer, not the half hour of its lease, and a reader's request is not
# queued behind thousands of fetched texts.
WRITE_AHEAD = 600.0
RATE_WINDOW = 300.0
MIN_IN_FLIGHT = 300
# The claimer renews this often the lease of each job it holds whose lease began longer ago than
# this (decision 0313), so a held job's lease is at most about twice this old, inside LEASE.
RENEW_EVERY = 600.0
# Texts a writer publishes at once: a few statements and one transaction for all of them.
WRITE_BATCH = 25
# Sites claimed in one statement.
MAX_SITES = 200
# A site's thread asks for its next block when fewer jobs than this are queued.
LOW_WATER = 10
# The backlog is queued this often (decision 0221's hourly run, now inside the fleet).
BACKLOG_EVERY = 3600.0
# ... and again when the fleet has nothing due, at most this often (decision 0312), so a queue
# that runs dry between hourly passes is topped up within minutes.
BACKLOG_WHEN_IDLE = 600.0
# The backlog reads every session's versions this often; its other calls read the current
# sessions' only (K-312, decision 0385).
BACKLOG_OLDER_EVERY = 86400.0
# Running fetch_text jobs whose lease ran out (a worker that died) go back to pending this often:
# the fleet claims only pending jobs (decision 0312).
EXPIRE_EVERY = 60.0
# Sites fetched at once, unless KESTREL_TEXT_CONCURRENCY says otherwise (decision 0312). Each
# site's thread waits out its own one request a second, so this bounds the request rate, not the
# database connections, which stay at one claimer and the writers.
CONCURRENCY_ENV = "KESTREL_TEXT_CONCURRENCY"
WRITERS_ENV = "KESTREL_TEXT_WRITERS"
# A new ingest.runs row this often, so a run that stopped is closed by stale_runs (K-187).
RUN_EVERY = 3600.0
# A request is sent only when the booking still covers it plus the site's full interval and this
# margin, so the next worker's request (at the booking's end) comes a full interval later.
SEND_MARGIN = 0.25
# A site's thread exits after this long with nothing to fetch.
IDLE_EXIT = 30.0
# On a stop, fetched texts are finished for at most this long (systemd waits 90 seconds); what
# is left stays running until its lease runs out and a worker takes it again.
DRAIN_SECONDS = 60.0


class Fetcher(Protocol):
    def get(self, url: str) -> Response: ...


@dataclass
class Item:
    """One claimed job on its way through the fleet."""

    hj: HostJob
    resp: Response | None = None
    part: RawPart | None = None
    text: BillText | None = None
    donor: reuse.Donor | None = None  # another version's text from the same URL (decision 0367)

    @property
    def job(self) -> Job:
        return self.hj.job


class Clock(Protocol):
    def monotonic(self) -> float: ...
    def sleep(self, seconds: float) -> None: ...


class _RealClock:
    def monotonic(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


@dataclass
class _Window:
    """The time the claimer booked for one site, on this process's monotonic clock."""

    start: float = 0.0
    end: float = 0.0
    asked: bool = False
    granted: threading.Event = field(default_factory=threading.Event)


class Site:
    """One site's queue and fetch thread. The thread keeps the site's spacing inside the time
    the claimer booked for it and asks for more when its next request would fall outside."""

    def __init__(self, fleet: Fleet, host: str) -> None:
        self.fleet = fleet
        self.host = host
        self.items: deque[Item] = deque()
        self.lock = threading.Lock()
        self.window = _Window()
        self.last = float("-inf")
        self.fetcher = fleet.fetcher_for(host, self.pace)
        self.thread = threading.Thread(target=self._run, name=f"site:{host}", daemon=True)
        self.done = False

    def gap(self) -> float:
        interval = getattr(self.fetcher, "interval", None)
        return float(interval(self.host)) if interval is not None else self.fleet.min_interval

    def queued(self) -> int:
        with self.lock:
            return len(self.items)

    def add(self, items: list[Item]) -> None:
        with self.lock:
            self.items.extend(items)

    def grant(self, wait: float, seconds: float) -> None:
        """The claimer booked `seconds` starting `wait` seconds from now."""
        now = self.fleet.clock.monotonic()
        w = self.window
        w.start, w.end, w.asked = now + wait, now + wait + seconds, False
        w.granted.set()

    def booking(self) -> float:
        """Seconds to book for this site's next block: its queue at its own spacing."""
        return (
            max(1, min(self.queued(), self.fleet.block_size(self.gap()))) * self.gap() + BLOCK_PAD
        )

    def pace(self, _host: str = "") -> None:
        """Wait for this site's next request slot (the fetcher calls it before each request).
        The booking must cover the request and a full interval after it: whoever books the
        site next may send at the booking's end (rule 12). The interval is read each time, so
        a longer Crawl-delay learned from robots.txt asks for a new booking at once."""
        clock = self.fleet.clock
        while True:
            gap = self.gap()
            w = self.window
            at = max(clock.monotonic(), self.last + gap, w.start)
            if at + gap + SEND_MARGIN <= w.end:
                # A prior booking can outlast the shutdown drain. Return the waiting
                # job to the site queue promptly so _release_queued refunds it.
                while (remaining := at - clock.monotonic()) > 0:
                    clock.sleep(min(1.0, remaining))
                    if self.fleet.stopping.is_set():
                        raise _Stopped
                self.last = clock.monotonic()
                return
            # Outside the booked time: ask for more, and wait for the claimer to book it.
            if self.fleet.stopping.is_set():
                raise _Stopped
            w.granted.clear()
            w.asked = True
            self.fleet.ask_time(self)
            w.granted.wait(timeout=5)

    def _run(self) -> None:
        idle_since = self.fleet.clock.monotonic()
        while not self.fleet.stopping.is_set():
            with self.lock:
                item = self.items.popleft() if self.items else None
            if item is None:
                if self.fleet.clock.monotonic() - idle_since > IDLE_EXIT and self.fleet.retire(
                    self
                ):
                    return
                self.fleet.clock.sleep(0.2)
                continue
            try:
                self.fleet.fetch(self, item)
            except _Stopped:
                with self.lock:
                    self.items.appendleft(item)
                return
            except Exception as e:  # noqa: BLE001 - e.g. object storage refused the payload
                # The job tries again later, and this site keeps fetching the rest.
                self.fleet.settle(item, f"{type(e).__name__}: {e}")
            idle_since = self.fleet.clock.monotonic()

    def drain(self) -> list[Item]:
        with self.lock:
            out = list(self.items)
            self.items.clear()
        return out


class _Stopped(Exception):
    pass


class _FleetClient(PoliteClient):
    """The polite client with the fleet's own spacing in place of the shared pacing: the
    claimer already booked the site's time in ingest.host_pacing for every machine to see. The
    robots.txt rules, the Crawl-delay, and the User-Agent stay the client's (rules 12 and 13)."""

    def __init__(self, user_agent: str, pace: Callable[[str], None]) -> None:
        super().__init__(user_agent)
        self._pace = pace

    def _wait(self, host: str, send: Callable[[], None] | None = None) -> None:
        self._pace(host)
        if send is not None:
            send()


def _parse(url: str, body: bytes, media_type: str | None, listed: str | None) -> BillText:
    return read_text(url, body, media_type, listed)


class Fleet:
    def __init__(
        self,
        connect_db: Callable[[], Any],
        store: TextStore,
        *,
        fetcher_for: Callable[[str, Callable[[str], None]], Fetcher] | None = None,
        parser: Executor | None = None,
        writers: int = 2,
        min_interval: float = 1.0,
        clock: Clock | None = None,
        locked_by: str | None = None,
        max_in_flight: int = MAX_IN_FLIGHT,
        backlog_every: float = BACKLOG_EVERY,
        per_host: int = text_backfill.PER_HOST,
        drain_seconds: float = DRAIN_SECONDS,
        max_sites: int = MAX_SITES,
        backlog_when_idle: float = BACKLOG_WHEN_IDLE,
        lease: timedelta = LEASE,
        renew_every: float | None = None,
        expire_every: float = EXPIRE_EVERY,
        write_batch: int = WRITE_BATCH,
        min_in_flight: int = MIN_IN_FLIGHT,
    ) -> None:
        self.connect_db = connect_db
        self.store = store
        self._fetcher_for = fetcher_for
        self.parser = parser
        self.writer_count = writers
        self.min_interval = min_interval
        self.clock: Clock = clock or _RealClock()
        self.who = locked_by or worker_id()
        self.max_in_flight = max_in_flight
        self.backlog_every = backlog_every
        self.per_host = per_host
        self.drain_seconds = drain_seconds
        self.max_sites = max(1, max_sites)
        self.backlog_when_idle = backlog_when_idle
        self.lease = lease
        self.renew_every = (
            min(RENEW_EVERY, lease.total_seconds() / 3) if renew_every is None else renew_every
        )
        if 2 * self.renew_every >= lease.total_seconds():
            raise ValueError("a lease renewed this seldom can run out while it is held")
        self.expire_every = expire_every
        self.write_batch = max(1, write_batch)
        self.min_in_flight = min_in_flight
        self.backlog_older_at = float("-inf")

        self.stopping = threading.Event()
        self.sites: dict[str, Site] = {}
        self.sites_lock = threading.Lock()
        self.asks: queue.SimpleQueue[Site] = queue.SimpleQueue()
        self.fetched: queue.SimpleQueue[Item] = queue.SimpleQueue()
        self.parsed: queue.Queue[Item | None] = queue.Queue()
        self.outcomes: queue.SimpleQueue[tuple[Item, str | None, bool]] = queue.SimpleQueue()
        # (a URL the site did not answer, the site's jobs not yet fetched), for the claimer.
        self.silent: queue.SimpleQueue[tuple[str, list[Item]]] = queue.SimpleQueue()
        self.in_flight = 0
        self.in_flight_lock = threading.Lock()
        # The jobs claimed and not yet settled, whose leases the claimer renews.
        self.held: dict[int, Job] = {}
        # (monotonic time, jobs settled or put back), for the claim limit.
        self.freed: deque[tuple[float, int]] = deque()
        self.started = 0.0
        self.counts: dict[str, int] = {}
        self.counts_lock = threading.Lock()
        self.run_id = 0

    # --- pieces the threads call ---------------------------------------------------------------

    def fetcher_for(self, host: str, pace: Callable[[str], None]) -> Fetcher:
        if self._fetcher_for is not None:
            return self._fetcher_for(host, pace)
        return _FleetClient(live_user_agent(), pace)

    def block_size(self, gap: float) -> int:
        return max(1, int(BLOCK_SECONDS / max(gap, 0.001)))

    def ask_time(self, site: Site) -> None:
        self.asks.put(site)

    def retire(self, site: Site) -> bool:
        """Remove an idle site, unless the claimer has just queued it more."""
        with self.sites_lock:
            if site.queued():
                return False
            self.sites.pop(site.host, None)
            site.done = True
            return True

    def _count(self, key: str, n: int = 1) -> None:
        with self.counts_lock:
            self.counts[key] = self.counts.get(key, 0) + n

    def settle(self, item: Item, error: str | None = None, permanent: bool = False) -> None:
        self.outcomes.put((item, error, permanent))

    def fetch(self, site: Site, item: Item) -> None:
        """Steps the job worker's fetch_text takes before it parses (text/fetch.py)."""
        hj = item.hj
        if not hj.found:
            self.settle(item, f"no core.bill_versions row {hj.job.payload}", True)
            return
        if hj.has_text:
            # Only the sections may be missing; a writer fills them from the stored text.
            self.parsed.put(item)
            return
        url = hj.url or ""
        if not_version_text(url):
            self.settle(item, f"{url}: a bill page, not the text of a version", True)
            return
        if unreachable(url):
            # Before robots.txt: a site behind a bot challenge, or one whose robots.txt disallows
            # us, gets no request at all (decision 0392).
            why = (
                "robots.txt disallows fetching it" if robots_disallowed(url) else "a bot challenge"
            )
            self.settle(item, f"{url}: the site restricts automated access ({why})", True)
            return
        if disallowed_document(url):
            # Before robots.txt too: a host we never read from costs no request (K-289).
            self.settle(item, f"{url}: listed only; the site's robots.txt disallows it", True)
            return
        fetch_url = quote_url(url)
        allowed = getattr(site.fetcher, "allowed", None)
        try:
            if allowed is not None and not allowed(fetch_url):
                self.settle(item, f"{url}: robots.txt disallows fetching it", True)
                return
            resp = site.fetcher.get(fetch_url)
        except _Stopped:
            raise
        except Exception as e:  # a network error: try again later, as the job worker does
            if no_answer(e):
                # The site did not answer (decision 0293): this job gets NO_ANSWER_TRIES tries,
                # and the site's other jobs go back, held for an hour, without a request each.
                err = no_answer_error(url, e)
                permanent = item.job.attempts >= NO_ANSWER_TRIES
                self.settle(item, f"{type(err).__name__}: {err}", permanent)
                self.silent.put((url, site.drain()))
                return
            self.settle(item, f"{type(e).__name__}: {e}")
            return
        part = RawPart("text", url, datetime.now(UTC), resp.status, resp.media_type, resp.body)
        # Rule 3: the payload goes to object storage here, and its raw_objects row (written by
        # the claimer) before anything parses it.
        self.store.put(object_key(SOURCE, part.sha256), part.body, part.media_type)
        item.resp, item.part = resp, part
        self.fetched.put(item)

    # --- the claimer ---------------------------------------------------------------------------

    def _record_raw(self, conn: Any, items: list[Item]) -> None:
        parts = [i.part for i in items if i.part is not None]
        cur = conn.cursor()
        cur.execute(
            "insert into ingest.raw_objects"
            " (run_id, source, url, fetched_at, http_status, media_type, bytes, sha256, object_key)"
            " select %s, %s, u, f, s, m, b, h, k from unnest(%s::text[], %s::timestamptz[],"
            " %s::int[], %s::text[], %s::bigint[], %s::bytea[], %s::text[])"
            " as x(u, f, s, m, b, h, k)",
            (
                self.run_id,
                SOURCE,
                [p.url for p in parts],
                [p.fetched_at for p in parts],
                [p.http_status for p in parts],
                [p.media_type for p in parts],
                [len(p.body) for p in parts],
                [p.sha256 for p in parts],
                [object_key(SOURCE, p.sha256) for p in parts],
            ),
        )
        conn.commit()

    def _route_fetched(self, conn: Any) -> None:
        items: list[Item] = []
        while True:
            try:
                items.append(self.fetched.get_nowait())
            except queue.Empty:
                break
        if not items:
            return
        self._record_raw(conn, items)
        for item in items:
            resp = item.resp
            assert resp is not None
            url = item.hj.url or ""
            if bot_challenge(resp):
                self.settle(
                    item, f"{url}: HTTP {resp.status}, a bot challenge, not the document", True
                )
            elif resp.status != 200:
                self.settle(item, f"RuntimeError: {url}: HTTP {resp.status}")
            else:
                self._submit_parse(item)

    def _submit_parse(self, item: Item) -> None:
        resp = item.resp
        assert resp is not None
        args = (item.hj.url or "", resp.body, resp.media_type, item.hj.media_type)
        if self.parser is None:
            self._parsed(item, None, args)
            return
        future = self.parser.submit(_parse, *args)
        future.add_done_callback(lambda f: self._parsed(item, f, args))

    def _parsed(self, item: Item, future: Future[BillText] | None, args: tuple[Any, ...]) -> None:
        try:
            item.text = future.result() if future is not None else _parse(*args)
        except PermanentJobError as e:
            self.settle(item, f"PermanentJobError: {e}", True)
            return
        except Exception as e:
            self.settle(item, f"{type(e).__name__}: {e}")
            return
        self.parsed.put(item)

    def _settle_outcomes(self, conn: Any) -> None:
        done: list[Job] = []
        failed: list[tuple[Job, str, bool]] = []
        fetched_from: list[tuple[Job, str]] = []  # the URL each permanent failure used
        while True:
            try:
                item, error, permanent = self.outcomes.get_nowait()
            except queue.Empty:
                break
            if error is None:
                done.append(item.job)
            else:
                failed.append((item.job, error, permanent))
                if permanent:
                    fetched_from.append((item.job, item.hj.url or ""))
        if not done and not failed:
            return
        # A live run may have changed the version's URL after the claim: the failure was the old
        # URL's, so the job goes back for the new one instead of dying (it would block the new
        # one's job, and the backlog never queues a version whose job is dead).
        moved = requeue_moved(conn, fetched_from)
        if moved:
            failed = [f for f in failed if f[0].id not in moved]
            self._count("url_changed", len(moved))
        held = complete_many(conn, done)
        self._count("done", held)
        self._count("lost", len(done) - held)
        statuses = fail_many(conn, failed)
        for status, n in statuses.items():
            self._count(status, n)
        self._count("lost", len(failed) - sum(statuses.values()))
        back = [j for j, _ in fetched_from if j.id in moved]
        self._free([*done, *(job for job, _, _ in failed), *back])

    def _hold_silent(self, conn: Any) -> None:
        """Put back the jobs of a site that did not answer, then hold all its pending jobs for
        NO_ANSWER_PAUSE_MINUTES (decision 0293)."""
        while True:
            try:
                url, items = self.silent.get_nowait()
            except queue.Empty:
                return
            released = release_many(conn, [i.job for i in items])
            self._free([i.job for i in items])
            held = pause_host(conn, url, NO_ANSWER_PAUSE_MINUTES, pause_note(url))
            self._count("released", released)
            self._count("held_no_answer", held)

    def _book_asked(self, conn: Any) -> None:
        asked: dict[str, Site] = {}
        while True:
            try:
                site = self.asks.get_nowait()
            except queue.Empty:
                break
            asked[site.host] = site
        if not asked:
            return
        seconds = {h: s.booking() for h, s in asked.items()}
        for host, wait in reserve_hosts(conn, seconds).items():
            asked[host].grant(wait, seconds[host])

    def _free(self, jobs: list[Job]) -> None:
        """These jobs are settled or put back: no longer held, and counted for the pace."""
        with self.in_flight_lock:
            for j in jobs:
                self.held.pop(j.id, None)
            self.in_flight -= len(jobs)
            self.freed.append((self.clock.monotonic(), len(jobs)))

    def claim_limit(self) -> int:
        """Jobs to hold at most: what the fleet settled in the last RATE_WINDOW seconds, at that
        pace for WRITE_AHEAD seconds, between min_in_flight and max_in_flight. What the fleet
        holds is then settled well inside its lease, however slow the writers (decision 0313)."""
        now = self.clock.monotonic()
        with self.in_flight_lock:
            while self.freed and self.freed[0][0] < now - RATE_WINDOW:
                self.freed.popleft()
            settled = sum(n for _, n in self.freed)
        # Over at least a minute, so the first batch settled is not taken for the pace.
        span = max(60.0, min(RATE_WINDOW, now - self.started))
        ahead = int(settled / span * WRITE_AHEAD)
        return max(self.min_in_flight, min(self.max_in_flight, ahead))

    def _renew(self, conn: Any) -> None:
        """Start again the lease of each job this fleet holds whose lease began over
        `renew_every` seconds ago: a fetched text waiting for a writer keeps its job. Only this
        worker's own attempt is renewed (`renew_leases`)."""
        with self.in_flight_lock:
            held = list(self.held.values())
        renewed = renew_leases(conn, self.who, held, self.renew_every)
        if renewed:
            self._count("lease_renewed", renewed)

    def _claim(self, conn: Any) -> int:
        limit = min(self.max_in_flight, self.claim_limit())
        with self.in_flight_lock:
            room = limit - self.in_flight
        if room <= 0 or self.stopping.is_set():
            return 0
        with self.sites_lock:
            sites = dict(self.sites)
        own = [h for h, s in sites.items() if s.queued() < LOW_WATER]
        skip = [h for h, s in sites.items() if s.queued() >= LOW_WATER]
        sizes = {h: self.block_size(s.gap()) for h, s in sites.items()}
        size = max(1, min(self.block_size(self.min_interval), room))
        # The sites with enough queued still fetch; the claim may add only the rest.
        hosts = self.max_sites - len(skip)
        if hosts <= 0:
            return 0
        claimed = claim_host_blocks(
            conn,
            self.who,
            hosts=hosts,
            size=size,
            sizes=sizes,
            own=own,
            skip=skip,
        )
        if not claimed:
            return 0
        self._count("claimed", len(claimed))
        with self.in_flight_lock:
            self.in_flight += len(claimed)
            for hj in claimed:
                self.held[hj.job.id] = hj.job
        # A version whose file another version's text was read from goes to a writer with that
        # text, and its site never fetches it (text/reuse.py, decision 0367).
        found = reuse.donors(
            conn.cursor(),
            [
                (str(hj.job.payload["version_id"]), hj.url)
                for hj in claimed
                if hj.found and not hj.has_text and hj.url and hj.bill_id
            ],
        )
        conn.commit()
        by_host: dict[str, list[Item]] = {}
        for hj in claimed:
            donor = found.get(str(hj.job.payload.get("version_id"))) if hj.found else None
            if donor is not None:
                self.parsed.put(Item(hj, donor=donor))
                continue
            by_host.setdefault(hj.host, []).append(Item(hj))
        new: list[Site] = []
        with self.sites_lock:
            for host, items in by_host.items():
                site = self.sites.get(host)
                if site is None or site.done:
                    site = Site(self, host)
                    self.sites[host] = site
                    new.append(site)
                site.add(items)
        if new:
            # A new site's first block, booked before its thread sends anything.
            seconds = {s.host: s.booking() for s in new}
            waits = reserve_hosts(conn, seconds)
            for s in new:
                s.grant(waits.get(s.host, 0.0), seconds[s.host])
                s.thread.start()
        return len(claimed)

    def _expire(self, conn: Any) -> None:
        cur = conn.cursor()
        for status, n in expire_leases(cur, ["fetch_text"], self.lease).items():
            self._count(f"lease_expired_{status}", n)
        conn.commit()

    def _queue_backlog(self, conn: Any) -> None:
        raised = text_backfill.raise_open(conn)
        now = self.clock.monotonic()
        older = now - self.backlog_older_at >= BACKLOG_OLDER_EVERY
        due = text_backfill.backlog(conn, self.per_host, older=older)
        if older:
            self.backlog_older_at = now
        conn.commit()
        queued = text_backfill.queue_tiered(conn, due)
        self._count("backlog_raised", raised)
        self._count("backlog_queued", queued)
        print(f"text fleet: backlog raised {raised} open jobs, queued {queued} of {len(due)}")

    # --- the writers ---------------------------------------------------------------------------

    def _write(self) -> None:
        conn = self.connect_db()
        try:
            while True:
                batch, stop = self._take_batch()
                if batch:
                    self._write_batch(conn, batch)
                if stop:
                    return
        finally:
            conn.close()

    def _take_batch(self) -> tuple[list[Item], bool]:
        """The next parsed texts, up to write_batch: the first waited for, the rest only if
        already there, so a text never waits for a batch to fill. True when told to stop."""
        first = self.parsed.get()
        if first is None:
            return [], True
        batch = [first]
        while len(batch) < self.write_batch:
            try:
                item = self.parsed.get_nowait()
            except queue.Empty:
                break
            if item is None:
                return batch, True
            batch.append(item)
        return batch, False

    def _write_batch(self, conn: Any, items: list[Item]) -> None:
        """Publish these texts together (`publish_texts`) and settle each one. A version that
        already had text gets only its missing sections, as before."""
        texts: list[Item] = []
        for item in items:
            if not item.hj.has_text:
                texts.append(item)
                continue
            try:
                _backfill_sections(conn, self.store, str(item.hj.job.payload["version_id"]))
            except Exception as e:  # noqa: BLE001 - settled as the job worker settles it
                self._settle_error(conn, item, e)
            else:
                self.settle(item)
        texts = self._load_donated(conn, texts)
        if not texts:
            return
        results: list[Any]
        try:
            results = list(publish_texts(conn, self.store, [self._publish(i) for i in texts]))
        except Exception as e:  # noqa: BLE001 - e.g. the connection dropped: each tries again
            results = [e] * len(texts)
        for item, result in zip(texts, results, strict=True):
            if isinstance(result, Exception):
                self._settle_error(conn, item, result)
                continue
            if result.coarse:
                # Changed pieces a diff left whole, past its work budget (decision 0286).
                self._count("coarse_diffs", result.coarse)
            if item.donor is not None:
                self._count("reused")
            self.settle(item)

    def _load_donated(self, conn: Any, items: list[Item]) -> list[Item]:
        """Read the donors' texts of the items that take another version's text: one read of
        their line maps and one object read each. An item whose text cannot be read is settled
        with its error, to try again later. Returns the items ready to publish."""
        donated = [i.donor for i in items if i.donor is not None and i.text is None]
        if not donated:
            return items
        try:
            got = reuse.donor_texts(conn.cursor(), self.store, donated)
            conn.commit()
        except Exception as e:  # noqa: BLE001 - e.g. the connection dropped: each tries again
            got = {d.version_id: e for d in donated}
        ready: list[Item] = []
        for item in items:
            if item.donor is not None and item.text is None:
                text = got[item.donor.version_id]
                if isinstance(text, Exception):
                    self._settle_error(conn, item, text)
                    continue
                item.text = text
            ready.append(item)
        return ready

    def _settle_error(self, conn: Any, item: Item, e: Exception) -> None:
        conn.rollback()
        if isinstance(e, PermanentJobError):
            self.settle(item, f"PermanentJobError: {e}", True)
        else:
            self.settle(item, f"{type(e).__name__}: {e}")

    def _publish(self, item: Item) -> Publish:
        hj = item.hj
        assert item.text is not None and hj.bill_id is not None
        url = hj.url or ""
        if item.donor is not None:
            source_key, is_pdf = item.donor.source_key, item.donor.is_pdf
        else:
            assert item.part is not None
            source_key = object_key(SOURCE, item.part.sha256)
            is_pdf = item.part.body.startswith(b"%PDF-")
        return Publish(
            bill_id=hj.bill_id,
            version_id=str(hj.job.payload["version_id"]),
            url=url,
            text=item.text,
            source_object_key=source_key,
            enactment=is_session_law(url) and is_pdf,
        )

    # --- the loop ------------------------------------------------------------------------------

    def idle(self) -> bool:
        with self.in_flight_lock:
            return self.in_flight == 0

    def run(self, *, until_idle: bool = False, hours: float | None = None) -> dict[str, int]:
        """Run until stopped (SIGTERM, `stopping`), for `hours`, or with `until_idle` until no job
        is due and nothing is in flight. Returns counts by outcome."""
        conn = self.connect_db()
        writers = [
            threading.Thread(target=self._write, name=f"writer:{i}", daemon=True)
            for i in range(self.writer_count)
        ]
        for w in writers:
            w.start()
        started = self.clock.monotonic()
        self.started = started
        last_backlog = float("-inf")
        last_expire = float("-inf")
        last_renew = started
        run_started = started
        self.run_id = start_run(conn, SOURCE, None, "live")
        try:
            while True:
                now = self.clock.monotonic()
                if hours is not None and now - started >= hours * 3600:
                    self.stopping.set()
                if self.stopping.is_set():
                    break
                if now - last_backlog >= self.backlog_every:
                    self._queue_backlog(conn)
                    last_backlog = now
                if now - last_renew >= self.renew_every:
                    self._renew(conn)
                    last_renew = now
                if now - last_expire >= self.expire_every:
                    self._expire(conn)
                    last_expire = now
                if now - run_started >= RUN_EVERY:
                    self._roll_run(conn)
                    run_started = now
                self._book_asked(conn)
                self._route_fetched(conn)
                self._settle_outcomes(conn)
                self._hold_silent(conn)
                claimed = self._claim(conn)
                if not claimed and self.idle() and now - last_backlog >= self.backlog_when_idle:
                    # Nothing due: top the queue up now rather than at the next hourly pass.
                    self._queue_backlog(conn)
                    last_backlog = now
                    claimed = self._claim(conn)
                if until_idle and not claimed and self.idle():
                    break
                if not claimed:
                    self.clock.sleep(0.5)
            self._stop(conn, writers)
        except BaseException as e:
            self.stopping.set()
            conn.rollback()
            self._release_queued(conn)
            finish_run(
                conn, self.run_id, "failed", self.counts, [{"ref": "", "error": f"{e!r}"[:2000]}]
            )
            raise
        unfinished = any(self.counts.get(k) for k in ("pending", "dead", "lost"))
        finish_run(conn, self.run_id, "partial" if unfinished else "succeeded", self.counts, [])
        conn.close()
        return dict(self.counts)

    def _roll_run(self, conn: Any) -> None:
        unfinished = any(self.counts.get(k) for k in ("pending", "dead", "lost"))
        finish_run(conn, self.run_id, "partial" if unfinished else "succeeded", self.counts, [])
        self.counts = {}
        self.run_id = start_run(conn, SOURCE, None, "live")

    def _release_queued(self, conn: Any) -> None:
        with self.sites_lock:
            sites = list(self.sites.values())
        left = [i.job for s in sites for i in s.drain()]
        released = release_many(conn, left)
        self._count("released", released)
        self._free(left)

    def _stop(self, conn: Any, writers: list[threading.Thread]) -> None:
        """Stop claiming, put back what no site fetched, and finish what was fetched."""
        self.stopping.set()
        deadline = self.clock.monotonic() + self.drain_seconds
        sites = list(self.sites.values())
        for s in sites:
            s.window.granted.set()  # a thread waiting for time sees `stopping`
        for s in sites:
            if s.thread.is_alive():  # at most one request each, then it sees `stopping`
                s.thread.join(timeout=max(0.1, deadline - self.clock.monotonic()))
        self._release_queued(conn)
        while not self.idle() and self.clock.monotonic() < deadline:
            self._route_fetched(conn)
            self._settle_outcomes(conn)
            self.clock.sleep(0.2)
        for _ in writers:
            self.parsed.put(None)
        for w in writers:  # daemon threads: one still publishing never holds the exit
            w.join(timeout=max(0.1, deadline - self.clock.monotonic()))
        self._settle_outcomes(conn)


def _stop_parsers(pool: ProcessPoolExecutor) -> None:
    """Cancel the parses not started and end the ones running (a long OCR scan would otherwise
    hold the exit past systemd's stop timeout). Their jobs keep their lease, and a worker takes
    them again when it runs out. Python 3.12 has no public call that ends a pool's workers."""
    procs = list((getattr(pool, "_processes", None) or {}).values())  # shutdown sets it to None
    pool.shutdown(wait=False, cancel_futures=True)
    for proc in procs:
        if proc.is_alive():
            proc.terminate()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--writers",
        type=int,
        default=int(os.environ.get(WRITERS_ENV) or 2),
        help=f"writer connections (default 2, or {WRITERS_ENV})",
    )
    parser.add_argument(
        "--sites",
        type=int,
        default=int(os.environ.get(CONCURRENCY_ENV) or MAX_SITES),
        help=f"sites fetched at once (default {MAX_SITES}, or {CONCURRENCY_ENV})",
    )
    parser.add_argument(
        "--parsers", type=int, default=max(1, (os.cpu_count() or 2) - 4), help="parse processes"
    )
    parser.add_argument("--hours", type=float, help="stop after this many hours")
    parser.add_argument("--per-host", type=int, default=text_backfill.PER_HOST)
    args = parser.parse_args(argv)

    from kestrel_ingest.db import connect
    from kestrel_ingest.text.worker import _normalizer_url, _store, progress

    url = _normalizer_url()
    # forkserver: the fleet has threads running, and a forked child would copy their locks. No
    # max_tasks_per_child: on Python 3.12 a pool with a backlog can retire every worker without
    # starting another, and the parses waiting on it never finish.
    pool = ProcessPoolExecutor(
        max_workers=args.parsers, mp_context=multiprocessing.get_context("forkserver")
    )
    fleet = Fleet(
        lambda: connect(url),
        _store(),
        parser=pool,
        writers=args.writers,
        per_host=args.per_host,
        max_sites=args.sites,
    )

    # The first TERM (or Ctrl-C) stops claiming and finishes what was fetched, within
    # DRAIN_SECONDS, under systemd's 90-second stop timeout. systemd and `uv run` deliver one
    # stop as two TERMs a moment apart (decision 0274); that second one is ignored. A later one
    # unwinds at once: the run closes as failed and the unfetched jobs go back. A KILL leaves
    # the run to stale_runs, as for any job (run_guard records the run's host and pid).
    first: list[float] = []

    def stop(sig: int, _frame: Any) -> None:
        now = time.monotonic()
        if not first:
            first.append(now)
            fleet.stopping.set()
        elif now - first[0] >= run_guard.DUPLICATE_TERM_SECONDS:
            raise SystemExit(128 + sig)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    finished = threading.Event()
    threading.Thread(
        target=progress,
        args=("text fleet", lambda: {**fleet.counts, "in_flight": fleet.in_flight}, finished),
        daemon=True,
    ).start()
    try:
        counts = fleet.run(hours=args.hours)
    finally:
        finished.set()
        _stop_parsers(pool)
    print(f"text fleet: {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
