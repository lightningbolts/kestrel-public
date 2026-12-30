"""Shared fixtures for the Washington adapter tests.

Database tests run in a scratch database copied from the migrated one (KESTREL_DB_NAME), so
every test starts from empty core tables and leaves the shared database untouched. They
connect as kestrel_normalizer, the only writer of core (AGENTS.md rule 2). Local passwords are
in docs/decisions/0001-k01-local-database.md.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pg8000.dbapi
import pytest
from kestrel_ingest.pipeline.raw_store import LocalRawStore

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "wa_wslws"
HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
DB = os.environ.get("KESTREL_DB_NAME", "kestrel")


def admin_sql(sql: str) -> None:
    """Create or drop a scratch database, as the local superuser."""
    conn = pg8000.dbapi.connect(host=HOST, database="postgres", user="kestrel", password="kestrel")
    try:
        conn.autocommit = True
        conn.cursor().execute(sql)
    finally:
        conn.close()


@pytest.fixture
def scratch_db() -> Iterator[str]:
    # Read now, not at import: an xdist worker points it at its own copy (decision 0501) after
    # pytest has imported the conftests of the folders named on the command line.
    base = os.environ.get("KESTREL_DB_NAME", "kestrel")
    name = f"{base}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{base}"')
    try:
        yield name
    finally:
        scratch_dbs.release(name)


@pytest.fixture
def conn(scratch_db: str) -> Iterator[pg8000.dbapi.Connection]:
    c = pg8000.dbapi.connect(
        host=HOST, database=scratch_db, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        yield c
    finally:
        c.close()


def connect(name: str) -> pg8000.dbapi.Connection:
    return pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )


@pytest.fixture
def store(tmp_path: Path) -> LocalRawStore:
    return LocalRawStore(tmp_path / "raw")
