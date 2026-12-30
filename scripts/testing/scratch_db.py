"""Scratch databases for the Python tests: made per test, dropped as soon as their owner is done.

A fixture hands its new database to `release()` right after creating it. The root conftest knows
which fixture (or test) was running at that moment, its owner, and calls `finish(owner)` when that
fixture is torn down (or that test ends), which drops the owner's databases on a background thread
(decision 0547). So a run holds only the copies its live fixtures use, not one per test: a full
parallel run used to hold 300 to 400 copies per worker, about 10 GB each, until it ended, and on
2026-12-04 concurrent runs filled the Mac's disk and crashed the local Postgres.

Every DROP DATABASE makes Postgres run a full checkpoint and wait for it. That is why the drops run
on one background thread, in batches of whatever has queued: tests never wait for them, and
concurrent drops share one checkpoint. `KESTREL_SCRATCH_DROP=end` keeps every drop for
`drop_released()` at the end of the run instead, which CI uses, since the archbox runs six CI jobs
and the lab harness against one cluster and was tuned for that (decision 0089). Anything released
with no owner (at import time, or in a finalizer), or whose background drop failed, is dropped
by `drop_released()` too.

A run that is killed never reaches the end (decision 0271). So `release()` also writes the name
to a ledger file for this process, and the root conftest calls `drop_orphans()` when pytest
starts: it drops the databases in every ledger whose process has exited. `make clean-test-dbs`
does the same and also drops leftovers by name (`SCRATCH_NAME`). In CI, the run's KESTREL_DB_NAME
prefix lets the "Drop this run's databases" step remove them as well.

Parallel runs (pytest-xdist, decision 0501): `create database ... template X` fails while anyone
is connected to X, and many tests connect to the migrated base (KESTREL_DB_NAME) itself. So each
xdist worker first copies the base to its own (`<base>_xw<8 hex>`, `create_worker_base()`) and
points KESTREL_DB_NAME at it; that worker's scratch copies, and the fixed names some tests derive
from the base (`<base>_k352_test`), all live under it. The worker base goes in the worker's ledger
like any scratch copy, and `drop_worker_bases()` drops it and everything named after it when the
worker ends. Only the controller runs `drop_orphans()`, so a worker never drops a sibling's
databases: a ledger is only read once its process has exited.
"""

from __future__ import annotations

import hashlib
import os
import queue
import random
import re
import socket
import sys
import threading
import time
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pg8000.dbapi

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")

# The names the tests give scratch copies: <base>_<tag><hex>, with exactly the number of hex digits
# each tag's test uses. A named dev database (kestrel, kestrel_k175, kestrel_k49_bench, or one named
# after a short commit hash such as kestrel_c4ee20bf) never ends that way.
# scripts/checks/tests/test_scratch_db.py fails on a test that makes a name this does not match.
WORKER_TAG = "xw"
SCRATCH_TAGS = {
    **dict.fromkeys(
        (
            "t",
            "r",
            "h",
            "c",
            "z",
            "dm",
            "dash",
            "mem",
            "special",
            "k173",
            "k175",
            "bt",
            "wk",
            "law",
            "vp",
        ),
        8,
    ),
    "k175b": 6,
    WORKER_TAG: 8,
}
SCRATCH_NAME = re.compile(
    "^.+_(?:" + "|".join(f"{tag}[0-9a-f]{{{n}}}" for tag, n in SCRATCH_TAGS.items()) + ")$"
)
# An xdist worker's base (<base>_xw<8 hex>). Whatever is named after one (<base>_xw1a2b3c4d_...:
# its scratch copies, and the fixed names tests derive from KESTREL_DB_NAME such as
# <base>_xw1a2b3c4d_k352_test) is dropped with it.
WORKER_BASE = re.compile(f"^.+_{WORKER_TAG}[0-9a-f]{{8}}$")

