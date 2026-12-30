"""Mark runs left 'running' by a process that is gone as failed (decision 0110).

    python -m kestrel_ingest.pipeline.stale_runs --hours 6 [--id 993 ...] [--unowned]
        [--host-down Kestrel-1 ...] [--apply]

A run is stale when it is still 'running' more than --hours after it started and its process
is gone. A run records its host and process id (ingest.runs.host, pid; `run_guard`): on this
host, the process is gone when no process has that id, or the one that has it started after
the run did. A run owned by another host is left alone; run the command there. A run with no
recorded owner (written before the owner columns, or by a writer that does not record one)
is marked only with --unowned, after a person has checked that nothing still loads it, and
only when it stored no raw payload in the last --hours. A run owned by a host that is gone
for good (a deleted or disabled server) is marked only with --host-down NAME, which a person
passes after checking that the host runs nothing; its runs need no raw-payload check, because
the host cannot write.

Without --apply it only lists. It writes nothing but the runs' status, finished_at, and a note
in errors: no event, and no change to any row the run wrote.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from kestrel_ingest.pipeline.run_guard import CLOSE, host, note

_CANDIDATES = (
    "select r.id, r.adapter, r.jurisdiction_id, r.started_at, r.host, r.pid"
    " from ingest.runs r where r.status = 'running'"
    " and r.started_at < now() - %s::float8 * interval '1 hour' order by r.id"
)


@dataclass(frozen=True)
class Candidate:
    id: int
    adapter: str
    jurisdiction_id: str | None
    started_at: datetime
    host: str | None
    pid: int | None


def process_start(pid: int) -> float | None:
    """When a process started, in seconds since the epoch, from /proc; None when unknown."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            fields = f.read().rsplit(")", 1)[1].split()
        ticks = int(fields[19])  # field 22, starttime, counted after the command name
        with open("/proc/stat") as f:
            boot = next(int(line.split()[1]) for line in f if line.startswith("btime "))
        return boot + ticks / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError, StopIteration):
        return None


def process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # another user's process: it exists
        return True
    return True


def owner_gone(c: Candidate, here: str, hosts_down: frozenset[str] = frozenset()) -> bool | None:
    """True when the run's recorded process is gone, False when it lives, None when this
    host cannot tell (no owner recorded, or another host's that is not named as down)."""
    if c.host is not None and c.host != here and c.host in hosts_down:
        return True
    if c.host is None or c.pid is None or c.host != here:
        return None
    if not process_alive(c.pid):
        return True
    started = process_start(c.pid)
    # A process that started after the run is another one with a reused id.
    return started is not None and started > c.started_at.timestamp() + 1


def stale(
    conn: Any,
    hours: float,
    ids: list[int] | None,
    unowned: bool,
    here: str | None = None,
    hosts_down: frozenset[str] = frozenset(),
) -> tuple[list[Candidate], list[Candidate]]:
    """(runs to mark failed, runs left alone because this host cannot tell)."""
    here = here or host()
    if here in hosts_down:
        raise ValueError(f"--host-down names this host ({here}), which is running")
    cur = conn.cursor()
    cur.execute(_CANDIDATES, (hours,))
    rows = [Candidate(*r) for r in cur.fetchall()]
    if ids is not None:
        rows = [c for c in rows if c.id in ids]
    marked, unknown = [], []
    cutoff = time.time() - hours * 3600
    for c in rows:
        gone = owner_gone(c, here, hosts_down)
        if gone is None and c.host is None and unowned:
            last = last_raw_at(conn, c.id)
            gone = True if last is None or last.timestamp() < cutoff else None
        if gone:
            marked.append(c)
        elif gone is None:
            unknown.append(c)
    return marked, unknown


def last_raw_at(conn: Any, run_id: int) -> datetime | None:
    """When the run last stored a raw payload (a scan: raw_objects has no run_id index, so it
    is read only for the runs --unowned asks about)."""
    cur = conn.cursor()
    cur.execute("select max(fetched_at) from ingest.raw_objects where run_id = %s", (run_id,))
    found = cur.fetchone()[0]
    return found  # type: ignore[no-any-return]


def mark_failed(conn: Any, runs: list[Candidate]) -> int:
    """Close these runs as failed with a note, if still running. The caller commits."""
    if not runs:
        return 0
    cur = conn.cursor()
    cur.execute(
        CLOSE,
        (note("closed by stale_runs: the run's process is gone"), [c.id for c in runs]),
    )
    return int(cur.rowcount or 0)


def main(argv: list[str] | None = None) -> int:
    from kestrel_ingest.backfill.db import connect

    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.pipeline.stale_runs")
    parser.add_argument("--hours", type=float, required=True, help="running at least this long")
    parser.add_argument("--id", type=int, action="append", help="only these runs")
    parser.add_argument(
        "--unowned",
        action="store_true",
        help="also mark runs with no recorded process, once checked by hand",
    )
    parser.add_argument(
        "--host-down",
        action="append",
        default=[],
        metavar="HOST",
        help="a host that is gone for good, once checked by hand: its runs count as ended",
    )
    parser.add_argument("--apply", action="store_true", help="write; otherwise only list")
    args = parser.parse_args(argv)
    if args.hours <= 0:
        parser.error("--hours must be more than 0")
    conn = connect()
    try:
        try:
            marked, unknown = stale(
                conn, args.hours, args.id, args.unowned, hosts_down=frozenset(args.host_down)
            )
        except ValueError as err:
            parser.error(str(err))
        ids = " ".join(str(c.id) for c in marked) or "none"
        if args.apply:
            done = mark_failed(conn, marked)
            conn.commit()
            print(f"stale runs: {done} marked failed ({ids})")
        else:
            print(f"stale runs: {len(marked)} to mark failed ({ids}); --apply writes")
        if unknown:
            left = " ".join(f"{c.id}@{c.host or 'unowned'}" for c in unknown)
            print(f"stale runs: left alone, process not checkable here: {left}")
    finally:
        conn.rollback()
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
