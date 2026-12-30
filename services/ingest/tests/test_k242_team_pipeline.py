"""K-242 (decision 0318): the workspace dashboard's team panel and the daily pipeline snapshot,
written by the insights job."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from k16_seed import Seed, connect, scratch, seed  # noqa: F401  (scratch is a fixture)
from kestrel_ingest.insights import team
from kestrel_ingest.insights.compute import compute_all

# 7:30 AM UTC on Tuesday, February 3, 2026: 11:30 PM Pacific on Monday the 2nd.
NOW = datetime(2026, 2, 3, 7, 30, tzinfo=UTC)


@pytest.fixture
def data(scratch: str) -> Iterator[Seed]:  # noqa: F811
    s = seed(scratch, n=8)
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


def rows_of(conn: Any, workspace: str, client: str | None, name: str) -> Any:
    cur = conn.cursor()
    cur.execute(
        "select rows from app.ws_panels where workspace_id = %s"
        " and client_id is not distinct from %s and panel = %s",
        (workspace, client, name),
    )
    r = cur.fetchone()
    if r is None:
        return None
    return json.loads(r[0]) if isinstance(r[0], str) else r[0]


def test_snapshot_day_is_washingtons() -> None:
    assert team.snapshot_day(NOW) == date(2026, 2, 2)
    assert team.snapshot_day(NOW + timedelta(hours=1)) == date(2026, 2, 3)


def test_team_panel(data: Seed, worker: Any) -> None:
    cur = data.conn.cursor()
    editor, viewer = data.user("Eli Editor"), data.user("Vera Viewer")
    guest = data.user("Client Guest")
    data.member(editor, "editor")
    data.member(viewer, "viewer")
    data.member(guest, "guest", data.client)
    b = data.bills
    # The owner set every position long ago; the editor set two this week.
    cur.execute("update app.positions set set_at = %s", (NOW - timedelta(days=30),))
    cur.execute(
        "update app.positions set set_by = %s, set_at = %s where bill_id = any(%s::uuid[])",
        (editor, NOW - timedelta(days=2), [b[0], b[1]]),
    )
    # Notes: a workspace note by the viewer this week, a private one, and an old one.
    for author, bill, vis, at in (
        (viewer, b[2], "workspace", NOW - timedelta(days=1)),
        (viewer, b[3], "author", NOW - timedelta(days=1)),
        (viewer, b[4], "workspace", NOW - timedelta(days=9)),
    ):
        cur.execute(
            "insert into app.notes (workspace_id, bill_id, author_id, body, visibility, created_at)"
            " values (%s, %s, %s, 'text the job never reads', %s, %s)",
            (data.workspace, bill, author, vis, at),
        )
    # Contacts the editor logged: two on one bill, one with no bill.
    for bill in (b[0], b[0], None):
        cur.execute(
            "insert into app.lobby_activity (workspace_id, lobbyist_id, client_id, activity_on,"
            " bill_id, subject, created_by, created_at) values (%s, %s, %s, '2026-02-02', %s,"
            " 'Rent caps', %s, %s)",
            (data.workspace, editor, data.client, bill, editor, NOW - timedelta(hours=3)),
        )
    # One bill assigned to the editor; the rest have no assignee.
    cur.execute(
        "update app.watchlist_items set assignee_id = %s where bill_id = %s", (editor, b[5])
    )

    totals = compute_all(worker, NOW)
    assert totals["team_rows"] == 3

    rows = rows_of(data.conn, data.workspace, None, "team")
    members = {r["name"]: r for r in rows if r["kind"] == "member"}
    assert set(members) == {"Pat Lobbyist", "Eli Editor", "Vera Viewer"}  # no guest
    eli = members["Eli Editor"]
    assert eli["position_bill_ids"] == sorted([b[0], b[1]])
    assert eli["contacts_by_bill"] == {b[0]: 2} and eli["contacts_other"] == 1
    assert members["Vera Viewer"]["note_bill_ids"] == [b[2]]  # not the private or old note
    assert members["Pat Lobbyist"]["position_bill_ids"] == []
    (unassigned,) = [r for r in rows if r["kind"] == "unassigned"]
    assert unassigned["bill_ids"] == sorted(x for x in b if x != b[5])
    # Never on a client's row, which a client guest could read.
    assert rows_of(data.conn, data.workspace, data.client, "team") is None


def test_daily_snapshot_once_a_day(data: Seed, worker: Any) -> None:
    compute_all(worker, NOW)
    cur = data.conn.cursor()

    def snap() -> list[tuple[Any, ...]]:
        cur.execute(
            "select day, client_id, stage, position, bill_count, cardinality(bill_ids)"
            " from app.ws_pipeline_daily where workspace_id = %s order by 1, 2, 3, 4",
            (data.workspace,),
        )
        return [tuple(r) for r in cur.fetchall()]

    first = snap()
    assert {r[0] for r in first} == {date(2026, 2, 2)}
    assert sum(r[4] for r in first) == 8 and all(r[4] == r[5] for r in first)
    # A later run the same Washington day writes nothing new, even after a bill moves.
    cur.execute("update core.bills set stage = 'enacted' where id = %s", (data.bills[0],))
    compute_all(worker, NOW + timedelta(minutes=10))
    assert snap() == first
    # The first run after midnight Pacific writes the next day's snapshot.
    compute_all(worker, NOW + timedelta(hours=1))
    second = [r for r in snap() if r[0] == date(2026, 2, 3)]
    assert sum(r[4] for r in second) == 8
    assert any(r[2] == "enacted" for r in second)
    # Snapshots older than two years are dropped.
    cur.execute(
        "insert into app.ws_pipeline_daily (workspace_id, client_id, day, stage, position,"
        " bill_count, bill_ids, computed_at) values (%s, null, '2023-01-01', 'introduced',"
        " 'monitor', 0, '{}', now())",
        (data.workspace,),
    )
    compute_all(worker, NOW + timedelta(hours=2))
    assert all(r[0] > date(2024, 1, 1) for r in snap())


def test_web_reads_snapshots_under_row_level_security(
    scratch: str,  # noqa: F811
    data: Seed,
    worker: Any,
) -> None:
    guest = data.user("Client Guest")
    data.member(guest, "guest", data.client)
    compute_all(worker, NOW)
    web = connect(scratch, "kestrel_web")
    try:
        cur = web.cursor()

        def clients(user: str) -> set[str | None]:
            cur.execute("select set_config('app.user_id', %s, true)", (user,))
            cur.execute("select distinct client_id from app.ws_pipeline_daily")
            out = {str(c) if c else None for (c,) in cur.fetchall()}
            cur.execute("select count(*) from app.ws_panels where panel = 'team'")
            out |= {"team"} if cur.fetchone()[0] else set()
            web.rollback()
            return out

        assert clients(data.owner) == {data.client, data.other_client, "team"}
        assert clients(guest) == {data.client}
        cur.execute("select set_config('app.user_id', %s, true)", (data.owner,))
        with pytest.raises(Exception, match="permission denied"):
            cur.execute("delete from app.ws_pipeline_daily")
        web.rollback()
    finally:
        web.close()
