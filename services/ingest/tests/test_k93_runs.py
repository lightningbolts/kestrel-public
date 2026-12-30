"""K-93: a run never stays 'running' after its process ends (decision 0110).

The signal and exit tests start a child process that opens a run and commits it, and the
runner test's run commits as every run does, so this file works in its own scratch copy of the
migrated database: other tests count the runs in theirs, and under pytest-xdist they copy theirs
from the same worker database after this file has run (decision 0501). Every other test rolls
back.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import textwrap
import time
import uuid
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.db import normalizer_url
from kestrel_ingest.pipeline import run_guard
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import run_adapter
from kestrel_ingest.pipeline.stale_runs import mark_failed, process_start, stale
from wa_wslws.conftest import admin_sql

from scripts.testing import scratch_db

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
DB = os.environ.get("KESTREL_DB_NAME", "kestrel")


@pytest.fixture(scope="module", autouse=True)
def own_database() -> Iterator[None]:
    """This file's committed runs go to a scratch copy, which the child processes use too."""
    global DB
    base = DB
    DB = f"{base}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{DB}" template "{base}"')
    scratch_db.release(DB)
    before = os.environ.get("KESTREL_DB_NAME")
    os.environ["KESTREL_DB_NAME"] = DB
    try:
        yield
    finally:
        if before is None:
            os.environ.pop("KESTREL_DB_NAME", None)
        else:
            os.environ["KESTREL_DB_NAME"] = before
        DB = base


def connect() -> Any:
    return pg8000.dbapi.connect(
        host=HOST, database=DB, user="kestrel_normalizer", password="kestrel_normalizer"
    )


@pytest.fixture
def conn() -> Iterator[Any]:
    c = connect()
    try:
        yield c
    finally:
        c.rollback()
        c.close()


def run_row(conn: Any, run_id: int) -> tuple[Any, ...]:
    cur = conn.cursor()
    cur.execute(
        "select status, finished_at is not null, errors, host, pid from ingest.runs where id = %s",
        (run_id,),
    )
    row = cur.fetchone()
    conn.rollback()
    return tuple(row)


CHILD = textwrap.dedent(
    """
    import os, signal, sys, time
    from kestrel_ingest.backfill.db import connect
    from kestrel_ingest.backfill.runs import Run
    from kestrel_ingest.pipeline import run_guard
    from kestrel_ingest.pipeline.runs import start_run
    mode = sys.argv[1]
    conn = connect()
    if mode.startswith("backfill"):
        run = Run(conn, "k93-test", "live", commit_every=None)
        conn.commit()
        run_id = run.id
    else:
        run_id = start_run(conn, "k93-test", None, "live")
    print(run_id, flush=True)
    term = lambda: os.kill(os.getpid(), signal.SIGTERM)
    if mode == "term":
        time.sleep(60)
    elif mode == "exit":  # the connection dies (a pooler restart), then an error exit
        conn.close()
        raise SystemExit(1)
    elif mode == "locked":  # a TERM while this process holds the run list's lock
        with run_guard._lock:
            term()
            time.sleep(60)
    elif mode == "uncommitted":  # a TERM while the closing update holds the row lock
        conn.cursor().execute(
            "update ingest.runs set status = 'succeeded' where id = %s", (run_id,)
        )
        term()
        time.sleep(60)
    elif mode == "backfill-finished":  # a TERM after finish, before the caller commits
        run.finish()
        term()
        time.sleep(60)
    elif mode == "double-term":  # systemd and `uv run` each send a TERM: the second
        orig = run_guard.close_open  # lands while the run is being closed
        def closing(reason):
            term()
            return orig(reason)
        run_guard.close_open = closing
        term()
        time.sleep(60)
    elif mode == "backfill-committed":
        run.finish()
        conn.commit()
        conn.close()
    """
)


def child(mode: str) -> subprocess.Popen[str]:
    env = {**os.environ, "KESTREL_NORMALIZER_DATABASE_URL": normalizer_url()}
    return subprocess.Popen(
        [sys.executable, "-c", CHILD, mode], stdout=subprocess.PIPE, text=True, env=env
    )


def ended(proc: subprocess.Popen[str], code: int, send_term: bool = False) -> tuple[Any, ...]:
    """The child's run row after the child ends with `code`, within 30 seconds."""
    assert proc.stdout is not None
    run_id = int(proc.stdout.readline())
    if send_term:
        proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=30) == code
    c = connect()
    try:
        return run_row(c, run_id)
    finally:
        c.close()


TERM = 128 + signal.SIGTERM


def test_a_term_signal_closes_the_run_as_failed_and_ends_the_process() -> None:
    proc = child("term")
    status, finished, errors, host, pid = ended(proc, TERM, send_term=True)
    assert (status, finished) == ("failed", True)
    assert "SIGTERM" in errors[-1]["error"]
    assert (host, pid) == (run_guard.host(), proc.pid)


def test_an_exit_after_the_connection_died_closes_the_run_on_a_new_one() -> None:
    status, finished, errors, _, _ = ended(child("exit"), 1)
    assert (status, finished) == ("failed", True)
    assert "exited before the run finished" in errors[-1]["error"]


@pytest.mark.parametrize("mode", ["locked", "uncommitted", "backfill-finished"])
def test_a_term_never_waits_on_a_lock_and_closes_the_run(mode: str) -> None:
    # The run list's lock, the closing update's row lock, or a finish the caller has not
    # committed: the process still ends at once and the run is closed as failed.
    status, finished, errors, _, _ = ended(child(mode), TERM)
    assert (status, finished) == ("failed", True)
    assert "SIGTERM" in errors[-1]["error"]


