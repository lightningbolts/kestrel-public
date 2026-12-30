"""Test data for the K-16 report and insights tests: a scratch database copied from the migrated
one, Washington with 50 bills, a live run, events, a hearing, and a workspace whose lists hold
the bills. Core rows are written as the local superuser, standing in for the normalizer (the only
writer of core, AGENTS.md rule 2); events go through core.record_event() (rule 26)."""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pg8000.dbapi
import pytest

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
DB = os.environ.get("KESTREL_DB_NAME", "kestrel")
WA = "ocd-jurisdiction/country:us/state:wa/government"
STAGES = ["introduced", "in_committee", "passed_committee", "passed_origin", "in_second_chamber"]


def connect(database: str, role: str = "kestrel") -> pg8000.dbapi.Connection:
    password = "kestrel" if role == "kestrel" else role
    return pg8000.dbapi.connect(host=HOST, database=database, user=role, password=password)


def admin_sql(database: str, sql: str) -> None:
    conn = connect(database)
    try:
        conn.autocommit = True
        conn.cursor().execute(sql)
    finally:
        conn.close()


@pytest.fixture
def scratch() -> Iterator[str]:
    name = f"{DB}_r{uuid.uuid4().hex[:8]}"
    admin_sql("postgres", f'create database "{name}" template "{DB}"')
    try:
        yield name
    finally:
        scratch_dbs.release(name)


def one(conn: Any, sql: str, params: tuple[Any, ...] = ()) -> Any:
    cur = conn.cursor()
    cur.execute(sql, params)
    row = cur.fetchone()
    return None if row is None else row[0]


@dataclass
class Seed:
    conn: Any  # superuser, autocommit
    run_id: int = 0
    session_id: str = ""
    bills: list[str] = field(default_factory=list)
    owner: str = ""
    workspace: str = ""
    slug: str = ""
    client: str = ""
    other_client: str = ""
    watchlist: str = ""

    def user(self, label: str) -> str:
        return str(
            one(
                self.conn,
                "insert into app.users (auth_user_id, email, name) values (%s, %s, %s)"
                " returning id",
                (f"user_{uuid.uuid4().hex[:8]}", f"{uuid.uuid4().hex[:10]}@example.test", label),
            )
        )

    def member(self, user: str, role: str, client: str | None = None) -> None:
        self.conn.cursor().execute(
            "insert into app.memberships (user_id, workspace_id, role, client_id)"
            " values (%s, %s, %s, %s)",
            (user, self.workspace, role, client),
        )

    def event(self, bill: str, kind: str, payload: dict[str, Any], on: date) -> int:
        return int(
            one(
                self.conn,
                "select core.record_event(%s, %s, %s, %s, %s::jsonb, %s)",
                (bill, kind, uuid.uuid4().hex, on, json.dumps(payload), self.run_id),
            )
        )


def seed(database: str, n: int = 50, plan: str = "firm") -> Seed:
    conn = connect(database)
    conn.autocommit = True
    s = Seed(conn)
    cur = conn.cursor()
    cur.execute(
        "insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)"
        " values (%s, 'state', 'Washington', 'wa', 'America/Los_Angeles',"
        " 'Washington State Legislature') on conflict do nothing",
        (WA,),
    )
    cur.execute(
        "insert into core.chambers (id, jurisdiction_id, kind, name, member_title)"
        " values ('wa-lower', %s, 'lower', 'House of Representatives', 'Representative')"
        " on conflict do nothing",
        (WA,),
    )
    s.session_id = str(
        one(
            conn,
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
            " start_date, end_date) values (%s, '2025-2026', '2025-2026 Regular Session',"
            " 'biennium', true, '2025-01-13', '2026-12-31') returning id",
            (WA,),
        )
    )
    s.run_id = int(
        one(
            conn,
            "insert into ingest.runs (adapter, jurisdiction_id, kind, status, started_at,"
            " finished_at, code_version) values ('wa-wslws', %s, 'live', 'succeeded',"
            " now() - interval '10 minutes', now() - interval '9 minutes', 't') returning id",
            (WA,),
        )
    )
    today = datetime.now(UTC).date()
    for i in range(n):
        number = 1000 + i
        s.bills.append(
            str(
                one(
                    conn,
                    "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id,"
                    " bill_type, base_number, identifier, title, stage, last_action_on,"
                    " content_hash, changed_at, last_run_id) values (%s, %s, 'wa-lower', 'HB',"
                    " %s, %s, %s, %s, %s, %s, now(), %s) returning id",
                    (
                        WA,
                        s.session_id,
                        number,
                        f"HB {number}",
                        f"Concerning item {number} of the session, with a title long enough"
                        " to wrap in a narrow column",
                        STAGES[i % len(STAGES)],
                        today - timedelta(days=i % 30),
                        uuid.uuid4().bytes,
                        s.run_id,
                    ),
                )
            )
        )
        cur.execute(
            "insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, description,"
            " action_hash) values (%s, 1, %s, 'wa-lower', %s, %s)",
            (
                s.bills[-1],
                today - timedelta(days=i % 30),
                "First reading, referred to Appropriations.",
                uuid.uuid4().bytes,
            ),
        )
    s.owner = s.user("Pat Lobbyist")
    s.slug = f"ws-{uuid.uuid4().hex[:8]}"
    s.workspace = str(
        one(
            conn,
            "insert into app.workspaces (slug, name, plan, created_by)"
            " values (%s, 'Cascade Strategies', %s, %s) returning id",
            (s.slug, plan, s.owner),
        )
    )
    s.member(s.owner, "owner")
    s.client = str(
        one(
            conn,
            "insert into app.clients (workspace_id, name) values (%s, 'Acme Timber') returning id",
            (s.workspace,),
        )
    )
    s.other_client = str(
        one(
            conn,
            "insert into app.clients (workspace_id, name) values (%s, 'Basin Growers')"
            " returning id",
            (s.workspace,),
        )
    )
    s.watchlist = str(
        one(
            conn,
            "insert into app.watchlists (workspace_id, name, created_by)"
            " values (%s, 'Session bills', %s) returning id",
            (s.workspace, s.owner),
        )
    )
    # Before K-88 the fourth value was amend; it is now support if amended (decision 0141).
    # One position per bill and client (app.positions), here each item's client.
    positions = ["support", "oppose", "monitor", "support_if_amended"]
    for i, bill in enumerate(s.bills):
        client = s.client if i % 2 == 0 else s.other_client
        cur.execute(
            "insert into app.watchlist_items (workspace_id, watchlist_id, bill_id,"
            " priority, client_id, added_by) values (%s, %s, %s, %s, %s, %s)",
            (s.workspace, s.watchlist, bill, 1 + i % 3, client, s.owner),
        )
        cur.execute(
            "insert into app.positions (workspace_id, bill_id, client_id, grade, reason, tags,"
            " set_by) values (%s, %s, %s, %s, %s, '{}', %s)",
            (s.workspace, bill, client, positions[i % 4], f"Reason {i}", s.owner),
        )
    return s
