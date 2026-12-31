"""The row-level security check passes on the migrated database and catches a bare app table."""

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from scripts.checks import rls

DB = os.environ.get("KESTREL_DB_NAME", "kestrel")
URL = f"postgres://kestrel:kestrel@{os.environ.get('KESTREL_DB_HOST', 'localhost')}:5432/{DB}"


@pytest.fixture
def cursor() -> Iterator[Any]:
    conn = rls.connect(URL)
    try:
        yield conn.cursor()
    finally:
        conn.rollback()
        conn.close()


def test_migrated_schema_passes(cursor: Any) -> None:
    assert rls.find_violations(cursor) == []


def test_table_without_rls_fails(cursor: Any) -> None:
    cursor.execute("create table app.k02_bare (id int, workspace_id uuid)")
    assert rls.find_violations(cursor) == [
        rls.Violation("k02_bare", "row-level security is not enabled")
    ]


def test_table_with_rls_but_no_policy_fails(cursor: Any) -> None:
    cursor.execute("create table app.k02_bare (id int, workspace_id uuid)")
    cursor.execute("alter table app.k02_bare enable row level security")
    assert rls.find_violations(cursor) == [
        rls.Violation("k02_bare", "row-level security is on but the table has no policy")
    ]


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[3] / "packages/schema/drizzle").exists(),
    reason="open-core mode: requires app schema",
)
def test_table_with_policy_passes(cursor: Any) -> None:
    cursor.execute("create table app.k02_bare (id int, workspace_id uuid)")
    cursor.execute("alter table app.k02_bare enable row level security")
    cursor.execute(
        "create policy k02_read on app.k02_bare for select"
        " using (app.role_in(workspace_id) is not null)"
    )
    assert rls.find_violations(cursor) == []
