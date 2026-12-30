"""kestrel_ingest.db.Connection runs each statement in one round trip (decision 0105).

Stock pg8000 1.31 flushes three times for a statement with parameters (Parse, Describe, then
Bind and Execute, each with its own Sync), so it waits on the server three times. The connection
from kestrel_ingest.db.connect sends one Sync. A flush is one round trip here, because the
client waits for the server's answer after each one.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import date
from typing import Any

import pg8000.core
import pg8000.dbapi
import pytest
from kestrel_ingest.backfill import db as backfill_db
from kestrel_ingest.db import Connection, connect, defer, prefetch
from kestrel_ingest.lease import LeasedConnection

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
# Local development password: docs/decisions/0001-k01-local-database.md
URL = f"postgres://kestrel:kestrel@{HOST}:5432/{BASE}"


@pytest.fixture
def flushes(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Counts pg8000's socket flushes: one per wait on the server."""
    count = [0]
    real = pg8000.core._flush

    def counting(sock: Any) -> None:
        count[0] += 1
        real(sock)

    monkeypatch.setattr(pg8000.core, "_flush", counting)
    return count


@pytest.fixture
def conn() -> Iterator[Any]:
    c = connect(URL)
    try:
        yield c
    finally:
        c.close()


def trips(flushes: list[int], run: Any) -> int:
    before = flushes[0]
    run()
    return flushes[0] - before


def test_connect_gives_the_one_trip_connection() -> None:
    c = connect(URL)
    try:
        assert isinstance(c, Connection)
    finally:
        c.close()
    c = backfill_db.connect(URL)
    try:
        assert isinstance(c, Connection)
    finally:
        c.close()


def test_stock_pg8000_takes_three_trips(flushes: list[int]) -> None:
    """Why the subclass exists. If a pg8000 upgrade fixes this, the subclass can go."""
    c = pg8000.dbapi.Connection(host=HOST, database=BASE, user="kestrel", password="kestrel")
    try:
        cur = c.cursor()
        cur.execute("select 1")  # opens the transaction: pg8000's own begin is one more trip
        assert trips(flushes, lambda: cur.execute("select %s::int", (1,))) == 3
        assert trips(flushes, c.commit) == 3
    finally:
        c.close()


def test_a_transaction_costs_one_trip_a_statement(conn: Any, flushes: list[int]) -> None:
    """The begin goes out with the first statement (decision 0364)."""
    cur = conn.cursor()
    assert trips(flushes, lambda: cur.execute("select %s::int", (1,))) == 1  # begin + select
    assert conn._in_transaction
    assert trips(flushes, lambda: cur.execute("select %s::int", (2,))) == 1
    assert trips(flushes, conn.commit) == 1
    assert not conn._in_transaction
    assert trips(flushes, lambda: cur.execute("select 3")) == 1  # a simple query too
    assert list(cur.fetchall()) == [[3]]
    conn.rollback()


# --- deferred writes (decision 0364) ---------------------------------------------------------


def test_a_deferred_write_goes_out_with_the_next_statement(conn: Any, flushes: list[int]) -> None:
    cur = conn.cursor()
    cur.execute("create temporary table d (id int primary key, name text)")
    conn.commit()
    n = trips(
        flushes,
        lambda: (
            defer(cur, "insert into d values (%s, %s)", (1, "one")),
            defer(cur, "insert into d values (%s, %s)", (2, "two")),
        ),
    )
    assert n == 0
    assert conn._in_transaction  # queued: a lease keeps the connection
    assert trips(flushes, lambda: cur.execute("select id, name from d order by id")) == 1
    assert list(cur.fetchall()) == [[1, "one"], [2, "two"]]
    assert trips(flushes, conn.commit) == 1
    cur.execute("select count(*) from d")
    assert cur.fetchone() == [2]
    conn.rollback()


def test_a_deferred_error_is_raised_by_the_next_statement(conn: Any) -> None:
    cur = conn.cursor()
    cur.execute("create temporary table e (id int primary key)")
    conn.commit()
    defer(cur, "insert into e values (%s)", (1,))
    defer(cur, "insert into e values (%s)", (1,))
    with pytest.raises(pg8000.dbapi.DatabaseError) as err:
        cur.execute("select %s::int", (5,))
    assert err.value.args[0]["C"] == "23505"  # the queued error, not the aborted select's
    conn.rollback()
    cur.execute("select count(*) from e")
    assert cur.fetchone() == [0]
    conn.rollback()


