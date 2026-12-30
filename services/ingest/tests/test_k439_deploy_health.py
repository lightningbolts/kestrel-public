"""K-439 (decision 0497): the health check watches the worker server's deployed commit.

The worker's update records each check in ingest.runs (adapter worker-deploy); the health check
opens one page-only incident when the record says the host has been behind the newest deployable
main for over an hour, or when no check has been recorded for an hour. Runs against a scratch
copy of the migrated database, as the K-13 tests do.
"""

from __future__ import annotations

import json
import os
import subprocess
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest import deploy_target
from kestrel_ingest.health.check import run_check
from test_k13_health import add_run
from test_k901_health_alerts import Fake

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
DB = os.environ.get("KESTREL_DB_NAME", "kestrel")
NOW = datetime(2026, 12, 3, 18, 0, tzinfo=UTC)
SHA = "a" * 40


def admin(database: str, sql: str, params: tuple[Any, ...] = ()) -> None:
    conn = pg8000.dbapi.connect(host=HOST, database=database, user="kestrel", password="kestrel")
    try:
        conn.autocommit = True
        conn.cursor().execute(sql, params)
    finally:
        conn.close()


@pytest.fixture
def db() -> Iterator[str]:
    name = f"{DB}_h{uuid.uuid4().hex[:8]}"
    admin("postgres", f'create database "{name}" template "{DB}"')
    try:
        yield name
    finally:
        scratch_dbs.release(name)


@pytest.fixture
def conn(db: str) -> Iterator[Any]:
    # Only the worker-deploy rule matters here: drop the seeded targets.
    admin(db, "delete from ingest.freshness_targets")
    c = pg8000.dbapi.connect(
        host=HOST, database=db, user="kestrel_ingest", password="kestrel_ingest"
    )
    try:
        yield c
    finally:
        c.close()


def add_check(
    db: str, at: datetime, behind_since: datetime | None, status: str = "succeeded"
) -> None:
    counts = {"target": SHA, "behind_since": behind_since.isoformat() if behind_since else None}
    admin(
        db,
        "insert into ingest.runs (adapter, kind, status, started_at, finished_at, counts,"
        " code_version, host) values ('worker-deploy', 'live', %s, %s, %s, %s::jsonb, %s,"
        " 'kestrel-1')",
        (status, at, at, json.dumps(counts), SHA),
    )


def incidents(conn: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(
        "select reason, detail, closed_at from ingest.health_incidents"
        " where adapter = 'worker-deploy' order by opened_at"
    )
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows


def health_row(conn: Any) -> tuple[Any, ...] | None:
    cur = conn.cursor()
    cur.execute(
        "select status, lag from ingest.adapter_health where adapter = 'worker-deploy'"
        " and jurisdiction_id = ''"
    )
    row = cur.fetchone()
    conn.commit()
    return tuple(row) if row else None


def test_no_record_no_row(conn: Any) -> None:
    run_check(conn, [], NOW)
    assert incidents(conn) == []
    assert health_row(conn) is None


def test_a_current_worker_opens_nothing(db: str, conn: Any) -> None:
    add_check(db, NOW - timedelta(minutes=4), None)
    alerting: list[str] = []
    for i in range(3):
        run_check(conn, [], NOW + timedelta(minutes=5 * i), alerting=alerting)
    assert incidents(conn) == []
    assert alerting == []
    assert health_row(conn) == ("ok", timedelta(0))


def test_behind_under_an_hour_opens_nothing(db: str, conn: Any) -> None:
    add_check(db, NOW - timedelta(minutes=2), NOW - timedelta(minutes=50), status="failed")
    run_check(conn, [], NOW)
    assert incidents(conn) == []


def test_over_an_hour_behind_opens_one_incident(db: str, conn: Any) -> None:
    add_check(db, NOW - timedelta(minutes=3), NOW - timedelta(minutes=90), status="failed")
    add_run(db, "other", None, "succeeded", NOW - timedelta(minutes=3))
    email = Fake("email")
    alerting: list[str] = []
    run_check(conn, [email], NOW, alerting=alerting)
    assert health_row(conn) == ("stale", timedelta(minutes=30))
    run_check(conn, [email], NOW + timedelta(minutes=5))
    rows = incidents(conn)
    assert len(rows) == 1
    reason, detail, closed = rows[0]
    assert reason == "stale" and closed is None
    assert detail["deployed"] == SHA[:12]
    assert detail["label"] == "worker server code (kestrel-1)"
    assert detail["behind_since"] == "2026-12-03 16:30 UTC"
    assert alerting == ["worker-deploy: stale"]
    assert not email.messages
    # The host catches up: the incident closes.
    add_check(db, NOW + timedelta(minutes=8), None)
    run_check(conn, [email], NOW + timedelta(minutes=10))
    assert not email.messages
    rows = incidents(conn)
    assert len(rows) == 1 and rows[0][2] is not None


def test_a_host_that_stops_checking_opens_one_incident(db: str, conn: Any) -> None:
    add_check(db, NOW - timedelta(minutes=70), None)
    run_check(conn, [], NOW)
    rows = incidents(conn)
    assert len(rows) == 1 and rows[0][0] == "stale"
    assert rows[0][1]["behind_since"] == "current"


def test_the_record_and_status_line_read_back(db: str, conn: Any, tmp_path: Path) -> None:
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.test",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.test",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
    }

    def git(*args: str, cwd: Path = tmp_path) -> str:
        return subprocess.run(
            ["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=True
        ).stdout.strip()

    git("init", "--quiet", "--bare", "-b", "main", "origin.git")
    git("clone", "--quiet", "origin.git", "dev")
    dev = tmp_path / "dev"
    git("commit", "--quiet", "--allow-empty", "-m", "one", cwd=dev)
    git("push", "--quiet", "origin", "HEAD:main", cwd=dev)
    old = git("rev-parse", "HEAD", cwd=dev)
    git("clone", "--quiet", "origin.git", "host")
    host = tmp_path / "host"
    git("checkout", "--quiet", "--detach", old, cwd=host)
    git("commit", "--quiet", "--allow-empty", "-m", "two", cwd=dev)
    git("push", "--quiet", "origin", "HEAD:main", cwd=dev)
    new = git("rev-parse", "HEAD", cwd=dev)
    git("fetch", "--quiet", "origin", "main", cwd=host)

    # A failed deploy of `new`: the host stays at `old`, behind since `new` was committed.
    deploy_target.record(conn, host, "failed", new, old, "deploy.sh failed", "kestrel-1", NOW)
    cur = conn.cursor()
    cur.execute(
        "select status, code_version, host, counts, errors from ingest.runs"
        " where adapter = 'worker-deploy'"
    )
    status, commit, recorded_host, counts, errors = cur.fetchone()
    conn.commit()
    assert (status, commit, recorded_host) == ("failed", old, "kestrel-1")
    assert counts["target"] == new and counts["deployed"] is False
    assert counts["behind_since"] is not None
    assert errors == [{"ref": "", "error": "deploy.sh failed"}]
    line = deploy_target.status_line(conn, host)
    assert line.startswith(f"worker kestrel-1: {old[:8]} (failed check 2026-12-03 18:00 UTC")
    assert line.endswith(f"main {new[:7]}") or line.endswith(f"main {new[:8]}")
    assert "behind since" in line
