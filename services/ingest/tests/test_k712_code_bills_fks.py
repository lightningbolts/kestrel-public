"""K-712: migration k712_code_bills_fks drops the three foreign keys production still has on
core.statute_code_bills (K-694's first version, decision 0686).

Each test starts from a scratch copy of the migrated database (no keys, as schema.sql has it), adds
the keys by hand as production has them, steps `alembic_version` back to the parent, and runs the
real `alembic upgrade` to this revision, so the revision's own transaction handling is tested.
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from scripts.testing import scratch_db as scratch_dbs

ROOT = Path(__file__).resolve().parents[3]
ALEMBIC_INI = ROOT / "packages/schema/alembic.ini"
HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
DB = os.environ.get("KESTREL_DB_NAME", "kestrel")
REVISION = "k712_code_bills_fks"
# The revision this one follows, read from the migration itself: it moves whenever another
# migration merges first, and a stale name would re-run every revision after it.
_parent = ScriptDirectory.from_config(Config(str(ALEMBIC_INI))).get_revision(REVISION).down_revision
assert isinstance(_parent, str)
PARENT: str = _parent
# In the order the migration drops them.
KEYS = (
    "statute_code_bills_bill_id_fkey",
    "statute_code_bills_jurisdiction_id_fkey",
    "statute_code_bills_session_id_fkey",
)
# K-694's first version of the table, as production applied it (deploy a0443c23).
ADD_KEYS = """
alter table core.statute_code_bills
  add constraint statute_code_bills_jurisdiction_id_fkey
    foreign key (jurisdiction_id) references core.jurisdictions,
  add constraint statute_code_bills_bill_id_fkey
    foreign key (bill_id) references core.bills on delete cascade,
  add constraint statute_code_bills_session_id_fkey
    foreign key (session_id) references core.sessions on delete cascade
"""


def _connect(database: str) -> Any:
    return pg8000.dbapi.connect(host=HOST, database=database, user="kestrel", password="kestrel")


def _admin(database: str, sql: str) -> None:
    conn = _connect(database)
    try:
        conn.autocommit = True
        conn.cursor().execute(sql)
    finally:
        conn.close()


def _one(database: str, sql: str) -> Any:
    conn = _connect(database)
    try:
        cur = conn.cursor()
        cur.execute(sql)
        value = cur.fetchone()[0]
        conn.rollback()
        return value
    finally:
        conn.close()


def _keys(database: str) -> list[str]:
    return list(
        _one(
            database,
            "select coalesce(array_agg(conname::text order by conname), '{}') from pg_constraint"
            " where conrelid = 'core.statute_code_bills'::regclass and contype = 'f'",
        )
    )


def _upgrade(database: str) -> None:
    """Step back to the parent revision and run the real `alembic upgrade` to this one. Not to
    `head`: a later revision would run again on a database that already has it."""
    _admin(database, f"update public.alembic_version set version_num = '{PARENT}'")
    os.environ["DATABASE_URL"] = f"postgres://kestrel:kestrel@{HOST}:5432/{database}"
    try:
        command.upgrade(Config(str(ALEMBIC_INI)), REVISION)
    finally:
        del os.environ["DATABASE_URL"]


@pytest.fixture
def db() -> Iterator[str]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    _admin("postgres", f'create database "{name}" template "{DB}"')
    try:
        yield name
    finally:
        scratch_dbs.release(name)


def test_drops_the_keys_production_has_and_runs_again_as_a_no_op(db: str) -> None:
    assert _keys(db) == []  # a fresh database, like schema.sql, has none
    _admin(db, ADD_KEYS)
    assert _keys(db) == sorted(KEYS)

    _upgrade(db)
    assert _keys(db) == []
    assert _one(db, "select version_num from public.alembic_version") == REVISION

    _upgrade(db)  # a second run, and a fresh database's run: every drop is `if exists`
    assert _keys(db) == []
    assert _one(db, "select version_num from public.alembic_version") == REVISION


def _sleeping_migrations(database: str) -> int:
    """Backends in this database sleeping between attempts (pg_sleep), not waiting on a lock."""
    return int(
        _one(
            database,
            "select count(*) from pg_stat_activity where datname = current_database()"
            " and wait_event = 'PgSleep' and pid <> pg_backend_pid()",
        )
    )


def test_a_busy_table_never_holds_core_bills_through_the_retries(db: str) -> None:
    """A page read holding core.jurisdictions makes each attempt give up after 3 s, roll back, and
    sleep. Through two failed attempts and their sleeps, another connection reads core.bills
    without waiting: no attempt holds its lock while it waits or sleeps. Once the read ends, the
    next attempt drops all three keys and the migration finishes."""
    _admin(db, ADD_KEYS)
    reader = _connect(db)  # an open transaction that read core.jurisdictions
    reader.cursor().execute("select count(*) from core.jurisdictions")
    page = _connect(db)  # a page reading core.bills meanwhile
    page_cur = page.cursor()
    page_cur.execute("set lock_timeout = '500ms'")
    page.commit()
    failed: list[BaseException] = []

    def run() -> None:
        try:
            _upgrade(db)
        except BaseException as e:  # reported by the main thread
            failed.append(e)

    worker = threading.Thread(target=run)
    worker.start()
    try:
        sleeps, was_sleeping, reads = 0, False, 0
        deadline = time.monotonic() + 40
        while sleeps < 2:  # two failed attempts: wait 3 s, sleep 10 s, wait 3 s, sleep
            assert worker.is_alive() and not failed, failed
            assert time.monotonic() < deadline, "the migration never stepped aside twice"
            # Fails with lock_not_available if an attempt holds core.bills.
            page_cur.execute("select count(*) from core.bills")
            page_cur.fetchone()
            page.commit()
            reads += 1
            sleeping = _sleeping_migrations(db) > 0
            sleeps += sleeping and not was_sleeping
            was_sleeping = sleeping
            time.sleep(0.2)
        assert reads > 20
        assert sorted(KEYS) == _keys(db)  # each failed attempt rolled back
    finally:
        page.close()
        reader.rollback()
        reader.close()
        worker.join(timeout=120)
    assert not worker.is_alive()
    assert failed == []
    assert _keys(db) == []
    assert _one(db, "select version_num from public.alembic_version") == REVISION
