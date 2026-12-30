"""One lock per lobbying source, shared by its daily run and its 10-minute check (K-1041,
decision 0911), so two runs never read one host at once: LDA.gov allows 15 anonymous requests a
minute, and data.wa.gov asks for one a second.

Each cron line keeps its own flock (one job, one lock). This lock is the source's, held only while
the source is read, never during the rollup that follows. The daily run takes it inside the
module, after slot.sh gave it a slot, so its wait in the catch-up queue never holds the source.

The daily run is never skipped: it waits for the read in progress, however long, and says first
that it is waiting (a second lock file, `.daily`). A check never waits, and gives way: it skips
its start while the source is read, and while a daily run is waiting to read it.
"""

from __future__ import annotations

import fcntl
import os
from collections.abc import Iterator
from contextlib import contextmanager


def path(source: str) -> str:
    return os.path.join(os.environ.get("KESTREL_LOCK_DIR", "/tmp"), f"kestrel-source-{source}.lock")


def _open(name: str) -> int:
    return os.open(name, os.O_CREAT | os.O_RDWR, 0o644)


def _try(fd: int) -> bool:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


@contextmanager
def held(source: str) -> Iterator[bool]:
    """For a check: yields whether it may read the source now. Never waits."""
    turn, fd = _open(path(source) + ".daily"), _open(path(source))
    try:
        # The turn is given back at once, so a daily run that comes now is next in line.
        got = _try(turn) and _try(fd)
        fcntl.flock(turn, fcntl.LOCK_UN)
        yield got
    finally:  # closing a file frees its lock
        os.close(turn)
        os.close(fd)


@contextmanager
def daily(source: str) -> Iterator[None]:
    """For the daily run: holds the source once the read in progress ends. No check starts
    meanwhile."""
    turn, fd = _open(path(source) + ".daily"), _open(path(source))
    try:
        fcntl.flock(turn, fcntl.LOCK_EX)
        if not _try(fd):
            print(f"{source}: waiting for the check that is reading", flush=True)
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)
        os.close(turn)
