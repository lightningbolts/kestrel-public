"""K-240 (decision 0316): the workspace dashboard's recorded-votes and sponsor-strength panels,
precomputed by the insights job."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from k16_seed import WA, Seed, connect, one, scratch, seed  # noqa: F401  (scratch is a fixture)
from kestrel_ingest.insights import votes as vote_panel
from kestrel_ingest.insights.compute import compute_all

# Noon in Washington on Tuesday, February 3, 2026.
NOW = datetime(2026, 2, 3, 20, 0, tzinfo=UTC)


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


def panel(conn: Any, workspace: str, client: str | None, name: str) -> Any:
    cur = conn.cursor()
    cur.execute(
        "select rows from app.ws_panels where workspace_id = %s"
        " and client_id is not distinct from %s and panel = %s",
        (workspace, client, name),
    )
    (rows,) = cur.fetchone()
    return json.loads(rows) if isinstance(rows, str) else rows


def person(data: Seed, name: str, party: str, chamber: str = "wa-lower") -> str:
    pid = str(
        one(
            data.conn,
            "insert into core.people (full_name, sort_name) values (%s, %s) returning id",
            (name, name),
        )
    )
    data.conn.cursor().execute(
        "insert into core.person_roles (person_id, chamber_id, party, start_date)"
        " values (%s, %s, %s, '2025-01-13')",
        (pid, chamber, party),
    )
    return pid


def roll_call(data: Seed, bill: str, on: str, kind: str, result: str, casts: list[tuple[str, str]],
              direction: int | None = None, record: str = "roll_call") -> str:  # fmt: skip
    vid = str(
        one(
            data.conn,
            "insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion,"
            " motion_kind, direction, threshold, record_kind, result, source_key)"
            " values (%s, 'wa-lower', %s, %s, 'Final passage', %s, %s, 'majority_elected',"
            " %s, %s, %s) returning id",
            (data.session_id, bill, on, kind, direction, record, result, f"k240-{uuid.uuid4()}"),
        )
    )
    for pid, position in casts:
        data.conn.cursor().execute(
            "insert into core.vote_casts (vote_id, person_id, name_raw, position)"
            " values (%s, %s, 'x', %s)",
            (vid, pid, position),
        )
    return vid


def test_which_way_a_vote_went() -> None:
    assert vote_panel.went_our_way("support", "pass", "passage", None) is True
    assert vote_panel.went_our_way("support", "fail", "passage", None) is False
    assert vote_panel.went_our_way("oppose", "pass", "passage", None) is False
    assert vote_panel.went_our_way("strong_oppose", "fail", "committee", None) is True
    # A motion whose Aye stops the bill (direction -1) reverses it.
    assert vote_panel.went_our_way("support", "pass", "other", -1) is False
    # No side, no result, or an amendment with no direction: unknown.
    assert vote_panel.went_our_way("monitor", "pass", "passage", None) is None
    assert vote_panel.went_our_way("support", None, "passage", None) is None
    assert vote_panel.went_our_way("support", "pass", "amendment", None) is None


def test_votes_panel(data: Seed, worker: Any) -> None:
    support, oppose = data.bills[0], data.bills[1]  # Acme support; Basin oppose
    d = [person(data, f"Dem {i}", "Democratic") for i in range(5)]
    r = [person(data, f"Rep {i}", "Republican") for i in range(4)]
    # 6 to 3: one Republican crossed to Aye. Close is a margin of 3 or less.
    six_three = [(p, "aye") for p in d] + [(r[0], "aye")] + [(p, "nay") for p in r[1:]]
    close = roll_call(data, support, "2026-02-02", "passage", "pass", six_three)
    # The oppose bill failed in committee by 5 to 0, with one excused.
    lost = roll_call(data, oppose, "2026-01-30", "committee", "fail",
                     [(p, "nay") for p in d] + [(r[0], "excused")])  # fmt: skip
    # Older than 7 days, a voice vote, and a committee report: none listed.
    roll_call(data, support, "2026-01-20", "passage", "pass", [(d[0], "aye")])
    roll_call(data, support, "2026-02-02", "passage", "pass", [], record="voice")
    roll_call(data, support, "2026-02-02", "committee", "pass", [(d[0], "do_pass")],
              record="committee_report")  # fmt: skip

    compute_all(worker, NOW)

    acme = panel(data.conn, data.workspace, data.client, "votes")
    assert [v["vote_id"] for v in acme] == [close]
    v = acme[0]
    assert (v["ayes"], v["nays"], v["margin"], v["close"], v["result"]) == (6, 3, 3, True, "pass")
    assert v["our_way"] is True and v["bill_id"] == support and v["identifier"] == "HB 1000"
    assert v["split_count"] == 1
    assert v["splits"] == [
        {"person_id": r[0], "name": "Rep 0", "party": "Republican", "position": "aye"}
    ]

    basin = panel(data.conn, data.workspace, data.other_client, "votes")
    assert [x["vote_id"] for x in basin] == [lost]
    assert (basin[0]["ayes"], basin[0]["nays"], basin[0]["close"]) == (0, 5, False)
    assert basin[0]["our_way"] is True  # an oppose bill that failed went our way
    assert basin[0]["split_count"] == 0


def test_joint_committee_party_and_empty_roll_call(data: Seed, worker: Any) -> None:
    support = data.bills[0]
    d = [person(data, f"Dem {i}", "Democratic") for i in range(3)]
    r = [person(data, f"Rep {i}", "Republican") for i in range(2)]
    # A senator on a joint committee whose roll call is filed under the House: the party still
    # comes from the senator's own role, so the crossing is seen.
    data.conn.cursor().execute(
        "insert into core.chambers (id, jurisdiction_id, kind, name, member_title)"
        " values ('wa-upper', %s, 'upper', 'Senate', 'Senator') on conflict do nothing",
        (WA,),
    )
    senator = person(data, "Sen Rep", "Republican", chamber="wa-upper")
    casts = [(p, "aye") for p in d] + [(senator, "aye")] + [(p, "nay") for p in r]
    joint = roll_call(data, support, "2026-02-02", "committee", "pass", casts)
    # A roll call posted before its casts: no tally, so not close.
    empty = roll_call(data, support, "2026-02-01", "passage", "pass", [])

    compute_all(worker, NOW)

    rows = {v["vote_id"]: v for v in panel(data.conn, data.workspace, data.client, "votes")}
    assert rows[joint]["splits"] == [
        {"person_id": senator, "name": "Sen Rep", "party": "Republican", "position": "aye"}
    ]
    assert (rows[empty]["ayes"], rows[empty]["nays"], rows[empty]["close"]) == (0, 0, False)


def test_sponsors_panel(data: Seed, worker: Any) -> None:
    cur = data.conn.cursor()
    cur.execute(
        "insert into ml.dashboard_panels (scope, panel, jurisdiction_id, computed_at, facts)"
        " values ('wa', 'makeup', %s, now(), %s::jsonb)",
        (WA, json.dumps({"control": {"wa-lower": {"name": "House", "majority": "Democratic"}}})),
    )
    dem = person(data, "Rep. Alvarez", "Democratic")
    rep = person(data, "Rep. Brooks", "Republican")
    rep2 = person(data, "Rep. Chen", "Republican")

    def sponsor(bill: str, pid: str, kind: str, ordinal: int) -> None:
        cur.execute(
            "insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)"
            " values (%s, %s, 'x', %s, %s)",
            (bill, pid, kind, ordinal),
        )

    support = data.bills[0]  # Acme support, introduced
    amended = data.bills[3]  # Basin support if amended, passed origin
    # Acme's support bill: a Democratic prime, a Republican and a Democratic cosponsor.
    sponsor(support, dem, "primary", 1)
    sponsor(support, rep, "cosponsor", 2)
    sponsor(support, person(data, "Rep. Diaz", "Democratic"), "cosponsor", 3)
    # Basin's bill: all Republicans, the minority.
    sponsor(amended, rep, "primary", 1)
    sponsor(amended, rep2, "cosponsor", 2)
    # Rep. Brooks's other bills this session: one past the House, two not.
    sponsor(data.bills[4], rep, "primary", 1)  # in_second_chamber
    sponsor(data.bills[5], rep, "primary", 1)  # introduced
    sponsor(data.bills[7], rep, "primary", 1)  # passed_committee

    compute_all(worker, NOW)

    acme = panel(data.conn, data.workspace, data.client, "sponsors")
    row = next(r for r in acme if r["bill_id"] == support)
    assert row["majority_party"] == "Democratic" and row["chamber"]
    assert row["prime"]["person_id"] == dem and row["prime"]["majority"] is True
    assert (row["prime"]["sponsored"], row["prime"]["passed"]) == (1, 0)
    assert (row["cosponsors"], row["majority_cosponsors"], row["minority_only"]) == (2, 1, False)
    # Only open support bills: Acme's monitor bill (bills[2]) is not listed.
    assert {r["bill_id"] for r in acme} <= {data.bills[0], data.bills[4]}
    assert data.bills[2] not in {r["bill_id"] for r in acme}

    basin = panel(data.conn, data.workspace, data.other_client, "sponsors")
    b = next(r for r in basin if r["bill_id"] == amended)
    assert b["minority_only"] is True and basin[0]["bill_id"] == amended  # flagged rows first
    assert b["prime"]["person_id"] == rep and b["prime"]["majority"] is False
    # Brooks is prime on four bills; bills[3] (passed_origin) and [4] passed the House.
    assert (b["prime"]["sponsored"], b["prime"]["passed"]) == (4, 2)