def test_a_commit_raises_a_deferred_error_and_commits_nothing(conn: Any) -> None:
    cur = conn.cursor()
    cur.execute("create temporary table f (id int primary key)")
    conn.commit()
    cur.execute("insert into f values (%s)", (1,))
    defer(cur, "insert into f values (%s)", (1,))
    with pytest.raises(pg8000.dbapi.DatabaseError) as err:
        conn.commit()
    assert err.value.args[0]["C"] == "23505"
    conn.rollback()
    cur.execute("select count(*) from f")
    assert cur.fetchone() == [0]
    conn.rollback()


def test_a_rollback_discards_deferred_writes(conn: Any, flushes: list[int]) -> None:
    cur = conn.cursor()
    cur.execute("create temporary table g (id int primary key)")
    conn.commit()
    defer(cur, "insert into g values (%s)", (1,))
    defer(cur, "insert into g values (%s)", (1,))  # an error a rollback swallows
    assert trips(flushes, conn.rollback) == 1
    assert not conn._in_transaction
    cur.execute("select count(*) from g")
    assert cur.fetchone() == [0]
    conn.rollback()


def test_many_deferred_writes_are_sent_in_batches(conn: Any, flushes: list[int]) -> None:
    cur = conn.cursor()
    cur.execute("create temporary table h (id int primary key)")
    conn.commit()
    n = trips(
        flushes,
        lambda: [defer(cur, "insert into h values (%s)", (i,)) for i in range(150)],
    )
    assert n == 150 // Connection.MAX_QUEUED
    cur.execute("select count(*) from h")
    assert cur.fetchone() == [150]
    conn.rollback()


def test_defer_runs_at_once_on_a_stock_connection() -> None:
    c = pg8000.dbapi.Connection(host=HOST, database=BASE, user="kestrel", password="kestrel")
    try:
        cur = c.cursor()
        cur.execute("create temporary table s (id int)")
        defer(cur, "insert into s values (%s)", (1,))
        cur.execute("select count(*) from s")
        assert cur.fetchone() == [1]
    finally:
        c.close()


def test_defer_through_a_lease(flushes: list[int]) -> None:
    lease = LeasedConnection(lambda: connect(URL))
    try:
        cur = lease.cursor()
        cur.execute("create temporary table l (id int)")
        lease.commit()
        defer(cur, "insert into l values (%s)", (1,))
        assert lease._in_transaction
        assert not lease.release()  # a queued write holds the connection
        cur.execute("select count(*) from l")
        assert cur.fetchone() == [1]
        lease.rollback()
    finally:
        lease.close()


def test_a_statement_with_parameters_is_one_trip(conn: Any, flushes: list[int]) -> None:
    cur = conn.cursor()
    cur.execute("select 1")
    n = trips(
        flushes,
        lambda: cur.execute(
            "select %s::int, %s::text, %s::date, %s::text, %s::text[]",
            (7, "Aye", date(2026, 11, 25), None, ["a", "b"]),
        ),
    )
    assert n == 1
    assert list(cur.fetchall()) == [[7, "Aye", date(2026, 11, 25), None, ["a", "b"]]]


def test_commit_and_rollback_are_one_trip_each(conn: Any, flushes: list[int]) -> None:
    cur = conn.cursor()
    cur.execute("select %s::int", (1,))
    assert trips(flushes, conn.commit) == 1
    cur.execute("select %s::int", (1,))
    assert trips(flushes, conn.rollback) == 1


def test_rows_and_row_counts(conn: Any) -> None:
    cur = conn.cursor()
    cur.execute("create temporary table t (id int primary key, name text)")
    cur.execute("insert into t values (%s, %s), (%s, %s)", (1, "one", 2, "two"))
    assert cur.rowcount == 2
    cur.executemany("insert into t values (%s, %s)", [(3, "three"), (4, None)])
    cur.execute("update t set name = %s where id > %s", ("big", 2))
    assert cur.rowcount == 2
    cur.execute("select id, name from t where id = any(%s) order by id", ([1, 3],))
    assert list(cur.fetchall()) == [[1, "one"], [3, "big"]]
    cur.execute("insert into t values (%s, %s) returning id", (5, "five"))
    assert cur.fetchone() == [5]
    cur.execute("select id from t where id = %s", (99,))
    assert list(cur.fetchall()) == []
    conn.rollback()