_released: list[str] = []  # released and not dropped yet
_bases: list[str] = []
_owners: list[object] = []  # the fixtures and tests running now, innermost last
_owned: dict[object, list[str]] = {}
_lock = threading.Lock()
_queue: queue.Queue[list[str] | None] = queue.Queue()
_dropper: threading.Thread | None = None


def ledger_dir() -> Path:
    """Shared by every checkout and session on this machine, since they share one cluster."""
    env = os.environ.get("KESTREL_SCRATCH_LEDGER_DIR")
    return Path(env) if env else Path.home() / ".cache" / "kestrel" / "scratch-dbs"


def _ledger_path(pid: int) -> Path:
    # The host name keeps a CI container from reading another container's process ids.
    return ledger_dir() / f"{socket.gethostname()}-{pid}.txt"


def _record(name: str) -> None:
    try:
        path = _ledger_path(os.getpid())
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as f:
            f.write(f"{HOST}\t{name}\n")
    except OSError:
        pass  # The ledger only helps a later run clean up; the drop at the end does not need it.


def at_end() -> bool:
    """KESTREL_SCRATCH_DROP=end: keep every drop for the end of the run (CI)."""
    return os.environ.get("KESTREL_SCRATCH_DROP") == "end"


def release(name: str) -> None:
    """Drop this scratch database once the fixture or test that made it is done, not now."""
    with _lock:
        if name in _released:
            return
        _released.append(name)
        if _owners and not at_end():
            _owned.setdefault(_owners[-1], []).append(name)
    _record(name)


def released() -> list[str]:
    with _lock:
        return list(_released)


def push_owner(owner: object) -> None:
    """A fixture's setup or a test's body starts: what it releases is dropped when it is done."""
    _owners.append(owner)


def pop_owner(owner: object) -> None:
    for i in range(len(_owners) - 1, -1, -1):
        if _owners[i] is owner:
            del _owners[i]
            return


def finish(owner: object) -> None:
    """The owner is torn down: drop its databases soon, on the background thread."""
    with _lock:
        names = _owned.pop(owner, [])
    if names:
        _drop_soon(names)


def _drop_soon(names: list[str]) -> None:
    global _dropper
    if _dropper is None or not _dropper.is_alive():
        _dropper = threading.Thread(target=_drop_loop, name="scratch-db-dropper", daemon=True)
        _dropper.start()
    _queue.put(names)


def _drop_loop() -> None:
    """Drop whatever has queued, all at once, until told to stop. A failed name stays released."""
    stop = False
    while not stop:
        batch: list[str] = []
        item = _queue.get()
        while True:
            if item is None:
                stop = True
            else:
                batch += item
            try:
                item = _queue.get_nowait()
            except queue.Empty:
                break
        if batch:
            # The whole batch at once: drops that wait together share one checkpoint (a lone drop
            # took 3 s, two together 0.35 s). Six connections per worker keep eight workers and
            # their tests under max_connections (100).
            failed = set(_drop_all(batch, threads=6))
            with _lock:
                _released[:] = [n for n in _released if n not in set(batch) - failed]


def wait_for_drops() -> None:
    """Let the background drops finish. The next `finish()` starts a new thread."""
    global _dropper
    if _dropper is not None and _dropper.is_alive():
        _queue.put(None)
        _dropper.join()
    _dropper = None


def _connect() -> pg8000.dbapi.Connection:
    # Local development passwords: docs/decisions/0001-k01-local-database.md
    return pg8000.dbapi.connect(host=HOST, database="postgres", user="kestrel", password="kestrel")


def _in_use(name: str) -> bool:
    """The database this process runs on (KESTREL_DB_NAME), or one it was copied from."""
    own = os.environ.get("KESTREL_DB_NAME", "kestrel")
    return own == name or own.startswith(f"{name}_")


def _drop(name: str, force: bool = True) -> None:
    conn = _connect()
    try:
        conn.autocommit = True
        conn.cursor().execute(
            f'drop database if exists "{name}"' + (" with (force)" if force else "")
        )
    finally:
        conn.close()


