"""K-78: the bot's raw message text is cleared after 30 days (decision 0090, question 4), by the
insights job's role, which may clear raw_input and change nothing else on app.bot_messages."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pg8000.dbapi
import pytest
from k16_seed import connect, one, scratch  # noqa: F401  (scratch is a fixture)
from kestrel_ingest.bot_retention import RAW_INPUT_DAYS, clear_raw_input


@pytest.fixture
def rows(scratch: str) -> Iterator[tuple[Any, str]]:  # noqa: F811
    conn = connect(scratch)
    conn.autocommit = True
    user = one(
        conn,
        "insert into app.users (auth_user_id, email) values (%s, %s) returning id",
        (f"u_{uuid.uuid4().hex[:8]}", f"{uuid.uuid4().hex[:8]}@example.test"),
    )
    ws = one(
        conn,
        "insert into app.workspaces (slug, name, plan, created_by) values (%s, 'Bot', 'team', %s)"
        " returning id",
        (f"bot-{uuid.uuid4().hex[:8]}", user),
    )
    now = datetime.now(UTC)
    for mid, age in [("old", RAW_INPUT_DAYS + 1), ("edge", RAW_INPUT_DAYS - 1), ("new", 0)]:
        conn.cursor().execute(
            "insert into app.bot_messages (workspace_id, user_id, channel, external_message_id,"
            " raw_input, intent, parser, status, received_at)"
            " values (%s, %s, 'email', %s, %s, '{\"kind\": \"report\", \"days\": 7}', 'regex',"
            " 'success', %s)",
            (ws, user, mid, f"text of {mid}", now - timedelta(days=age)),
        )
    try:
        yield conn, scratch
    finally:
        conn.close()


def raw(conn: Any) -> dict[str, Any]:
    cur = conn.cursor()
    cur.execute("select external_message_id, raw_input, intent is not null from app.bot_messages")
    return {m: (r, i) for m, r, i in cur.fetchall()}


def test_clears_only_rows_past_the_retention_period(rows: tuple[Any, str]) -> None:
    conn, db = rows
    worker = connect(db, "kestrel_ingest")
    try:
        assert clear_raw_input(worker) == 1
        assert clear_raw_input(worker) == 0
    finally:
        worker.close()
    assert raw(conn) == {
        "old": (None, True),
        "edge": ("text of edge", True),
        "new": ("text of new", True),
    }


def test_the_worker_role_changes_nothing_else(rows: tuple[Any, str]) -> None:
    _conn, db = rows
    worker = connect(db, "kestrel_ingest")
    try:
        with pytest.raises(pg8000.dbapi.DatabaseError, match="permission denied"):
            worker.cursor().execute("update app.bot_messages set status = 'failed'")
        worker.rollback()
        with pytest.raises(pg8000.dbapi.DatabaseError, match="permission denied"):
            worker.cursor().execute("delete from app.bot_messages")
        worker.rollback()
    finally:
        worker.close()
