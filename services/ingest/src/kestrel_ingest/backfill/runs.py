"""The run log, ingest.runs (spec section 2: every run records start, end, counts, errors)."""

from __future__ import annotations

import json
import os
import subprocess
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from kestrel_ingest.db import bytes_received
from kestrel_ingest.pipeline import run_guard

# A deadlock, a lock timeout or a serialization failure says nothing about the item: another
# writer held its rows at that moment. `Run.attempt` tries the item again after one (K-298).
CONTENDED = frozenset({"40P01", "55P03", "40001"})
ATTEMPTS = 3


def sqlstate(exc: BaseException) -> str | None:
    """The SQLSTATE of a pg8000 database error, or None."""
    arg = exc.args[0] if exc.args else None
    code = arg.get("C") if isinstance(arg, dict) else None
    return code if isinstance(code, str) else None


def code_version() -> str:
    env = os.environ.get("KESTREL_CODE_VERSION")
    if env:
        return env
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True, timeout=5
        )
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


class Run:
    """One ingest.runs row. Counts and errors collect in memory and are written on finish."""

    def __init__(
        self,
        conn: Any,
        adapter: str,
        kind: str,
        jurisdiction_id: str | None = None,
        commit_every: int | None = 200,
    ):
        self.conn = conn
        self.commit_every = commit_every  # None: never commit (tests roll back instead)
        self._items = 0
        self.adapter = adapter
        self.kind = kind
        self.counts: Counter[str] = Counter()
        self.errors: list[dict[str, str]] = []
        self.status = "running"
        cur = conn.cursor()
        cur.execute(
            "insert into ingest.runs (adapter, jurisdiction_id, kind, code_version)"
            " values (%s, %s, %s, %s) returning id",
            (adapter, jurisdiction_id, kind, code_version()),
        )
        self.id: int = cur.fetchone()[0]
        self._received = bytes_received(conn)
        # Closed as failed if the process ends before finish (decision 0110).
        run_guard.track(conn, self.id)

    @property
    def is_backfill(self) -> bool:
        return self.kind == "backfill"

    def error(self, where: str, message: str) -> None:
        self.errors.append({"where": where, "message": message[:500]})

    @contextmanager
    def item(self, where: str) -> Iterator[None]:
        """One unit of work (a bill, a person, a district). A failure rolls back only this
        unit and is logged in the run's errors; the run goes on."""
        cur = self.conn.cursor()
        cur.execute("savepoint item")
        try:
            yield
        except Exception as err:
            cur.execute("rollback to savepoint item")
            self.error(where, f"{type(err).__name__}: {err}")
            return
        cur.execute("release savepoint item")
        self._items += 1
        if self.commit_every and self._items % self.commit_every == 0:
            self.conn.commit()

    def attempt(
        self, where: str, work: Callable[[], None], sleep: Callable[[float], None] = time.sleep
    ) -> bool:
        """`work` as one `item`, tried again after a deadlock, a lock timeout or a serialization
        failure (CONTENDED), up to ATTEMPTS times, 1 and 2 seconds apart. A retry rolls back to
        the item's savepoint and starts from the counts the item began with, so nothing is
        counted twice. Any other error, or the last contended one, is logged as `item` logs it.
        True when the item was written (K-298)."""
        for attempt in range(ATTEMPTS):
            counts = Counter(self.counts)
            cur = self.conn.cursor()
            cur.execute("savepoint item")
            try:
                work()
            except Exception as err:
                cur.execute("rollback to savepoint item")
                self.counts = counts
                if sqlstate(err) in CONTENDED and attempt + 1 < ATTEMPTS:
                    self.counts["items_retried"] += 1
                    sleep(2.0**attempt)
                    continue
                self.error(where, f"{type(err).__name__}: {err}")
                return False
            cur.execute("release savepoint item")
            self._items += 1
            if self.commit_every and self._items % self.commit_every == 0:
                self.conn.commit()
            return True
        raise AssertionError("unreachable")

    def finish(self, status: str | None = None) -> None:
        final = self.status = status or ("partial" if self.errors else "succeeded")
        counts = dict(self.counts)
        # The bytes the database sent on the run's connection, the egress Supabase bills (K-1050).
        # Left out when the connection was replaced during the run or the socket cannot say.
        now = bytes_received(self.conn)
        if now is not None and self._received is not None and now[0] == self._received[0]:
            counts["db_bytes_received"] = now[1] - self._received[1]
        self.conn.cursor().execute(
            "update ingest.runs set status = %s, finished_at = now(), counts = %s::jsonb,"
            " errors = %s::jsonb where id = %s",
            (final, json.dumps(counts), json.dumps(self.errors[:200]), self.id),
        )
        # The caller commits this update: until then a TERM still closes the run (0110).
        run_guard.finished(self.id)
