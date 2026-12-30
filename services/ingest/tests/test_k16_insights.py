"""K-16 workspace dashboards (spec section 7; AGENTS.md rule 25; decision 0021): the insights job
precomputes the pipeline, this week, biggest movers, position scoreboard, stale bills, and states
(the workspace map, decision 0145) panels,
with their sources and as-of times, and members read them under row-level security."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import pytest
from k16_seed import WA, Seed, connect, one, scratch, seed  # noqa: F401  (scratch is a fixture)
from kestrel_ingest.insights.compute import compute_all, moved_forward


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


def panels(conn: Any, workspace: str, client: str | None, name: str) -> tuple[Any, Any]:
    cur = conn.cursor()
    cur.execute(
        "select rows, sources from app.ws_panels where workspace_id = %s"
        " and client_id is not distinct from %s and panel = %s",
        (workspace, client, name),
    )
    rows, sources = cur.fetchone()
    load = lambda v: json.loads(v) if isinstance(v, str) else v  # noqa: E731
    return load(rows), load(sources)


def midday() -> datetime:
    """Noon in Washington on the seed's day. The seed dates its bills by the UTC day, and the
    panels count days in Washington (rule 7); at noon there the two days are the same."""
    return datetime.combine(datetime.now(UTC).date(), time(20), UTC)


def test_panels_are_precomputed_with_sources(data: Seed, worker: Any) -> None:
    now = midday()
    today = now.date()
    acme_bill, other_bill = data.bills[0], data.bills[1]
    data.event(acme_bill, "stage.changed", {"from": "introduced", "to": "in_committee"}, today)
    data.event(other_bill, "stage.changed", {"from": "passed_origin", "to": "dead"}, today)
    backfill = one(
        data.conn,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values ('wa-wslws', %s, 'backfill', 'succeeded', 't') returning id",
        (WA,),
    )
    data.conn.cursor().execute(
        "select core.record_event(%s, 'stage.changed', 'old', %s, %s::jsonb, %s)",
        (data.bills[2], today, json.dumps({"from": "introduced", "to": "enacted"}), backfill),
    )
    hearing = one(
        data.conn,
        "insert into core.hearings (jurisdiction_id, session_id, chamber_id, starts_at, location,"
        " source_key, content_hash) values (%s, %s, 'wa-lower', %s, 'House Hearing Rm A',"
        " 'k16-h1', '\\x00') returning id",
        (WA, data.session_id, now + timedelta(days=2)),
    )
    data.conn.cursor().execute(
        "insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind)"
        " values (%s, 1, %s, 'executive_action')",
        (hearing, acme_bill),
    )
    data.conn.cursor().execute(
        "insert into core.session_cutoffs (session_id, kind, cutoff_on, label, source_url)"
        " values (%s, 'floor_origin', %s, 'Last day to pass bills out of the house of origin',"
        " 'https://leg.wa.gov/cutoffs')",
        (data.session_id, today + timedelta(days=3)),
    )
    model = one(
        data.conn,
        "insert into ml.models (name, version, trained_at) values ('m1', 't', now()) returning id",
    )
    for days_ago, value in ((8, 0.2), (0, 0.5)):
        data.conn.cursor().execute(
            "insert into ml.predictions (bill_id, model_id, as_of, target, value)"
            " values (%s, %s, %s, 'enact', %s)",
            (acme_bill, model, today - timedelta(days=days_ago), value),
        )

    totals = compute_all(worker, now)
    assert totals["workspaces"] == 1
    # Two clients, twelve panels each: the six of K-16, attention, cutoffs, and districts (K-238,
    # K-239), votes and sponsors (K-240), and allies (K-244); and the team panel on the
    # workspace's own row (K-242).
    assert totals["panels"] == 25

    cur = data.conn.cursor()
    cur.execute(
        "select client_id, sum(bill_count), sum(moved_this_week),"
        " array_agg(b) filter (where b is not null)"
        " from app.ws_pipeline left join lateral unnest(moved_bill_ids) b on true"
        " where workspace_id = %s group by client_id",
        (data.workspace,),
    )
    by_client = {str(r[0]): (int(r[1]), int(r[2]), r[3]) for r in cur.fetchall()}
    assert by_client[data.client][:2] == (25, 1)
    assert [str(b) for b in by_client[data.client][2]] == [acme_bill]
    assert by_client[data.other_client][:2] == (25, 0)
    cur.execute(
        "select sum(cardinality(bill_ids)) from app.ws_pipeline where workspace_id = %s",
        (data.workspace,),
    )
    assert cur.fetchone()[0] == 50  # every count has its bills

    week, sources = panels(data.conn, data.workspace, data.client, "this_week")
    # Cutoffs moved to their own panel (K-238); this week holds the hearings, with their day.
    assert [r["kind"] for r in week] == ["vote"]
    assert week[0]["bill_id"] == acme_bill
    assert (
        week[0]["abbr"] == "wa" and week[0]["day"] == (now + timedelta(days=2)).date().isoformat()
    )
    cut, _ = panels(data.conn, data.workspace, data.client, "cutoffs")
    assert [(r["kind"], r["cutoff_kind"], r["days_left"]) for r in cut] == [
        ("upcoming", "floor_origin", 3)
    ]
    # The floor cutoff binds the client's bills not yet past their house of origin.
    acme = [i for i in range(50) if i % 2 == 0 and i % 5 in (0, 1, 2)]
    assert cut[0]["risk_bill_ids"] == sorted(data.bills[i] for i in acme if i % 4 == 0)
    assert cut[0]["other_bill_ids"] == sorted(data.bills[i] for i in acme if i % 4 == 2)
    assert cut[0]["threat_bill_ids"] == []
    assert [s["adapter"] for s in sources] == ["wa-wslws"]
    assert sources[0]["as_of"]

    movers, msources = panels(data.conn, data.workspace, data.client, "movers")
    assert [m["bill_id"] for m in movers] == [acme_bill]
    assert movers[0]["change"] == pytest.approx(0.3)
    assert msources[0]["adapter"] == "ml.predictions"
    assert panels(data.conn, data.workspace, data.other_client, "movers") == ([], [])

    score, _ = panels(data.conn, data.workspace, data.client, "scoreboard")
    support = next(r for r in score if r["position"] == "support")
    assert support["moved_bill_ids"] == [acme_bill]

    stale, _ = panels(data.conn, data.workspace, data.client, "stale")
    assert stale and all(r["days"] > 21 for r in stale)
    assert {r["identifier"] for r in stale} == {"HB 1022", "HB 1024", "HB 1026", "HB 1028"}

    # The map's panel: one row per legislature and position, its bills and the ones that moved.
    states, ssources = panels(data.conn, data.workspace, data.client, "states")
    assert {r["abbr"] for r in states} == {"wa"}
    assert all(r["name"] for r in states)
    assert sum(len(r["bill_ids"]) for r in states) == 25
    assert [b for r in states for b in r["moved_bill_ids"]] == [acme_bill]
    assert next(r for r in states if r["position"] == "support")["moved_bill_ids"] == [acme_bill]
    assert ssources == sources

    # Recomputing replaces the rows; nothing piles up. The day's pipeline snapshot is written
    # once, so the second run the same day writes none (K-242, decision 0318).
    assert compute_all(worker, now) == {**totals, "daily_rows": 0}


def test_no_stale_bills_while_the_biennium_is_between_sessions(data: Seed, worker: Any) -> None:
    """Decision 0107: once the biennium has dated regular sessions, it is in session only
    through them, so a carryover bill is not stale in the interim."""
    now = midday()
    today = now.date()
    cur = data.conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, parent_id, identifier, name, kind,"
        " bill_numbering, start_date, end_date) values (%s, %s, 'k16-regular',"
        " 'Regular Session', 'regular', false, %s, %s) returning id",
        (WA, data.session_id, today - timedelta(days=200), today - timedelta(days=100)),
    )
    child = cur.fetchone()[0]
    compute_all(worker, now)
    assert panels(data.conn, data.workspace, data.client, "stale")[0] == []

    # The next regular session meets today: the same bills are stale again.
    cur.execute(
        "update core.sessions set start_date = %s, end_date = %s where id = %s",
        (today - timedelta(days=40), today + timedelta(days=20), child),
    )
    compute_all(worker, now)
    stale, _ = panels(data.conn, data.workspace, data.client, "stale")
    assert {r["identifier"] for r in stale} == {"HB 1022", "HB 1024", "HB 1026", "HB 1028"}


def test_a_cutoff_stays_ahead_until_its_day_ends_in_washington(data: Seed, worker: Any) -> None:
    """Rule 7: at 4:30 p.m. Pacific on February 17, 2026, it is already February 18 in UTC.
    That day's 5 p.m. House of Origin Cutoff is still ahead, so it stays among the upcoming
    cutoffs (K-238: the cutoffs panel, 14 days ahead), and yesterday's is a missed one."""
    now = datetime(2026, 2, 18, 0, 30, tzinfo=UTC)
    cur = data.conn.cursor()
    for kind, on in (
        ("policy_committee_origin", date(2026, 2, 16)),  # yesterday in Washington
        ("floor_origin", date(2026, 2, 17)),  # today in Washington, tomorrow in UTC
        ("policy_committee_opposite", date(2026, 2, 23)),  # the last day of the week
        ("fiscal_committee_opposite", date(2026, 2, 24)),  # a week away
    ):
        cur.execute(
            "insert into core.session_cutoffs (session_id, kind, cutoff_on, label, source_url)"
            " values (%s, %s, %s, %s, 'https://leg.wa.gov/cutoffs')",
            (data.session_id, kind, on, kind),
        )
    compute_all(worker, now)
    cut, _ = panels(data.conn, data.workspace, data.client, "cutoffs")
    assert [(r["on"], r["label"], r["days_left"]) for r in cut if r["kind"] == "upcoming"] == [
        ("2026-02-17", "floor_origin", 0),
        ("2026-02-23", "policy_committee_opposite", 6),
        ("2026-02-24", "fiscal_committee_opposite", 7),
    ]
    # Yesterday's policy committee cutoff: the client's bills still in committee missed it.
    missed = [r for r in cut if r["kind"] == "missed"]
    assert {r["on"] for r in missed} == {"2026-02-16"}
    assert sorted(r["bill_id"] for r in missed) == sorted(
        data.bills[i] for i in range(0, 50, 2) if i % 5 in (0, 1)
    )


