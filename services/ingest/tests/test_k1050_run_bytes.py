"""Each run logs the bytes the database sent on its connection (K-1050).

`kestrel_ingest.db.bytes_received` reads the socket's Linux TCP_INFO counter; `Run.finish` stores
the difference since the run started as `db_bytes_received` in the run's counts. A connection with
no TCP socket, or one replaced during the run, leaves the count out.
"""

from __future__ import annotations

import os
import socket
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.db import bytes_received, connect
from kestrel_ingest.pipeline import runs
from wa_wslws import conftest as wa_db

pytestmark = pytest.mark.skipif(not hasattr(socket, "TCP_INFO"), reason="Linux TCP_INFO only")


@pytest.fixture
def conn() -> Iterator[Any]:
    host = os.environ.get("KESTREL_DB_HOST", "localhost")
    name = os.environ.get("KESTREL_DB_NAME", "kestrel")
    c = connect(f"postgres://kestrel_normalizer:kestrel_normalizer@{host}:5432/{name}")
    try:
        yield c
    finally:
        c.rollback()
        c.close()


@pytest.fixture
def scratch() -> Iterator[Any]:
    """A connection to a copy of the database: `start_run` and `finish_run` commit."""
    name = f"{wa_db.DB}_t{uuid.uuid4().hex[:8]}"
    wa_db.admin_sql(f'create database "{name}" template "{wa_db.DB}"')
    c = connect(f"postgres://kestrel_normalizer:kestrel_normalizer@{wa_db.HOST}:5432/{name}")
    try:
        yield c
    finally:
        c.close()
        wa_db.scratch_dbs.release(name)


def _rows(conn: Any, sql: str) -> list[Any]:
    cur = conn.cursor()
    cur.execute(sql)
    return list(cur.fetchall())


def _stored(conn: Any, run_id: int) -> dict[str, Any]:
    cur = conn.cursor()
    cur.execute("select counts from ingest.runs where id = %s", (run_id,))
    return dict(cur.fetchone()[0])


def test_a_run_stores_the_bytes_its_connection_received(conn: Any) -> None:
    run = Run(conn, "k1050-test", "live", commit_every=None)
    cur = conn.cursor()
    cur.execute("select repeat('x', 1000000)")
    cur.fetchall()
    run.counts["things"] += 1
    run.finish()
    counts = _stored(conn, run.id)
    assert 1_000_000 <= counts["db_bytes_received"] < 1_100_000
    assert counts["things"] == 1
    assert "db_bytes_received" not in run.counts  # only the stored counts carry it


def test_the_counter_only_grows(conn: Any) -> None:
    first = bytes_received(conn)
    conn.cursor().execute("select 1")
    second = bytes_received(conn)
    assert first is not None and second is not None
    assert first[0] == second[0] and second[1] > first[1]


class _NoSocket:
    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def cursor(self) -> Any:
        return self._conn.cursor()


def test_a_connection_without_a_socket_logs_no_bytes(conn: Any) -> None:
    run = Run(_NoSocket(conn), "k1050-test", "live", commit_every=None)
    run.finish()
    assert "db_bytes_received" not in _stored(conn, run.id)


class _Statements:
    """A connection that records the statements run on it."""

    def __init__(self, conn: Any) -> None:
        self.conn, self.sql = conn, list[str]()
        self._usock = conn._usock

    def cursor(self) -> Any:
        outer, cur = self, self.conn.cursor()

        class Cur:
            def execute(self, sql: str, args: Any = ()) -> None:
                outer.sql.append(sql)
                cur.execute(sql, args)

            def __getattr__(self, name: str) -> Any:
                return getattr(cur, name)

        return Cur()

    def commit(self) -> None:
        self.conn.commit()


def test_a_pipeline_run_stores_its_bytes_without_a_statement(scratch: Any) -> None:
    seen = _Statements(scratch)
    run_id = runs.start_run(seen, "k1050-test", None, "live")
    cur = scratch.cursor()
    cur.execute("select repeat('x', 1000000)")
    cur.fetchall()
    counts = {"things": 1}
    runs.finish_run(seen, run_id, "succeeded", counts, [])
    stored = _stored(scratch, run_id)
    assert 1_000_000 <= stored["db_bytes_received"] < 1_100_000
    assert stored["things"] == 1 and counts == {"things": 1}
    # The insert, then the closing update (sent with the commit, so the cursor may not see it).
    assert [s.split()[0] for s in seen.sql] in (["insert"], ["insert", "update"])
    assert run_id not in runs._received


def test_a_pipeline_run_whose_connection_was_replaced_stores_no_bytes(scratch: Any) -> None:
    run_id = runs.start_run(scratch, "k1050-test", None, "live")
    ((name,),) = _rows(scratch, "select current_database()")
    other = connect(f"postgres://kestrel_normalizer:kestrel_normalizer@{wa_db.HOST}:5432/{name}")
    try:
        runs.finish_run(other, run_id, "succeeded", {}, [])
    finally:
        other.close()
    assert _stored(scratch, run_id) == {}
