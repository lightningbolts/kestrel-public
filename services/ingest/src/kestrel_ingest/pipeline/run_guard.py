"""Close a run as failed when its process ends before the run does (decision 0110).

A run row is written 'running' and closed at the end. A process that ends first leaves it
'running' for good, and the web app's source line keeps reading that run. Three ways it ends
first: a TERM signal (k03-stop and systemd send one; Python's default is to die at once, with
no `finally` and no atexit), an exit after the connection died (a full or restarted pooler),
so the closing update fails, and a KILL or a crash, which nothing in the process can catch.

`track` records the run's host and process id on its row (ingest.runs.host, pid) and keeps
it in this process's list until `untrack`. A TERM only raises SystemExit (status 143, as the
default action gave): the signal handler takes no lock and touches no connection, because it
can interrupt this module's own list or a transaction that holds the run's row lock. The
stack then unwinds as for any exit (`finally` blocks run, and `run_adapter` closes its run),
and at exit every run still listed is closed as failed with a note: on the run's own
connection after a rollback, which ends the interrupted transaction and frees its row locks,
else on a new one from KESTREL_NORMALIZER_DATABASE_URL or DATABASE_URL with short lock and
statement timeouts, so a lock can never hold the exit. A second TERM within
DUPLICATE_TERM_SECONDS is the same stop delivered twice (systemd signals every process of
a unit and `uv run` forwards its own) and is ignored; a later one ends the process at once.
A run marked `finished` whose caller has not committed yet is closed too; one whose
finish was committed is left alone (CLOSE only touches a 'running' row). For a KILL,
`kestrel_ingest.pipeline.stale_runs` finds a run whose recorded process is gone.
"""

from __future__ import annotations

import atexit
import json
import os
import signal
import socket
import sys
import threading
import time
from dataclasses import dataclass
from types import FrameType
from typing import Any


@dataclass
class _Tracked:
    conn: Any
    pid: int  # the process that tracked it; a forked child must not close its parent's runs
    finished: bool = False  # its closing update is written; the caller commits it


_runs: dict[int, _Tracked] = {}
_lock = threading.Lock()  # never taken in the signal handler
_installed = False

CLOSE = (
    "update ingest.runs set status = 'failed', finished_at = now(),"
    " errors = errors || %s::jsonb where id = any(%s) and status = 'running'"
)


def host() -> str:
    return os.environ.get("KESTREL_HOST") or socket.gethostname()


def note(reason: str) -> str:
    """The error entry a closed run gets, in the shape the runner's errors use."""
    return json.dumps([{"ref": "", "error": reason}])


def track(conn: Any, run_id: int, commit: bool = False, *, owner: bool = True) -> None:
    """Record this process as the run's owner, and close the run as failed if the process
    ends before `untrack`. With `commit`, the owner columns are committed at once. A database
    without the owner columns yet (code deployed before the migration) only skips them.
    `owner=False` for a run whose insert already wrote them (`runs.start_run`, decision 0365):
    no statement at all."""
    if owner:
        _write_owner(conn, run_id)
        if commit:
            conn.commit()
    with _lock:
        _runs[run_id] = _Tracked(conn, os.getpid())
    _install()


def _write_owner(conn: Any, run_id: int) -> None:
    owner = "update ingest.runs set host = %s, pid = %s where id = %s"
    cur = conn.cursor()
    if getattr(conn, "autocommit", False):
        try:
            cur.execute(owner, (host(), os.getpid(), run_id))
        except Exception:  # noqa: BLE001, S110 - the owner is a hint; the run must go on
            pass
    else:
        cur.execute("savepoint run_guard")
        try:
            cur.execute(owner, (host(), os.getpid(), run_id))
        except Exception:  # noqa: BLE001 - the owner is a hint; the run must go on
            cur.execute("rollback to savepoint run_guard")
        else:
            cur.execute("release savepoint run_guard")


def untrack(run_id: int) -> None:
    """Stop tracking a run whose closing update is committed."""
    with _lock:
        _runs.pop(run_id, None)


def finished(run_id: int) -> None:
    """The run's closing update is written but its caller commits it: keep the run until exit,
    when it is closed as failed only if that commit never happened."""
    with _lock:
        t = _runs.get(run_id)
        if t is not None:
            t.finished = True