def test_a_parse_error_is_raised_once_and_the_connection_goes_on(conn: Any) -> None:
    cur = conn.cursor()
    with pytest.raises(pg8000.dbapi.DatabaseError) as err:
        cur.execute("selec %s::int", (1,))
    assert err.value.args[0]["C"] == "42601"
    conn.rollback()
    cur.execute("select %s::int", (2,))
    assert list(cur.fetchall()) == [[2]]


def test_an_error_while_running_is_raised_once_and_the_connection_goes_on(conn: Any) -> None:
    cur = conn.cursor()
    cur.execute("create temporary table u (id int primary key)")
    cur.execute("insert into u values (%s)", (1,))
    with pytest.raises(pg8000.dbapi.DatabaseError) as err:
        cur.execute("insert into u values (%s)", (1,))
    assert err.value.args[0]["C"] == "23505"
    # The transaction is aborted until the rollback, as with stock pg8000.
    with pytest.raises(pg8000.dbapi.DatabaseError) as aborted:
        cur.execute("select %s::int", (3,))
    assert aborted.value.args[0]["C"] == "25P02"
    conn.rollback()
    with pytest.raises(pg8000.dbapi.DatabaseError) as bad:
        cur.execute("select %s::int", ("not a number",))
    assert bad.value.args[0]["C"] == "22P02"
    conn.rollback()
    cur.execute("select %s::int", (4,))
    assert list(cur.fetchall()) == [[4]]


# --- prefetched reads (decision 0364) --------------------------------------------------------


def test_a_prefetched_read_is_answered_by_its_first_flush(conn: Any, flushes: list[int]) -> None:
    cur = conn.cursor()
    cur.execute("create temporary table p (id int primary key)")
    cur.execute("insert into p values (1), (2)")
    conn.commit()
    q = "select id from p where id >= %s order by id"
    assert trips(flushes, lambda: (prefetch(cur, q, (1,)), prefetch(cur, q, (2,)))) == 0
    defer(cur, "insert into p values (%s)", (3,))  # after both reads: they do not see it
    assert trips(flushes, lambda: cur.execute("select count(*) from p")) == 1
    assert cur.fetchone() == [3]
    assert trips(flushes, lambda: cur.execute(q, (2,))) == 0
    assert list(cur.fetchall()) == [[2]]
    assert trips(flushes, lambda: cur.execute(q, (1,))) == 0
    assert list(cur.fetchall()) == [[1], [2]]
    assert trips(flushes, lambda: cur.execute(q, (1,))) == 1  # used once: read again
    assert list(cur.fetchall()) == [[1], [2], [3]]
    conn.rollback()


def test_a_prefetched_read_not_yet_sent_goes_out_when_used(conn: Any, flushes: list[int]) -> None:
    cur = conn.cursor()
    q = "select %s::int + 1"
    prefetch(cur, q, (1,))
    defer(cur, "select %s::int", (9,))
    assert trips(flushes, lambda: cur.execute(q, (1,))) == 1
    assert cur.fetchone() == [2]
    assert not conn._queued()
    conn.rollback()


def test_prefetched_reads_end_with_the_transaction(conn: Any) -> None:
    cur = conn.cursor()
    cur.execute("create temporary table r (id int)")
    conn.commit()
    q = "select count(*) from r where id > %s"
    prefetch(cur, q, (0,))
    cur.execute("insert into r values (%s)", (1,))
    conn.commit()  # the unused answer is dropped
    cur.execute(q, (0,))
    assert cur.fetchone() == [1]
    prefetch(cur, q, (0,))
    conn.rollback()
    cur.execute(q, (0,))
    assert cur.fetchone() == [1]
    conn.rollback()


def test_prefetch_does_nothing_on_a_stock_connection() -> None:
    c = pg8000.dbapi.Connection(host=HOST, database=BASE, user="kestrel", password="kestrel")
    try:
        cur = c.cursor()
        prefetch(cur, "select %s::int", (1,))
        cur.execute("select %s::int", (1,))
        assert cur.fetchone() == [1]
    finally:
        c.close()
