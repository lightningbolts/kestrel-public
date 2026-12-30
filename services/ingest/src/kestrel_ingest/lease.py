"""A database connection a long run holds only while it uses it (K-232, decision 0310).

The Supabase session pooler gives the normalizer 15 connections, and on the archbox stand-in
`kc-slot` lets six jobs hold them. A fast adapter's first load reads thousands of bills at one
request a second (Vermont asks for 30), so its connection sat idle for most of a run that took
hours. `LeasedConnection` is a drop-in for the pg8000 connection that:

* **opens on first use** and opens again after a release, so a run that is only fetching
  holds no connection;
* **closes itself during a network wait** (`waiting()`): when a request outlasts `grace`
  seconds and no transaction is open, a timer thread closes the connection. A quick request
  keeps it, so a bill's fetch and its commit do not pay a new connection each. A connection
  to the transaction pooler (`db.on_transaction_pooler`, `KESTREL_POOL_MODE=transaction`) is
  never closed this way: while no transaction is open it holds no server connection, so
  closing it saved nothing and cost a new TCP, TLS and pooler handshake for the next write.
  Nebraska's 3-second Crawl-delay made 95 connects in one run that way (K-287, decision
  0365);
* **stops a run at a checkpoint** (`deadline`): the first commit after the deadline that
  saved a cursor (a write to `ingest.cursors`) raises `OutOfTime`. That commit holds the
  adapter's progress, so nothing is lost and the next start resumes there. A run with no
  checkpoint never stops early. `OutOfTime` is a `BaseException`, so an adapter's
  `except Exception` around one bill cannot swallow it.

Cursors keep working after a release: each `LeasedCursor` makes a new pg8000 cursor on the new
connection when it runs its next statement, and rows already read stay readable.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

_CHECKPOINT = re.compile(r"^\s*(insert\s+into|update)\s+ingest\.cursors\b", re.IGNORECASE)


class OutOfTime(BaseException):  # noqa: N818 - a stop signal, like SystemExit
    """The run passed its deadline at a checkpoint. Its progress is committed. `fast.run_cycle`
    closes the run and raises it again with the run's result attached."""

    def __init__(self, result: Any = None) -> None:
        super().__init__()
        self.result = result


class LeasedCursor:
    """A cursor that follows its `LeasedConnection` across releases."""

    def __init__(self, lease: LeasedConnection) -> None:
        self._lease = lease
        self._cur: Any = None
        self._gen = -1

    def _live(self) -> Any:
        conn = self._lease._open()
        if self._gen != self._lease._gen or self._cur is None:
            self._cur = conn.cursor()
            self._gen = self._lease._gen
        return self._cur

    def execute(self, operation: str, args: Any = (), stream: Any = None) -> Any:
        self._lease._note(operation)
        return self._live().execute(operation, args, stream=stream)

    def executemany(self, operation: str, param_sets: Any) -> Any:
        self._lease._note(operation)
        return self._live().executemany(operation, param_sets)

    def defer(self, operation: str, args: Any = ()) -> None:
        """`db.defer` on the current connection: a write sent with the next statement."""
        from kestrel_ingest.db import defer

        self._lease._note(operation)
        defer(self._live(), operation, args)

    def prefetch(self, operation: str, args: Any = ()) -> None:
        """`db.prefetch` on the current connection: a read a later execute takes."""
        from kestrel_ingest.db import prefetch

        prefetch(self._live(), operation, args)

    def __iter__(self) -> Iterator[Any]:
        return iter(self._cur if self._cur is not None else self._live())

    def __getattr__(self, name: str) -> Any:  # fetchone, fetchall, rowcount, description
        return getattr(self._cur if self._cur is not None else self._live(), name)


class LeasedConnection:
    """See the module docstring. `connect` opens one pg8000 connection."""

    def __init__(
        self,
        connect: Callable[[], Any],
        *,
        grace: float = 2.0,
        clock: Callable[[], float] = time.monotonic,
        keep_on_wait: bool | None = None,
    ) -> None:
        self._connect = connect
        self.grace = grace
        # None: keep the connection across a wait when it is on the transaction pooler (the
        # connection's `transaction_pooled`, set by db.connect). True or False forces it.
        self.keep_on_wait = keep_on_wait
        self.clock = clock
        self.deadline: float | None = None
        self._conn: Any = None
        self._gen = 0
        self._lock = threading.Lock()
        self._checkpoint = False
        self._opened_at = 0.0
        # Measures, for the run's counts and the tests.
        self.connects = 0
        self.releases = 0
        self.held = 0.0  # seconds a connection was open

    # --- the connection --------------------------------------------------------------------

    def _open(self) -> Any:
        with self._lock:
            if self._conn is None:
                self._conn = self._connect()
                self._gen += 1
                self.connects += 1
                self._opened_at = self.clock()
            return self._conn

    @property
    def connected(self) -> bool:
        return self._conn is not None

    @property
    def _in_transaction(self) -> bool:  # read by pipeline.run_guard
        conn = self._conn
        return conn is not None and bool(getattr(conn, "_in_transaction", False))

    @property
    def _sock(self) -> Any:  # read by pipeline.run_guard: None means closed
        conn = self._conn
        return None if conn is None else getattr(conn, "_sock", None)

    def _close(self) -> None:
        conn, self._conn = self._conn, None
        if conn is None:
            return
        self.held += self.clock() - self._opened_at
        try:
            conn.close()
        except Exception:  # noqa: BLE001, S110 - a dead connection is closed already
            pass

    def _keeps(self) -> bool:
        if self.keep_on_wait is not None:
            return self.keep_on_wait
        return getattr(self._conn, "transaction_pooled", False) is True

    def release(self) -> bool:
        """Close the connection when no transaction is open. True when it closed one."""
        with self._lock:
            if self._conn is None or self._in_transaction:
                return False
            self._close()
            self.releases += 1
            return True

    @contextmanager
    def waiting(self) -> Iterator[None]:
        """Around a network call: after `grace` seconds, release the idle connection, unless
        it is on the transaction pooler (module docstring)."""
        if self._conn is None or self._in_transaction or self._keeps():
            yield
            return
        timer = threading.Timer(self.grace, self.release)
        timer.daemon = True
        timer.start()
        try:
            yield
        finally:
            timer.cancel()
            timer.join()

    # --- the pg8000 surface ----------------------------------------------------------------

    def cursor(self) -> LeasedCursor:
        return LeasedCursor(self)

    def _note(self, operation: str) -> None:
        if _CHECKPOINT.match(operation):
            self._checkpoint = True

    def commit(self) -> None:
        if self._conn is not None:
            self._conn.commit()
        checkpoint, self._checkpoint = self._checkpoint, False
        if checkpoint and self.deadline is not None and self.clock() >= self.deadline:
            self.deadline = None  # stop once; the run's closing writes must commit
            raise OutOfTime()

    def rollback(self) -> None:
        self._checkpoint = False
        if self._conn is not None:
            self._conn.rollback()

    def close(self) -> None:
        with self._lock:
            self._close()

    def __getattr__(self, name: str) -> Any:  # autocommit, run, and the like
        return getattr(self._open(), name)