def _drop_all(names: Iterable[str], force: bool = True, threads: int | None = None) -> list[str]:
    """Drop them at once, so their checkpoints coincide. Returns the names not dropped."""
    names = list(names)
    if not names:
        return []

    def one(name: str) -> str | None:
        try:
            _drop(name, force)
            return None
        except (pg8000.dbapi.Error, OSError):
            return name

    # Every drop opens a connection. Eight xdist workers ending together at 16 each would pass
    # Postgres's max_connections (100), so a worker uses a few, and retries what failed.
    if threads is None:
        threads = 3 if os.environ.get("PYTEST_XDIST_WORKER") else 16
    with ThreadPoolExecutor(max_workers=min(threads, len(names))) as pool:
        failed = [n for n in pool.map(one, names) if n is not None]
        for _ in range(2 if force else 0):
            if not failed:
                break
            time.sleep(0.5)
            failed = [n for n in pool.map(one, failed) if n is not None]
    return failed


def worker_base(base: str, run_id: str, worker_id: str) -> str:
    """The name of one xdist worker's own copy of the base database, unique to the run."""
    digest = hashlib.sha256(f"{run_id}:{worker_id}".encode()).hexdigest()[:8]
    return f"{base}_{WORKER_TAG}{digest}"


def create_worker_base(base: str, name: str, wait: float = 120.0) -> None:
    """Copy the base database to this worker's own, and drop it when the worker ends.

    The copy fails while anyone is connected to the base (SQLSTATE 55006), for example another
    `make test` step on the same database, so it retries for up to `wait` seconds.
    """
    _bases.append(name)
    _record(name)  # before the copy, so a run killed during it still drops it
    deadline = time.monotonic() + wait
    while True:
        conn = _connect()
        try:
            conn.autocommit = True
            conn.cursor().execute(f'create database "{name}" template "{base}"')
            return
        except pg8000.dbapi.DatabaseError as e:
            if "55006" not in str(e) or time.monotonic() > deadline:
                raise
        finally:
            conn.close()
        time.sleep(0.2 + random.random())


def _children(name: str) -> list[str]:
    """The databases named after a worker base: its scratch copies and derived fixed names."""
    conn = _connect()
    try:
        cur = conn.cursor()
        cur.execute(
            "select datname from pg_database where starts_with(datname, %s) and not datistemplate",
            (f"{name}_",),
        )
        return [r[0] for r in cur.fetchall()]
    finally:
        conn.close()


def drop_worker_bases() -> None:
    """Drop this worker's base and every database named after it, then forget the ledger."""
    names = list(_bases)
    _bases.clear()
    failed: list[str] = []
    for name in names:
        try:
            children = _children(name)
        except (pg8000.dbapi.Error, OSError):
            failed.append(name)
            continue
        failed += _drop_all(children)
        failed += _drop_all([name])
    if not failed:
        _ledger_path(os.getpid()).unlink(missing_ok=True)
    else:
        print(
            f"\nwarning: {len(failed)} worker databases were not dropped; the next pytest run"
            " or `make clean-test-dbs` drops them",
            file=sys.stderr,
        )


