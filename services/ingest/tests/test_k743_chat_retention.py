"""K-743 saved-chat retention (decision 0728) against a scratch database.

A thread idle for 12 months and a day is deleted with its messages; one idle a day short stays.
The job runs as kestrel_ingest, whose grants and retention policy are the ones production uses.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.chat_retention import clear_idle_threads

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
DB = os.environ.get("KESTREL_DB_NAME", "kestrel")
USER = "00000000-0000-7000-8000-000000007430"
OLD = "00000000-0000-7000-8000-000000007431"
NEW = "00000000-0000-7000-8000-000000007432"


def admin(database: str, sql: str, params: tuple[Any, ...] = ()) -> None:
    conn = pg8000.dbapi.connect(host=HOST, database=database, user="kestrel", password="kestrel")
    try:
        conn.autocommit = True
        conn.cursor().execute(sql, params)
    finally:
        conn.close()


@pytest.fixture
def db() -> Iterator[str]:
    name = f"{DB}_bt{uuid.uuid4().hex[:8]}"
    admin("postgres", f'create database "{name}" template "{DB}"')
    try:
        yield name
    finally:
        scratch_dbs.release(name)


def test_idle_threads_are_deleted_and_fresh_ones_stay(db: str) -> None:
    now = datetime.now(UTC)
    admin(
        db,
        "insert into app.users (id, auth_user_id, email) values (%s, 'u_k743', 'k743@test.test')",
        (USER,),
    )
    admin(
        db,
        """insert into app.ai_threads (id, user_id, title, updated_at) values
             (%s, %s, 'old', %s),
             (%s, %s, 'new', %s)""",
        (OLD, USER, now - timedelta(days=366), NEW, USER, now - timedelta(days=364)),
    )
    admin(
        db,
        """insert into app.ai_messages (thread_id, user_id, role, body, provider, model, mode)
           values (%s, %s, 'user', 'old question', 'anthropic', 'm', 'byok')""",
        (OLD, USER),
    )

    conn = pg8000.dbapi.connect(
        host=HOST, database=db, user="kestrel_ingest", password="kestrel_ingest"
    )
    try:
        deleted = clear_idle_threads(conn, now=now)
    finally:
        conn.close()

    assert deleted == 1
    check = pg8000.dbapi.connect(host=HOST, database=db, user="kestrel", password="kestrel")
    try:
        cur = check.cursor()
        cur.execute("select id from app.ai_threads order by title")
        assert [row[0] for row in cur.fetchall()] == [uuid.UUID(NEW)]
        cur.execute("select count(*) from app.ai_messages")
        assert cur.fetchone()[0] == 0
    finally:
        check.close()
