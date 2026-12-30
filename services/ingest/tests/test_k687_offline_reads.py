"""K-687: offline reads share the loader's connection safely between host threads.

On 2026-12-09 the Wisconsin load (run 170303) failed 60 chapters with "attempting to use
unexecuted cursor" and "'NoneType' object has no attribute 'append'": K-678 gave fast hosts three
fetch threads, and in load-only mode each read its stored payload through the one connection
with no lock. No database: the connection is a stand-in that fails on overlapping use.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from kestrel_ingest.statutes import __main__ as cli
from kestrel_ingest.statutes.states import FetchUnit


class _Cursor:
    def __init__(self, conn: _Conn) -> None:
        self.conn = conn
        self.url = ""

    def execute(self, sql: str, params: tuple[Any, ...]) -> None:
        if not self.conn.busy.acquire(blocking=False):
            raise RuntimeError("two threads on one connection")
        try:
            time.sleep(0.01)
            self.url = params[0]
        finally:
            self.conn.busy.release()

    def fetchone(self) -> tuple[int, bytes, str]:
        return (1, b"\x00" * 32, f"key/{self.url}")


class _Conn:
    def __init__(self) -> None:
        self.busy = threading.Lock()

    def cursor(self) -> _Cursor:
        return _Cursor(self)

    def commit(self) -> None:
        pass


class _Store:
    def exists(self, key: str) -> bool:
        return True

    def get(self, key: str) -> bytes:
        time.sleep(0.01)  # outside the lock: reads overlap
        return key.encode()


class _Run:
    def __init__(self) -> None:
        self.errors: list[tuple[str, str]] = []
        self.counts: dict[str, int] = {"reused": 0}

    def error(self, where: str, message: str) -> None:
        self.errors.append((where, message))


def test_offline_reads_from_many_threads_share_one_connection() -> None:
    run = _Run()
    loader = cli.StatuteLoader(_Conn(), _Store(), run, "wi-stats", None)  # type: ignore[arg-type]
    units = [FetchUnit(url=f"https://example.gov/ch{n}.pdf", kind="chapter") for n in range(24)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        raws = list(pool.map(loader.fetch_unit, units))
    assert run.errors == []
    assert [raw.payload for raw in raws if raw] == [f"key/{u.url}".encode() for u in units]