def drop_released() -> None:
    """Drop every released scratch database still there at once, then forget this run's ledger.

    A database that cannot be dropped (the server restarting, say) stays in the ledger, so the
    next run drops it. A warning says so instead of an error that would hide pytest's summary.
    """
    wait_for_drops()
    with _lock:
        names = list(_released)
        _released.clear()
        _owned.clear()
    failed = _drop_all(names)
    if not failed:
        path = _ledger_path(os.getpid())
        if _bases:  # a worker's base is dropped later, by drop_worker_bases()
            try:
                path.write_text("".join(f"{HOST}\t{name}\n" for name in _bases))
            except OSError:
                pass
        else:
            path.unlink(missing_ok=True)
    else:
        print(
            f"\nwarning: {len(failed)} scratch databases were not dropped; the next pytest run"
            " or `make clean-test-dbs` drops them",
            file=sys.stderr,
        )


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def drop_orphans(prefix: str = "") -> list[str]:
    """Drop the databases released by runs on this machine that exited without dropping them.

    Only names starting with `prefix`. No force: a database someone has opened since survives, and
    a name not dropped stays in its ledger for next time.
    """
    try:
        files = sorted(ledger_dir().glob(f"{socket.gethostname()}-*.txt"))
    except OSError:
        return []
    dropped: list[str] = []
    for path in files:
        try:
            pid = int(path.stem.rsplit("-", 1)[1])
        except ValueError:
            continue
        if pid == os.getpid() or _alive(pid):
            continue
        try:
            lines = [line for line in path.read_text().splitlines() if line]
        except OSError:
            continue
        mine = {
            n
            for h, _, n in (line.partition("\t") for line in lines)
            # Only names shaped like scratch copies, so a damaged ledger cannot name a dev database.
            if h == HOST and n.startswith(prefix) and SCRATCH_NAME.match(n) and not _in_use(n)
        }
        # A dead worker's base goes last, after the databases named after it.
        for base in sorted(n for n in mine if WORKER_BASE.match(n)):
            try:
                children = _children(base)
            except (pg8000.dbapi.Error, OSError):
                continue
            failed_children = set(_drop_all(children, force=False))
            dropped += sorted(set(children) - failed_children)
        failed = set(_drop_all(sorted(mine), force=False))
        gone = mine - failed
        dropped += sorted(gone)
        keep = [line for line in lines if line.partition("\t")[2] not in gone]
        # Drop a ledger once nothing in it is left to drop: other hosts' or unshaped names, and
        # the database this run works in, are never dropped by it, so they do not keep it alive.
        if not any(
            h == HOST and SCRATCH_NAME.match(n) and not _in_use(n)
            for h, _, n in (line.partition("\t") for line in keep)
        ):
            path.unlink(missing_ok=True)
        else:
            path.write_text("".join(f"{line}\n" for line in keep))
    return sorted(set(dropped))


def leftovers(prefix: str = "") -> list[str]:
    """Scratch-shaped databases nobody is connected to. Never a template or a named database."""
    conn = _connect()
    try:
        cur = conn.cursor()
        cur.execute(
            "select datname from pg_database d where not datistemplate"
            " and starts_with(datname, %s) and datname <> %s"
            " and not exists (select 1 from pg_stat_activity a where a.datid = d.oid)"
            " order by datname",
            (prefix, os.environ.get("KESTREL_DB_NAME", "kestrel")),
        )
        names = [r[0] for r in cur.fetchall()]
    finally:
        conn.close()
    # A running worker is not always connected to its base, so a live ledger's names are kept.
    live = _live_names()
    bases = [n for n in names if WORKER_BASE.match(n) and n not in live]
    return [
        n
        for n in names
        if not _in_use(n)
        and n not in live
        and not any(n.startswith(f"{b}_") for b in live if WORKER_BASE.match(b))
        and (SCRATCH_NAME.match(n) or any(n.startswith(f"{b}_") for b in bases))
    ]


def _live_names() -> set[str]:
    """The names in the ledgers of processes on this host that are still running."""
    names: set[str] = set()
    try:
        files = list(ledger_dir().glob(f"{socket.gethostname()}-*.txt"))
    except OSError:
        return names
    for path in files:
        try:
            pid = int(path.stem.rsplit("-", 1)[1])
            if pid == os.getpid() or _alive(pid):
                names.update(
                    line.partition("\t")[2] for line in path.read_text().splitlines() if line
                )
        except (ValueError, OSError):
            continue
    return names


def drop_leftovers(prefix: str = "") -> tuple[list[str], list[str]]:
    """Drop `leftovers()` without force, so a database someone connects to meanwhile survives.

    Returns (dropped, skipped).
    """
    names = leftovers(prefix)
    skipped = _drop_all(names, force=False)
    return [n for n in names if n not in skipped], skipped
