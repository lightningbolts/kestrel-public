"""An undated session is still current (K-416, docs/decisions/0474-undated-sessions.md).

Open States leaves some sessions with bills undated (Virginia's 2026-2027, New Hampshire's
2025-2026, Maine's 133). Every ml query that picks a current session starts such a session on
1 January of the year its identifier begins with, or else on its bills' first action
(`sessions.session_start`), so the dashboard figures, the bill menus, and the audit agree.

Each test runs in a scratch database copied from the migrated one (KESTREL_DB_NAME); the rows are
loaded as the local superuser, standing in for the normalizer, and read as kestrel_ml.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ml.dashboards.figures import BILLS, figure_session
from kestrel_ml.dashboards.refresh import CURRENT_SESSION, refresh_dashboard

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
DB = os.environ.get("KESTREL_DB_NAME", "kestrel")
TODAY = date(2026, 12, 3)

NH = "ocd-jurisdiction/country:us/state:nh/government"
VA = "ocd-jurisdiction/country:us/state:va/government"
OK = "ocd-jurisdiction/country:us/state:ok/government"
MS = "ocd-jurisdiction/country:us/state:ms/government"
ME = "ocd-jurisdiction/country:us/state:me/government"

JURISDICTIONS = (
    (NH, "nh", "New Hampshire", "33"),
    (VA, "va", "Virginia", "51"),
    (OK, "ok", "Oklahoma", "40"),
    (MS, "ms", "Mississippi", "28"),
    (ME, "me", "Maine", "23"),
)

# (jurisdiction, identifier, name, kind, start, end, [days before TODAY each bill acted]).
SESSIONS: tuple[tuple[str, str, str, str, str | None, str | None, tuple[int, ...]], ...] = (
    # New Hampshire: one undated biennium, three bills, two of them acted on this week.
    (NH, "2025-2026", "2025-2026 Session", "biennium", None, None, (2, 5, 40)),
    # Virginia: a dated 2025 regular session, and the undated 2026-2027 that followed it.
    (VA, "2025", "2025 Regular Session", "regular", "2025-01-08", "2025-03-22", (600, 620)),
    (VA, "2026-2027", "2026-2027 Session", "biennium", None, None, (1, 30)),
    # Oklahoma: undated 2025-2026, and 2027-2028 seeded ahead with prefiled bills.
    (OK, "2025-2026", "2025-2026 Regular Session", "biennium", None, None, (3,)),
    (OK, "2027-2028", "2027-2028 Regular Session", "biennium", None, None, (1,)),
    # Mississippi: dated 2025 and 2026 regular sessions, and an undated special session of 2026.
    (MS, "2025", "2025 Regular Session", "regular", "2025-01-07", "2025-04-03", (650,)),
    (MS, "2026", "2026 Regular Session", "regular", "2026-01-06", "2026-04-05", (250, 260)),
    (MS, "20262E", "2026 Second Extraordinary Session", "special", None, None, (10,)),
    # Maine: a dated 131st Legislature and the undated 132nd, whose bills first acted 2024-12-04.
    (ME, "131", "131st Legislature", "biennium", "2022-12-07", "2024-12-03", (800,)),
    (ME, "132", "132nd Legislature", "biennium", None, None, ((TODAY - date(2024, 12, 4)).days, 4)),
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
            cur.execute(
                "insert into ingest.runs (id, adapter, jurisdiction_id, kind, status, started_at,"
                " finished_at, code_version) overriding system value values"
                " (941, 'openstates', null, 'live', 'succeeded', '2026-12-02 17:00Z',"
                " '2026-12-02 17:05Z', 'test')"
            )
            for jid, abbr, full, fips in JURISDICTIONS:
                cur.execute(
                    "insert into core.jurisdictions (id, kind, name, abbr, fips, timezone,"
                    " legislature_name) values (%s, 'state', %s, %s, %s, 'America/New_York',"
                    " 'Legislature')",
                    (jid, full, abbr, fips),
                )
                cur.execute(
                    "insert into core.chambers (id, jurisdiction_id, kind, name, member_title,"
                    " seats) values (%s, %s, 'lower', 'House', 'Representative', 100)",
                    (f"{abbr}-lower", jid),
                )
            number = 0
            for jid, identifier, label, kind, start, end, acted in SESSIONS:
                cur.execute(
                    "insert into core.sessions (jurisdiction_id, identifier, name, kind,"
                    " bill_numbering, start_date, end_date) values (%s, %s, %s, %s, true,"
                    " %s::date, %s::date) returning id",
                    (jid, identifier, label, kind, start, end),
                )
                (sid,) = cur.fetchone()
                abbr = next(a for j, a, _, _ in JURISDICTIONS if j == jid)
                for days in acted:
                    number += 1
                    day = TODAY - timedelta(days=days)
                    cur.execute(
                        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id,"
                        " bill_type, base_number, identifier, title, stage, introduced_on,"
                        " last_action_on, content_hash, changed_at, last_run_id)"
                        " values (%s, %s, %s, 'HB', %s, %s, 'Relating to a test',"
                        " 'in_committee', %s, %s, '\\x00', now(), 941) returning id",
                        (jid, sid, f"{abbr}-lower", number, f"HB {number}", day, day),
                    )
                    (bid,) = cur.fetchone()
                    cur.execute(
                        "insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id,"
                        " description, action_hash) values (%s, 1, %s, %s, 'Introduced',"
                        " sha256(%s::bytea))",
                        (bid, day, f"{abbr}-lower", str(bid).encode()),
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


def _figure(conn: Any, jur: str) -> str | None:
    found = figure_session(conn, jur, TODAY, BILLS)
    conn.commit()
    return found.identifier if found else None


def _menu(conn: Any, jur: str) -> str | None:
    cur = conn.cursor()
    cur.execute("select identifier from core.sessions where id = (" + CURRENT_SESSION + ")", (jur,))
    row = cur.fetchone()
    conn.commit()
    return row[0] if row else None


def test_an_undated_biennium_gets_its_figures(ml: Any) -> None:
    # Both pickers take New Hampshire's undated 2025-2026, which starts 2025-01-01.
    assert _figure(ml, NH) == "2025-2026"
    assert _menu(ml, NH) == "2025-2026"
    refresh_dashboard(ml, "nh", NH, TODAY)
    cur = ml.cursor()
    cur.execute(
        "select f.measure, f.value, s.identifier from ml.dashboard_figures f"
        " join ml.dashboard_panels p on p.scope = f.scope and p.panel = f.panel"
        " join core.sessions s on s.id = p.session_id"
        " where f.scope = 'nh' and f.panel = 'summary'"
    )
    got = {m: (v, s) for m, v, s in cur.fetchall()}
    ml.commit()
    assert got["introduced"] == (3.0, "2025-2026")
    assert got["acted_7d"] == (2.0, "2025-2026")


def test_an_undated_biennium_follows_a_dated_regular_session(ml: Any) -> None:
    # Virginia on 2026-12-03: 2026-2027 starts 2026-01-01, after 2025 (2025-01-08), and has
    # bills, so it is the current session for both pickers.
    assert _figure(ml, VA) == "2026-2027"
    assert _menu(ml, VA) == "2026-2027"


def test_an_undated_biennium_that_has_not_started_is_skipped(ml: Any) -> None:
    # Oklahoma's 2027-2028 starts 2027-01-01, after today, so its prefiled bills do not make it
    # the figures' session. The bill menus, as the web app's currentSession, take the newest
    # numbering session whether it has started or not, as they do for a dated one.
    assert _figure(ml, OK) == "2025-2026"
    assert _menu(ml, OK) == "2027-2028"


def test_an_undated_special_session_never_replaces_its_regular_session(ml: Any) -> None:
    # Mississippi's 20262E starts 2026-01-01, before the 2026 regular session's 2026-01-06; its
    # regular session (2025) has bills, so the special session does not count.
    assert _figure(ml, MS) == "2026"
    assert _menu(ml, MS) == "2026"


def test_an_undated_session_without_a_year_starts_on_its_first_action(ml: Any) -> None:
    # Maine's 132 has no date and no year; its bills first acted 2024-12-04, after the dated
    # 131st started, so it is current.
    assert _figure(ml, ME) == "132"
    assert _menu(ml, ME) == "132"