def test_members_read_panels_under_row_level_security(
    scratch: str,  # noqa: F811
    data: Seed,
    worker: Any,
) -> None:
    guest, outsider = data.user("Client Guest"), data.user("Someone Else")
    data.member(guest, "guest", data.client)
    compute_all(worker)
    web = connect(scratch, "kestrel_web")
    try:
        cur = web.cursor()

        def seen(user: str) -> tuple[set[tuple[str | None, str]], set[str | None]]:
            cur.execute("select set_config('app.user_id', %s, true)", (user,))
            cur.execute("select client_id, panel from app.ws_panels")
            panel_rows = {(str(c) if c else None, p) for c, p in cur.fetchall()}
            cur.execute("select distinct client_id from app.ws_pipeline")
            pipeline_clients = {str(c) if c else None for (c,) in cur.fetchall()}
            web.rollback()
            return panel_rows, pipeline_clients

        names = (
            "pipeline", "this_week", "movers", "scoreboard", "stale", "states", "fiscal",
            "attention", "cutoffs", "districts", "votes", "sponsors", "allies",
        )  # fmt: skip
        owner_panels, owner_clients = seen(data.owner)
        # Twelve panels per client, the fiscal roll-up (K-66) per client and for the workspace, and
        # the team panel (K-242) for the workspace only.
        assert len(owner_panels) == 28
        assert (None, "fiscal") in owner_panels
        assert (None, "team") in owner_panels
        assert owner_clients == {data.client, data.other_client}
        assert seen(guest) == ({(data.client, p) for p in names}, {data.client})
        assert seen(outsider) == (set(), set())
        # The web role cannot write the precomputed tables.
        cur.execute("select set_config('app.user_id', %s, true)", (data.owner,))
        with pytest.raises(Exception, match="permission denied"):
            cur.execute("delete from app.ws_panels")
        web.rollback()
    finally:
        web.close()


def test_forward_moves() -> None:
    assert moved_forward({"from": "introduced", "to": "in_committee"})
    assert not moved_forward({"from": "passed_origin", "to": "dead"})
    assert not moved_forward({"from": "passed_both", "to": "passed_origin"})
    assert not moved_forward({})
