"""Fetch every state code at once and write it through one queue (K-651, decision 0660).

The work is split in three:

* **Fetch, one thread per host.** Each host's units are fetched serially by one thread, and the
  hosts run at the same time. A host with an approved rate above 1 request a second
  (`HOST_RATES`) gets up to `MAX_LANES` threads, so its rate is not capped by its response time;
  the shared pacing still spaces every request to the approved rate (K-678, decision 0677).
  Every fetch still goes through `PoliteClient`, so the per-host
  pacing (1 request/s by default, `HOST_RATES`, robots.txt `Crawl-delay`, shared cross-process
  pacing) is exactly what it was; the speedup is that a slow host does not hold a fast one.
* **Parse off the fetch threads.** A finished payload goes to a parse pool, so parsing one
  article does not stop the next fetch on a host.
* **Write through one queue.** Parsed results are applied by `db_concurrency` writer threads at
  most (default 1), with the batched store upserts. A jurisdiction's rows are written by one
  writer at a time. Production is a Small compute instance with a disk IO burst budget; the
  fetch side may run far ahead of the writes.

Nothing here writes events or deliveries: statutes belong to bills (rule 5, decision 0071).
"""

from __future__ import annotations

import queue
import threading
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

from kestrel_ingest import http
from kestrel_ingest.statutes.states import FetchUnit, StateCode

# The most requests one host has in flight at once. The NY Senate API allows 4 at once per key
# (decision 0327); every other approved host stays at or under that too.
MAX_LANES = 3


def group_by_host(units: Iterable[FetchUnit]) -> dict[str, list[FetchUnit]]:
    """The units in each host's order, with the host as the key."""
    groups: dict[str, list[FetchUnit]] = defaultdict(list)
    for unit in units:
        groups[unit.host].append(unit)
    return dict(groups)


def lanes(host: str, rates: dict[str, float] | None = None) -> int:
    """How many threads may fetch from `host` at once: one, or up to `MAX_LANES` for a host
    with an approved rate above 1 request a second."""
    rate = (http.host_rates() if rates is None else rates).get(host.lower(), 1.0)
    return max(1, min(MAX_LANES, int(rate)))


def fetch_all(
    units: Sequence[FetchUnit],
    fetch_one: Callable[[FetchUnit], Any],
    *,
    hosts_parallel: int = 0,
) -> Iterator[tuple[FetchUnit, Any]]:
    """Yield `(unit, result)` as each host's fetches finish.

    One thread drains each host's units in order, and up to `hosts_parallel` hosts run at once
    (0 or less means every host at once). `fetch_one` does the pacing (through
    `PoliteClient`); this function only keeps the hosts apart. Results are yielded as they
    arrive, so parsing can start before every host is done.
    """
    groups = group_by_host(units)
    if not groups:
        return
    rates = http.host_rates()
    host_queue: queue.Queue[list[FetchUnit]] = queue.Queue()
    count = 0
    for host, items in groups.items():
        n = lanes(host, rates)
        for i in range(n):
            host_queue.put(items[i::n])
            count += 1
    workers = count if hosts_parallel <= 0 else min(hosts_parallel, count)
    results: queue.Queue[tuple[FetchUnit, Any] | None] = queue.Queue()

    def drain() -> None:
        while True:
            try:
                items = host_queue.get_nowait()
            except queue.Empty:
                # This worker's results are all queued before its end marker, so the reader
                # stops only after reading every worker's marker, never before a result.
                results.put(None)
                return
            for unit in items:
                try:
                    results.put((unit, fetch_one(unit)))
                except Exception as err:  # the loader records the error; a host goes on
                    results.put((unit, err))

    threads = [
        threading.Thread(target=drain, name=f"statute-host-{i}", daemon=True)
        for i in range(workers)
    ]
    for thread in threads:
        thread.start()
    try:
        ended = 0
        while ended < workers:
            item = results.get()
            if item is None:
                ended += 1
                continue
            yield item
    finally:
        for thread in threads:
            thread.join()


@dataclass
class CodeLoad:
    """One jurisdiction's run, its connection, and the state the writer accumulates."""

    code: StateCode
    conn: Any
    run: Any
    stamps: dict[str, str | None] = field(default_factory=dict)
    seen: set[str] = field(default_factory=set)
    touched: set[str] = field(default_factory=set)
    complete: bool = True
    nodes: list[tuple[Any, str | None, str, str | None, int]] = field(default_factory=list)
    sections: list[tuple[Any, str, int | None]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    sections_read: int = 0
    sections_blank: int = 0  # no text, and a heading that does not say why (K-1191)


class WriterQueue:
    """One queue of `(key, work)` jobs applied by at most `concurrency` threads.

    Jobs with the same key (a jurisdiction) never run at once. The semaphore is what makes the
    limit exact: at most `concurrency` jurisdictions are inside a write at any instant, even
    while another writer waits on a key already in flight.
    """

    def __init__(self, apply: Callable[[Any], None], concurrency: int = 1) -> None:
        if concurrency < 1:
            raise ValueError("concurrency must be at least 1")
        self.apply = apply
        self.concurrency = concurrency
        self._queue: queue.Queue[tuple[Any, Any] | None] = queue.Queue()
        self._sem = threading.Semaphore(concurrency)
        self._locks: dict[Any, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._threads = [
            threading.Thread(target=self._loop, name=f"statute-writer-{i}", daemon=True)
            for i in range(concurrency)
        ]
        for thread in self._threads:
            thread.start()

    def _key_lock(self, key: Any) -> threading.Lock:
        with self._locks_guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = self._locks[key] = threading.Lock()
            return lock

    def submit(self, key: Any, work: Any) -> None:
        self._queue.put((key, work))

    def _loop(self) -> None:
        while True:
            job = self._queue.get()
            if job is None:
                self._queue.task_done()
                return
            key, work = job
            with self._sem, self._key_lock(key):
                try:
                    self.apply(work)
                finally:
                    self._queue.task_done()

    def close(self, *, cancel: bool = False) -> None:
        for _ in self._threads:
            self._queue.put(None)
        if not cancel:
            self._queue.join()
        for thread in self._threads:
            thread.join()


@dataclass
class StateLoad:
    """The results of loading a set of codes, for the CLI's run counts."""

    counts: dict[str, Any] = field(default_factory=dict)
    errors: dict[str, list[str]] = field(default_factory=dict)


def skipped(unit: FetchUnit, load: CodeLoad) -> bool:
    """A unit whose chapter's stored stamp still matches is not fetched again."""
    return unit.stamp is not None and load.stamps.get(unit.group or "") == unit.stamp
