"""The k1050_link_reads migration never makes a page wait for it (K-1050, decision 0917).

Each test puts a scratch database back to how it was before the revision and runs the revision's
SQL file in one transaction, as alembic does, while another connection holds a table.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from wa_wslws import conftest as wa_db

SQL = (
    Path(__file__).resolve().parents[3] / "packages/schema/alembic/versions/k1050_link_reads.sql"
).read_text(encoding="utf-8")
READ = "select id, removed_at from core.bill_versions limit 1"
WAIT = 3.5  # seconds a reader may wait: the 2 s lock timeout and some slack


def _admin(name: str) -> Any:
    return pg8000.dbapi.connect(host=wa_db.HOST, database=name, user="kestrel", password="kestrel")


@pytest.fixture
def scratch() -> Iterator[str]:
    name = f"{wa_db.DB}_t{uuid.uuid4().hex[:8]}"
    wa_db.admin_sql(f'create database "{name}" template "{wa_db.DB}"')
    try:
        c = _admin(name)
        c.autocommit = True
        for sql in (
            "drop table ingest.statute_link_versions",
            "drop function core.bump_sections_rev() cascade",
            "alter table core.bill_versions drop column sections_rev",
        ):
            c.cursor().execute(sql)
        c.close()
        yield name
    finally:
        wa_db.scratch_dbs.release(name)


class Migration(threading.Thread):
    """The revision's file, with a shorter pause between attempts so a test sees several."""

    def __init__(self, name: str) -> None:
        super().__init__(daemon=True)
        assert "pg_sleep(10)" in SQL
        self.sql = SQL.replace("pg_sleep(10)", "pg_sleep(1)")
        self.conn = _admin(name)
        self.error: BaseException | None = None

    def run(self) -> None:
        try:
            self.conn.cursor().execute("select 1")
            self.conn.execute_simple(self.sql)
            self.conn.commit()
        except BaseException as err:  # noqa: BLE001 - reported by the test
            self.error = err
        finally:
            self.conn.close()


def _slowest_read(name: str, seconds: float) -> float:
    c = wa_db.connect(name)
    c.cursor().execute("set lock_timeout = '6s'")  # a blocked read fails the test, not hangs it
    c.commit()
    slowest = 0.0
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        started = time.monotonic()
        c.cursor().execute(READ)
        c.commit()
        slowest = max(slowest, time.monotonic() - started)
        time.sleep(0.02)
    c.close()
    return slowest


def _done(name: str) -> bool:
    c = _admin(name)
    cur = c.cursor()
    cur.execute(
        "select (select count(*) from pg_trigger where tgname like 'bill_version_sections_rev_%'),"
        " (select count(*) from information_schema.columns where table_schema = 'core'"
        "   and table_name = 'bill_versions' and column_name = 'sections_rev')"
    )
    row = tuple(cur.fetchone())
    c.close()
    return row == (3, 1)


@pytest.mark.parametrize("table", ["bill_version_sections", "bill_versions"])
def test_a_waiting_migration_does_not_hold_up_readers(scratch: str, table: str) -> None:
    writer = wa_db.connect(scratch)
    writer.cursor().execute(f"lock table core.{table} in row exclusive mode")  # an ingest write
    migration = Migration(scratch)
    migration.start()
    slowest = _slowest_read(scratch, 8)
    assert migration.is_alive()  # it is still waiting for the writer
    writer.rollback()
    writer.close()
    migration.join(20)
    assert not migration.is_alive() and migration.error is None
    assert slowest < WAIT, f"a read of core.bill_versions waited {slowest:.1f} s"
    assert _done(scratch)


def test_a_deadlock_with_a_writer_is_another_attempt(scratch: str) -> None:
    """A writer that holds core.bill_versions and then writes sections: whichever side Postgres
    stops, the migration tries again and the deploy goes through."""
    a = _admin(scratch)
    a.autocommit = True
    a.cursor().execute(f"alter database \"{scratch}\" set deadlock_timeout = '200ms'")
    a.close()
    writer = _admin(scratch)  # only a superuser may set its deadlock_timeout
    cur = writer.cursor()
    cur.execute("set deadlock_timeout = '30s'")  # the migration's side finds the deadlock
    writer.commit()
    cur.execute("lock table core.bill_versions in row exclusive mode")
    migration = Migration(scratch)
    migration.start()
    time.sleep(0.1)
    for _ in range(3):
        cur.execute("lock table core.bill_version_sections in row exclusive mode")
        time.sleep(0.3)
    writer.commit()
    writer.close()
    migration.join(20)
    assert not migration.is_alive() and migration.error is None
    assert _done(scratch)