def test_a_second_term_from_the_same_stop_still_closes_the_run() -> None:
    # systemd sends TERM to every process of a unit and `uv run` forwards its own, so a
    # stopped job gets two at once; the second must not end the process before the close.
    status, finished, errors, _, _ = ended(child("double-term"), TERM)
    assert (status, finished) == ("failed", True)
    assert "SIGTERM" in errors[-1]["error"]


def test_a_committed_finish_stays_as_it_is() -> None:
    status, finished, errors, _, _ = ended(child("backfill-committed"), 0)
    assert (status, finished, errors) == ("succeeded", True, [])


def test_a_finished_run_stays_tracked_until_exit(conn: Any) -> None:
    from kestrel_ingest.backfill.runs import Run

    run = Run(conn, "k93-test", "backfill", commit_every=None)
    assert run.id in run_guard.open_runs()
    assert run_row_in_txn(conn, run.id)[3:] == (run_guard.host(), os.getpid())
    run.finish()
    assert run.id in run_guard.open_runs()  # until the caller's commit is known
    run_guard.untrack(run.id)  # this test rolls back: nothing to close at exit


def run_row_in_txn(conn: Any, run_id: int) -> tuple[Any, ...]:
    cur = conn.cursor()
    cur.execute(
        "select status, finished_at, errors, host, pid from ingest.runs where id = %s", (run_id,)
    )
    return tuple(cur.fetchone())


class Interrupted:
    """An adapter whose listing is interrupted (Ctrl-C, or a SystemExit from a handler)."""

    name = "k93-test"
    jurisdictions: list[str] = []
    raw_sink = None
    skipped: list[str] = []

    def changed_since(self, cursor: Cursor) -> Iterable[RawRef]:
        raise KeyboardInterrupt

    def next_cursor(self) -> Cursor:
        return Cursor()

    def fetch(self, ref: RawRef) -> RawObject:
        raise AssertionError("not reached")

    def parse(self, raw: RawObject) -> list[Any]:
        raise AssertionError("not reached")


def test_the_runner_closes_its_run_when_interrupted(conn: Any, tmp_path: Path) -> None:
    with pytest.raises(KeyboardInterrupt):
        run_adapter(
            conn,
            Interrupted(),
            LocalRawStore(tmp_path),
            kind="live",
            jurisdiction_id="ocd-jurisdiction/country:us/state:wa/government",
            timezone="America/Los_Angeles",
        )
    cur = conn.cursor()
    cur.execute(
        "select id, status from ingest.runs where adapter = 'k93-test' order by id desc limit 1"
    )
    run_id, status = cur.fetchone()
    assert status == "failed"
    assert run_id not in run_guard.open_runs()


def dead_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def add_run(conn: Any, host: str | None, pid: int | None, hours_ago: float) -> int:
    cur = conn.cursor()
    cur.execute(
        "insert into ingest.runs (adapter, kind, code_version, started_at, host, pid)"
        " values ('k93-test', 'backfill', 'test', now() - %s::float8 * interval '1 hour', %s, %s)"
        " returning id",
        (hours_ago, host, pid),
    )
    return int(cur.fetchone()[0])


def test_stale_runs_marks_only_runs_whose_process_is_gone(conn: Any) -> None:
    # A run must start after its process did, or the process is another one with a reused id,
    # so the live run here starts when this test process did, and the stale threshold is half
    # the process's age (an hour where /proc cannot tell its age).
    started = process_start(os.getpid())
    age = time.time() - started if started is not None else 3600.0
    hours = age / 2 / 3600
    here = run_guard.host()
    gone = add_run(conn, here, dead_pid(), 10)
    alive = add_run(conn, here, os.getpid(), age / 3600)
    young = add_run(conn, here, dead_pid(), 0)
    elsewhere = add_run(conn, "another-host", 1, 10)
    unowned = add_run(conn, None, None, 10)
    ids = [gone, alive, young, elsewhere, unowned]

    marked, unknown = stale(conn, hours, ids, unowned=False, here=here)
    assert [c.id for c in marked] == [gone]
    assert sorted(c.id for c in unknown) == sorted([elsewhere, unowned])

    marked, _ = stale(conn, hours, ids, unowned=True, here=here)
    assert [c.id for c in marked] == [gone, unowned]
    assert mark_failed(conn, marked) == 2
    statuses = {r: run_row_in_txn(conn, r)[0] for r in ids}
    assert statuses == {
        gone: "failed",
        alive: "running",
        young: "running",
        elsewhere: "running",
        unowned: "failed",
    }
    assert "stale_runs" in run_row_in_txn(conn, gone)[2][-1]["error"]
    assert mark_failed(conn, marked) == 0  # already closed


def test_stale_runs_marks_a_down_hosts_runs_only_when_named(conn: Any) -> None:
    here = run_guard.host()
    down = add_run(conn, "dead-host", 1, 10)
    young = add_run(conn, "dead-host", 1, 0)
    other = add_run(conn, "another-host", 1, 10)
    ids = [down, young, other]

    marked, unknown = stale(conn, 1, ids, unowned=False, here=here)
    assert marked == [] and sorted(c.id for c in unknown) == sorted([down, other])

    marked, unknown = stale(
        conn, 1, ids, unowned=False, here=here, hosts_down=frozenset({"dead-host"})
    )
    assert [c.id for c in marked] == [down]
    assert [c.id for c in unknown] == [other]

    with pytest.raises(ValueError):
        stale(conn, 1, ids, unowned=False, here=here, hosts_down=frozenset({here}))
