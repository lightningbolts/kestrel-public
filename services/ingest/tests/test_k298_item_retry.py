"""K-298: a person (or any item) that loses a deadlock is tried again, not lost for the run."""

from __future__ import annotations

from collections import Counter
from typing import Any

import pg8000.dbapi
from kestrel_ingest.backfill.runs import ATTEMPTS, Run


class _Cur:
    def __init__(self, log: list[str]) -> None:
        self.log = log

    def execute(self, sql: str, args: Any = None) -> None:
        self.log.append(sql)


class _Conn:
    def __init__(self) -> None:
        self.log: list[str] = []
        self.commits = 0

    def cursor(self) -> _Cur:
        return _Cur(self.log)

    def commit(self) -> None:
        self.commits += 1


def _run() -> tuple[Run, _Conn]:
    run = Run.__new__(Run)  # no ingest.runs row: only attempt() is under test
    conn = _Conn()
    run.conn, run.commit_every, run._items = conn, None, 0
    run.counts, run.errors = Counter(), []
    return run, conn


def _db_error(code: str) -> pg8000.dbapi.DatabaseError:
    return pg8000.dbapi.DatabaseError({"S": "ERROR", "C": code, "M": "deadlock detected"})


def test_a_deadlocked_item_is_tried_again_and_counted_once() -> None:
    run, conn = _run()
    tries: list[int] = []
    waits: list[float] = []

    def work() -> None:
        run.counts["people_updated"] += 1
        tries.append(1)
        if len(tries) < 3:
            raise _db_error("40P01")

    assert run.attempt("person.yml", work, sleep=waits.append) is True
    assert len(tries) == 3 and waits == [1.0, 2.0]
    assert run.counts["people_updated"] == 1 and run.counts["items_retried"] == 2
    assert run.errors == []
    assert conn.log.count("rollback to savepoint item") == 2
    assert conn.log[-1] == "release savepoint item"


def test_a_deadlock_every_time_is_logged_after_the_last_try() -> None:
    run, conn = _run()
    waits: list[float] = []

    def work() -> None:
        run.counts["people_updated"] += 1
        raise _db_error("40P01")

    assert run.attempt("person.yml", work, sleep=waits.append) is False
    assert len(waits) == ATTEMPTS - 1
    assert run.counts["people_updated"] == 0
    assert [e["where"] for e in run.errors] == ["person.yml"]


def test_any_other_error_is_logged_at_once() -> None:
    run, _ = _run()
    waits: list[float] = []

    def work() -> None:
        raise ValueError("bad yaml")

    assert run.attempt("person.yml", work, sleep=waits.append) is False
    assert waits == [] and "bad yaml" in run.errors[0]["message"]
    # A statement timeout is not contention: trying again only adds load.
    run2, _ = _run()
    assert (
        run2.attempt("p", lambda: (_ for _ in ()).throw(_db_error("57014")), sleep=waits.append)
        is False
    )
    assert waits == []
