"""ingest.runs is readable by the web role (health page) and writable only by ingestion roles."""

import os

import pg8000.dbapi
import pytest

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
DB = os.environ.get("KESTREL_DB_NAME", "kestrel")


def connect(role: str) -> pg8000.dbapi.Connection:
    # Local development passwords: docs/decisions/0001-k01-local-database.md
    return pg8000.dbapi.connect(host=HOST, database=DB, user=role, password=role)


def run(role: str, sql: str) -> None:
    conn = connect(role)
    try:
        conn.cursor().execute(sql)
    finally:
        conn.rollback()
        conn.close()


def test_web_role_reads_runs() -> None:
    run("kestrel_web", "select count(*) from ingest.runs")
    run("kestrel_web", "select count(*) from ingest.freshness_targets")


def test_web_role_cannot_write_runs() -> None:
    with pytest.raises(pg8000.dbapi.DatabaseError, match="permission denied"):
        run(
            "kestrel_web",
            "insert into ingest.runs (adapter, kind, code_version) values ('t', 'live', 't')",
        )


def test_web_role_cannot_write_core() -> None:
    with pytest.raises(pg8000.dbapi.DatabaseError, match="permission denied"):
        run("kestrel_web", "delete from core.bills")


def test_ingest_role_writes_runs() -> None:
    run(
        "kestrel_ingest",
        "insert into ingest.runs (adapter, kind, code_version) values ('t', 'live', 't')",
    )