def open_runs() -> list[int]:
    """The runs this process tracks and has not closed."""
    me = os.getpid()
    with _lock:
        return sorted(r for r, t in _runs.items() if t.pid == me)


def _is_closed(conn: Any) -> bool:
    return getattr(conn, "_sock", object()) is None


def _in_transaction(conn: Any) -> bool:
    return bool(getattr(conn, "_in_transaction", True))


def close_open(reason: str) -> list[int]:
    """Close every run this process still tracks as failed, unless its finish was committed.
    Returns the run ids it closed or tried to close. Never raises: it runs while the process
    is ending, never inside a signal handler."""
    me = os.getpid()
    with _lock:
        mine = {r: t for r, t in _runs.items() if t.pid == me}
        for r in mine:
            _runs.pop(r, None)
    # A finished run on a live connection with no open transaction was committed.
    mine = {
        r: t
        for r, t in mine.items()
        if not (t.finished and not _is_closed(t.conn) and not _in_transaction(t.conn))
    }
    if not mine:
        return []
    ids = sorted(mine)
    left = set(ids)
    conns = {id(t.conn): t.conn for t in mine.values() if not _is_closed(t.conn)}
    for conn in conns.values():
        try:
            conn.rollback()  # ends an interrupted transaction and frees its row locks
            conn.cursor().execute(CLOSE, (note(reason), ids))
            conn.commit()
            left = set()
            break
        except Exception:  # noqa: BLE001, S112 - the connection may be gone; try the next way
            continue
    if left:
        # A finished run whose connection the caller closed: one quick try, since most were
        # committed and CLOSE leaves those alone.
        retry = any(not mine[r].finished for r in left)
        _close_on_new_connection(sorted(left), reason, attempts=4 if retry else 1)
    return ids


def _close_on_new_connection(ids: list[int], reason: str, attempts: int = 4) -> bool:
    """Close the runs on a connection of its own. False when there is no URL or no connection
    could be made; the stale-run command then finds the runs."""
    url = os.environ.get("KESTREL_NORMALIZER_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        return False
    from kestrel_ingest.db import connect

    for attempt in range(attempts):  # a full pooler frees a session within seconds
        try:
            conn = connect(url)
            try:
                cur = conn.cursor()
                # A lock some other session holds must not hold the exit.
                cur.execute("set local lock_timeout = '5s'")
                cur.execute("set local statement_timeout = '15s'")
                cur.execute(CLOSE, (note(reason), ids))
                conn.commit()
            finally:
                conn.close()
            return True
        except Exception as err:  # noqa: BLE001 - report, retry, and give up quietly
            if attempt == attempts - 1:
                print(f"runs {ids} left running: {type(err).__name__}", file=sys.stderr)
                return False
            time.sleep(1 + 2 * attempt)
    return False


_reason = "process exited before the run finished"
# systemd stops a unit by sending TERM to each of its processes, and `uv run` forwards the
# one it gets, so one stop reaches Python as two TERMs a moment apart. A second TERM within
# this many seconds of the first is that same stop and is ignored, so the run still closes.
DUPLICATE_TERM_SECONDS = 3.0
_first_term: float | None = None


def _on_term(signum: int, _frame: FrameType | None) -> None:
    """Only unwind: no lock and no connection here (see the module docstring)."""
    global _reason, _first_term
    now = time.monotonic()
    if _first_term is not None:
        if now - _first_term < DUPLICATE_TERM_SECONDS:
            return  # the same stop, delivered twice
        signal.signal(signum, signal.SIG_DFL)  # a later TERM ends the process at once
        os.kill(os.getpid(), signum)
        return
    _first_term = now
    _reason = f"process ended by {signal.Signals(signum).name} before the run finished"
    raise SystemExit(128 + signum)


def _at_exit() -> None:
    close_open(_reason)


def _install() -> None:
    """Once per process: the exit hook, and a TERM handler when TERM still has the default
    action and this is the main thread (a handler that something else set is left alone)."""
    global _installed
    if _installed:
        return
    _installed = True
    atexit.register(_at_exit)
    if threading.current_thread() is threading.main_thread():
        if signal.getsignal(signal.SIGTERM) == signal.SIG_DFL:
            signal.signal(signal.SIGTERM, _on_term)
