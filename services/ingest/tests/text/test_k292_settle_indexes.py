"""Settling fetch_text jobs reads the dedupe indexes, never all of ingest.jobs (decision 0371).

`bulk.settle` asked for status in ('pending', 'dead'), and `listings._finish_jobs` added running
jobs, which fits neither partial index, so each read the whole table: the Massachusetts bulk
text runs passed the statement timeout there."""

from __future__ import annotations

import json
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.text import bulk, listings
from wa_wslws.conftest import HOST

from .test_text_jobs import _rows


def _job(conn: Any, version: str, status: str, locked_by: str | None = None) -> int:
    [(job_id,)] = _rows(
        conn,
        "insert into ingest.jobs (kind, payload, dedupe_key, status, locked_by)"
        " values ('fetch_text', %s::jsonb, %s, %s, %s) returning id",
        (json.dumps({"version_id": version}), f"fetch_text:{version}", status, locked_by),
    )
    return int(job_id)


def _analyze(db: str) -> None:
    """ANALYZE as the superuser: the normalizer does not own ingest.jobs, and Postgres skips the
    table for it with only a warning, leaving the planner no statistics to choose an index by."""
    admin = pg8000.dbapi.connect(host=HOST, database=db, user="kestrel", password="kestrel")
    try:
        admin.autocommit = True
        admin.cursor().execute("analyze ingest.jobs")
    finally:
        admin.close()


def _status(conn: Any, job_id: int) -> str:
    [(s,)] = _rows(conn, "select status from ingest.jobs where id = %s", (job_id,))
    return str(s)


class _Plans:
    """Wraps a connection and records the plan of every update on ingest.jobs."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn
        self.plans: list[str] = []

    def cursor(self) -> Any:
        outer = self
        cur = self._conn.cursor()

        class _Cur:
            def execute(self, sql: str, args: Any = ()) -> Any:
                if sql.lstrip().lower().startswith("update ingest.jobs"):
                    cur.execute("set local enable_seqscan = off")
                    cur.execute("explain " + sql, args)
                    outer.plans.append("\n".join(r[0] for r in cur.fetchall()))
                return cur.execute(sql, args)

            def __getattr__(self, name: str) -> Any:
                return getattr(cur, name)

        return _Cur()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


@pytest.mark.parametrize("fn", ["settle", "finish"])
def test_settling_uses_the_dedupe_indexes(conn: Any, scratch_db: str, fn: str) -> None:
    pending = _job(conn, "a", "pending")
    dead = _job(conn, "b", "dead")
    mine = _job(conn, "c", "running", "me")
    theirs = _job(conn, "d", "running", "other")
    # A realistic queue: many other pending text jobs. On four rows every index costs the same,
    # and the planner may take jobs_kind_claim, which reads every pending job of the kind.
    conn.cursor().execute(
        "insert into ingest.jobs (kind, payload, dedupe_key, status)"
        " select 'fetch_text', '{}'::jsonb, 'fetch_text:other-' || g, 'pending'"
        " from generate_series(1, 2000) g"
    )
    conn.commit()
    _analyze(scratch_db)
    wrapped = _Plans(conn)
    if fn == "settle":
        n = bulk.settle(wrapped, ["a", "b", "c", "d"], "note")
        assert n == 2
        assert _status(conn, mine) == "running"
    else:
        n = listings._finish_jobs(wrapped, ["a", "b", "c", "d"], "me")
        assert n == 3
        assert _status(conn, mine) == "done"
    assert _status(conn, pending) == "done" and _status(conn, dead) == "done"
    assert _status(conn, theirs) == "running"
    assert wrapped.plans
    for plan in wrapped.plans:
        assert "Seq Scan" not in plan, plan
        assert "jobs_open_dedupe" in plan or "jobs_dead_dedupe" in plan, plan
