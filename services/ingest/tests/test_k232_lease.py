"""K-232: a connection held only while a run writes, and the idle pacing connection (decision
0310). No database and no network: the connections here are fakes that count what they do."""

from __future__ import annotations

import time
from typing import Any

import pytest
from kestrel_ingest import http
from kestrel_ingest.lease import LeasedConnection, OutOfTime


class FakeCursor:
    def __init__(self, conn: FakeConn) -> None:
        self.conn = conn
        self.rows: list[tuple[Any, ...]] = []

    def execute(self, sql: str, args: Any = (), stream: Any = None) -> None:
        assert not self.conn.closed, "a statement on a closed connection"
        self.conn._in_transaction = True
        self.conn.statements.append(sql)
        self.rows = [(self.conn.number,)]

    def executemany(self, sql: str, params: Any) -> None:
        self.execute(sql)

    def fetchone(self) -> tuple[Any, ...]:
        return self.rows[0]


class FakeConn:
    opened = 0

    def __init__(self) -> None:
        FakeConn.opened += 1
        self.number = FakeConn.opened
        self.closed = False
        self._in_transaction = False
        self._sock = object()
        self.statements: list[str] = []

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def commit(self) -> None:
        self._in_transaction = False

    def rollback(self) -> None:
        self._in_transaction = False

    def close(self) -> None:
        self.closed = True


def lease(**kw: Any) -> LeasedConnection:
    return LeasedConnection(FakeConn, **kw)


def test_it_opens_on_first_use() -> None:
    held = lease()
    assert not held.connected and held.connects == 0
    held.cursor().execute("select 1")
    assert held.connected and held.connects == 1


def test_a_long_wait_gives_the_connection_back() -> None:
    held = lease(grace=0.05)
    held.cursor().execute("select 1")
    held.commit()
    with held.waiting():
        time.sleep(0.3)  # a polite request that waits on its host
    assert not held.connected and held.releases == 1
    held.cursor().execute("select 1")  # the next statement opens a new one
    assert held.connects == 2


def test_a_quick_request_keeps_it() -> None:
    held = lease(grace=5.0)
    held.cursor().execute("select 1")
    held.commit()
    with held.waiting():
        pass
    assert held.connected and held.releases == 0


def test_an_open_transaction_is_never_released() -> None:
    held = lease(grace=0.05)
    held.cursor().execute("insert into core.bills default values")
    with held.waiting():
        time.sleep(0.3)
    assert held.connected and held._in_transaction and held.releases == 0
    assert not held.release()


def test_a_cursor_follows_the_connection_across_a_release() -> None:
    held = lease()
    cur = held.cursor()
    cur.execute("select 1")
    assert cur.fetchone() == (FakeConn.opened,)
    held.commit()
    held.release()
    cur.execute("select 1")
    assert cur.fetchone() == (FakeConn.opened,) and held.connects == 2


def test_a_deadline_stops_the_run_at_its_saved_cursor_only() -> None:
    now = [0.0]
    held = lease(clock=lambda: now[0])
    held.deadline = 10.0
    now[0] = 11.0
    held.cursor().execute("insert into core.bills default values")
    held.commit()  # past the deadline, but no progress saved: goes on
    held.cursor().execute(
        "insert into ingest.cursors (adapter, jurisdiction_id, cursor) values (%s, %s, %s)"
    )
    with pytest.raises(OutOfTime):
        held.commit()
    assert not held._in_transaction  # the cursor was committed before the stop
    assert held.deadline is None  # once: the run's closing writes commit
    held.cursor().execute("update ingest.cursors set cursor = %s")
    held.commit()


def test_a_rolled_back_cursor_write_is_no_checkpoint() -> None:
    held = lease(clock=lambda: 11.0)
    held.deadline = 10.0
    held.cursor().execute("update ingest.cursors set cursor = %s")
    held.rollback()
    held.commit()


def test_out_of_time_passes_an_adapters_except_exception() -> None:
    with pytest.raises(OutOfTime):
        try:
            raise OutOfTime()
        except Exception:  # what an adapter wraps one bill in
            pytest.fail("OutOfTime must not be an Exception")


def test_an_idle_pacing_connection_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    conn = FakeConn()
    monkeypatch.setattr(http, "_pacing", conn)
    monkeypatch.setattr(http, "_pacing_used", 100.0)
    assert not http._close_idle_pacing(now=100.0 + http.PACING_IDLE_SECONDS - 1)
    assert http._pacing is conn and not conn.closed
    assert http._close_idle_pacing(now=100.0 + http.PACING_IDLE_SECONDS)
    assert http._pacing is None and conn.closed
    assert not http._close_idle_pacing(now=1e9)  # nothing open
