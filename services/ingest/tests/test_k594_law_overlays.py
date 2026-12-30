"""K-594 (decision 0622): the workspace map's law overlays. The insights job's states panel carries,
for each legislature and position, the tracked bills on a hearing agenda in the next 14 days (not
cancelled) and the tracked bills with a section that changes a statute."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, time, timedelta
from typing import Any

import pytest
from k16_seed import WA, Seed, connect, one, scratch, seed  # noqa: F401  (scratch is a fixture)
from kestrel_ingest.insights.compute import compute_all


@pytest.fixture
def data(scratch: str) -> Iterator[Seed]:  # noqa: F811
    s = seed(scratch)
    try:
        yield s
    finally:
        s.conn.close()


@pytest.fixture
def worker(scratch: str) -> Iterator[Any]:  # noqa: F811
    c = connect(scratch, "kestrel_ingest")
    try:
        yield c
    finally:
        c.close()


def states(conn: Any, workspace: str, client: str) -> list[dict[str, Any]]:
    cur = conn.cursor()
    cur.execute(
        "select rows from app.ws_panels where workspace_id = %s and client_id = %s"
        " and panel = 'states'",
        (workspace, client),
    )
    rows = cur.fetchone()[0]
    return json.loads(rows) if isinstance(rows, str) else rows  # type: ignore[no-any-return]


def hearing(data: Seed, key: str, at: datetime, bill: str, status: str = "scheduled") -> None:
    h = one(
        data.conn,
        "insert into core.hearings (jurisdiction_id, session_id, chamber_id, starts_at, status,"
        " source_key, content_hash) values (%s, %s, 'wa-lower', %s, %s, %s, '\\x00') returning id",
        (WA, data.session_id, at, status, key),
    )
    data.conn.cursor().execute(
        "insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind)"
        " values (%s, 1, %s, 'public_hearing')",
        (h, bill),
    )


def test_states_rows_carry_hearings_and_code(data: Seed, worker: Any) -> None:
    now = datetime.combine(datetime.now(UTC).date(), time(20), UTC)
    b = data.bills  # even bills are the client's
    hearing(data, "k594-a", now + timedelta(days=2), b[0])  # this week
    hearing(data, "k594-b", now + timedelta(days=10), b[2])  # past the week, inside 14 days
    hearing(data, "k594-c", now + timedelta(days=3), b[4], "cancelled")
    hearing(data, "k594-d", now + timedelta(days=20), b[6])  # past 14 days
    hearing(data, "k594-e", now - timedelta(days=2), b[8])  # held
    version = one(
        data.conn,
        "insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)"
        " values (%s, 'k594', 'Original', 1, 'https://x/k594') returning id",
        (b[10],),
    )
    section = one(
        data.conn,
        "insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start,"
        " char_end) values (%s, 1, 'Sec. 1.', 'x', 0, 1) returning id",
        (version,),
    )
    data.conn.cursor().execute(
        "insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id,"
        " section_id) values (%s, 'RCW 49.46.020', 'amends', %s, %s, %s),"
        " (%s, 'RCW 49.46.130', 'amends', %s, %s, %s)",
        (WA, b[10], version, section, WA, b[10], version, section),
    )
    data.conn.commit()

    compute_all(worker, now)
    rows = states(data.conn, data.workspace, data.client)
    assert sorted(x for r in rows for x in r["hearing_bill_ids"]) == sorted([b[0], b[2]])
    # Two links on one bill count it once.
    assert [x for r in rows for x in r["code_bill_ids"]] == [b[10]]
    for r in rows:
        assert set(r["hearing_bill_ids"]) <= set(r["bill_ids"])
        assert set(r["code_bill_ids"]) <= set(r["bill_ids"])
        assert r["hearing_bill_ids"] == sorted(r["hearing_bill_ids"])
    # The other client tracks none of those bills, so its overlays are empty.
    other = states(data.conn, data.workspace, data.other_client)
    assert all(r["hearing_bill_ids"] == [] and r["code_bill_ids"] == [] for r in other)
