"""A special session that Open States did not classify is still special (K-96, decision 0116).

Georgia's 2026_ss (unclassified), Minnesota's 2025s1 (filed as primary), and Oklahoma's 2024S3
(unclassified) were stored with kind 'regular'. The dashboards treat a session as special when
its kind is 'special' or its name says "special session", so a closed special session is never
"this session" and never the regular session before another one.

Each test runs in a scratch database copied from the migrated one (KESTREL_DB_NAME); the rows are
loaded as the local superuser, standing in for the normalizer, and read as kestrel_ml.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import date
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ml.dashboards.figures import current_session
from kestrel_ml.dashboards.metrics import _prior_for

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
DB = os.environ.get("KESTREL_DB_NAME", "kestrel")

GA = "ocd-jurisdiction/country:us/state:ga/government"
MN = "ocd-jurisdiction/country:us/state:mn/government"
OK = "ocd-jurisdiction/country:us/state:ok/government"
MO = "ocd-jurisdiction/country:us/state:mo/government"

# (jurisdiction, identifier, name, kind as stored before the fix, start, end). Dates are the
# staging Open States dump's (2026-11).
SESSIONS = (
    (GA, "2025_26", "2025-2026 Regular Session", "biennium", "2025-01-13", "2026-04-02"),
    (GA, "2026_ss", "2026 Special Session", "regular", "2026-06-17", "2026-12-13"),
    (MN, "2023-2024", "2023-2024 Regular Session", "biennium", "2023-01-03", "2024-05-20"),
    (MN, "2025-2026", "2025-2026 Regular Session", "biennium", "2025-01-14", "2026-05-20"),
    (MN, "2025s1", "2025, First Special Session", "regular", "2025-06-08", "2025-12-31"),
    (OK, "2023", "2023 Regular Session", "regular", "2023-02-06", "2023-05-26"),
    (OK, "2024S3", "2024 Third Special Session", "regular", "2024-01-29", "2024-01-30"),
    (OK, "2024", "2024 Regular Session", "regular", "2024-02-05", "2024-05-31"),
    # Missouri's 2025S2 (the 2026-11 dump ends it 2025-09-13) as stored with no end date.
    (MO, "2025", "2025 Regular Session", "regular", "2025-01-08", "2025-05-15"),
    (MO, "2025S2", "2025 2nd Extraordinary Session", "special", "2025-09-03", None),
    (MO, "2026", "2026 Regular Session", "regular", "2026-01-07", "2026-05-15"),
)


def _connect(database: str, user: str) -> Any:
    return pg8000.dbapi.connect(host=HOST, database=database, user=user, password=user)


def _admin(sql: str) -> None:
    conn = _connect("postgres", "kestrel")
    try:
        conn.autocommit = True
        conn.cursor().execute(sql)
    finally:
        conn.close()


@pytest.fixture
def ml() -> Iterator[Any]:
    name = f"{DB}_special{uuid.uuid4().hex[:8]}"
    _admin(f'create database "{name}" template "{DB}"')
    try:
        su = _connect(name, "kestrel")
        try:
            cur = su.cursor()
            for jid, abbr, full, fips in (
                (GA, "ga", "Georgia", "13"),
                (MN, "mn", "Minnesota", "27"),
                (OK, "ok", "Oklahoma", "40"),
                (MO, "mo", "Missouri", "29"),
            ):
                cur.execute(
                    "insert into core.jurisdictions (id, kind, name, abbr, fips, timezone,"
                    " legislature_name) values (%s, 'state', %s, %s, %s, 'America/Chicago',"
                    " 'Legislature')",
                    (jid, full, abbr, fips),
                )
            for jid, identifier, label, kind, start, end in SESSIONS:
                cur.execute(
                    "insert into core.sessions (jurisdiction_id, identifier, name, kind,"
                    " bill_numbering, start_date, end_date) values (%s, %s, %s, %s, true,"
                    " %s::date, %s::date)",
                    (jid, identifier, label, kind, start, end),
                )
            su.commit()
        finally:
            su.close()
        conn = _connect(name, "kestrel_ml")
        try:
            yield conn
        finally:
            conn.close()
    finally:
        scratch_dbs.release(name)


def _identifier(conn: Any, jurisdiction_id: str, today: date) -> str | None:
    found = current_session(conn, jurisdiction_id, today)
    conn.commit()
    return found[1] if found else None


def _session_id(conn: Any, jurisdiction_id: str, identifier: str) -> str:
    cur = conn.cursor()
    cur.execute(
        "select id::text from core.sessions where jurisdiction_id = %s and identifier = %s",
        (jurisdiction_id, identifier),
    )
    (sid,) = cur.fetchone()
    return str(sid)


def test_minnesota_returns_to_the_biennium_after_its_special_session(ml: Any) -> None:
    assert _identifier(ml, MN, date(2026, 11, 20)) == "2025-2026"
    # While the special session is open it is "this session" (decision 0061).
    assert _identifier(ml, MN, date(2025, 6, 10)) == "2025s1"


def test_georgia_returns_to_the_biennium_after_its_special_session(ml: Any) -> None:
    assert _identifier(ml, GA, date(2026, 12, 14)) == "2025_26"
    assert _identifier(ml, GA, date(2026, 6, 20)) == "2026_ss"
    assert _identifier(ml, GA, date(2026, 5, 1)) == "2025_26"


def test_oklahoma_regular_session_follows_the_regular_one_before(ml: Any) -> None:
    assert _identifier(ml, OK, date(2024, 11, 20)) == "2024"
    prior = _prior_for(ml, _session_id(ml, OK, "2024"), date(2024, 3, 1))
    ml.commit()
    assert prior is not None
    assert prior[1] == "2023 Regular Session"


def test_a_special_sessions_prior_is_a_special_session(ml: Any) -> None:
    assert _prior_for(ml, _session_id(ml, OK, "2024S3"), date(2024, 1, 30)) is None
    ml.commit()


def test_a_special_session_with_no_end_date_ends_when_a_regular_session_starts(ml: Any) -> None:
    """Missouri's 2025S2 with no end date is "this session" from its start until the 2026
    regular session starts, then never again (decision 0116)."""
    assert _identifier(ml, MO, date(2025, 9, 10)) == "2025S2"
    assert _identifier(ml, MO, date(2025, 12, 31)) == "2025S2"
    assert _identifier(ml, MO, date(2026, 1, 7)) == "2026"
    assert _identifier(ml, MO, date(2026, 11, 20)) == "2026"
