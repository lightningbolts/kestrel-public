"""K-135 Nevada fast adapter against a scratch database (decision 0184).

Every payload was recorded once from NELIS (tests/fixtures/nv_nelis); the change pair is a
recorded page and the same page cut to an earlier day (`nv_nelis_fixtures.as_of`). No test
calls the live site (rule 14).

Checked here: a first run is a silent backfill that resumes when stopped; the same payloads
twice write no events; a before and after pair writes exactly the expected events within one
run; an unchanged bill costs one request; the trees are stored raw only when they change; the
placeholder roll call is not stored; and a tree of another shape fails the run.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest
from kestrel_ingest.adapters.nv_nelis import endpoints
from kestrel_ingest.adapters.nv_nelis.live import run_live
from kestrel_ingest.adapters.nv_nelis.parse import NV, SOURCE, ShapeChanged
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline import precedence
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast.kit import (
    Recorded,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)
from fast.nv_nelis_fixtures import KEYS, SLUG, routes

ALL = sorted(KEYS)
APR14 = datetime(2025, 4, 15, 4, 0, tzinfo=UTC)  # 9 PM Pacific, April 14
APR15 = datetime(2025, 4, 16, 4, 0, tzinfo=UTC)  # 9 PM Pacific, April 15
NOV26 = datetime(2026, 11, 27, 4, 0, tzinfo=UTC)


def seed(conn: Any) -> None:
    """Nevada, its houses, and the 2025 session as the Open States loader stores it."""
    ensure_state(conn, "nv")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '83', '2025 Regular Session', 'regular', true,"
        " '2025-02-03', '2025-06-02') on conflict do nothing",
        (NV,),
    )
    conn.commit()


def run(conn: Any, http: Any, store: LocalRawStore, now: datetime, **kw: Any) -> Any:
    return run_live(conn, http, store, now=now, slug=SLUG, **kw)


def test_nevada_is_a_fast_adapter_and_its_states_primary_source() -> None:
    assert precedence.primary_source(NV) == SOURCE


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    first = run(conn, routes(ALL), store, NOV26)
    assert_silent_backfill(conn, first)
    assert first.counts["changed"] == len(ALL)
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", NV) == 14
    # Raw first (rule 3): both trees and every part of every bill have a raw_objects row.
    raw = count(conn, "select count(*) from ingest.raw_objects where run_id = %s", first.run_id)
    assert raw == first.counts["requests"] == first.counts["fetched"] + 2
    value = load_cursor(conn, SOURCE, NV).value
    assert value["backfill_open"] is False and value["pending"] == []
    assert sorted(int(k) for k in value["seen"]) == sorted(KEYS.values())


def test_stored_bills_match_the_source(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, routes(ALL), store, NOV26)
    cur = conn.cursor()
    cur.execute(
        "select identifier, stage, origin_chamber_id from core.bills where jurisdiction_id = %s"
        " order by identifier",
        (NV,),
    )
    stages = {r[0]: (r[1], r[2]) for r in cur.fetchall()}
    conn.commit()
    assert stages["AB 1"] == ("enacted", "nv-lower")
    assert stages["AB 44"] == ("vetoed", "nv-lower")
    assert stages["AB 100"][0] == "dead"  # the session has ended
    assert stages["SB 2"] == ("dead", "nv-upper")
    assert stages["AR 1"][0] == "passed_origin"
    # Vote sums: every stored roll call's casts equal its counts; the placeholder is not stored.
    cur.execute(
        "select v.counts_match, (v.reported_counts ->> 'yea')::int,"
        " (v.reported_counts ->> 'nay')::int,"
        " (select count(*) from core.vote_casts c where c.vote_id = v.id and c.position = 'aye'),"
        " (select count(*) from core.vote_casts c where c.vote_id = v.id and c.position = 'nay')"
        " from core.votes v join core.bills b on b.id = v.bill_id where b.jurisdiction_id = %s",
        (NV,),
    )
    rows = cur.fetchall()
    conn.commit()
    assert len(rows) == 16  # AB 44 has 3, AJR 1 has 1, six more bills have 2 each
    assert all(r[0] is True and r[1] == r[3] and r[2] == r[4] for r in rows), rows


def test_the_same_payloads_twice_write_no_new_events(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, routes(ALL), store, NOV26)
    # An unchanged walk: one overview request per bill, nothing stored, nothing written.
    http = routes(ALL)
    again = run(conn, http, store, NOV26.replace(day=28))
    assert_idempotent(conn, again)
    assert again.counts["requests"] == 2 + len(ALL)
    assert again.counts["unchanged"] == len(ALL) and again.counts["changed"] == 0
    assert (
        count(conn, "select count(*) from ingest.raw_objects where run_id = %s", again.run_id) == 0
    )
    # The cursor lost its digests: every bill is fetched and committed again from the same
    # payloads, and still no event is written.
    value = load_cursor(conn, SOURCE, NV).value
    save_cursor(conn, SOURCE, NV, Cursor({**value, "seen": {}}))
    third = run(conn, routes(ALL), store, NOV26.replace(day=29))
    assert_idempotent(conn, third)
    assert third.counts["unchanged"] == len(ALL)  # committed, found equal


def test_a_day_of_floor_action_is_one_change(conn: Any, store: LocalRawStore) -> None:
    """AB 1 on April 14, 2025, then April 15: third reading and passage in the Assembly, and
    the Senate receives it."""
    seed(conn)
    first = run(conn, routes(["AB 1"], as_of={"AB 1": date(2025, 4, 14)}), store, APR14)
    assert_silent_backfill(conn, first)
    after = run(conn, routes(["AB 1"], as_of={"AB 1": date(2025, 4, 15)}), store, APR15)
    assert_changes(
        conn,
        after,
        [("AB 1", "action.added")] * 5
        + [("AB 1", "stage.changed")] * 2
        + [("AB 1", "vote.recorded")],
    )
    cur = conn.cursor()
    cur.execute("select stage from core.bills where identifier = 'AB 1'")
    assert cur.fetchone()[0] == "in_second_chamber"
    conn.commit()
    # Within the 1 hour target: the run that read the changed page wrote the events.
    assert run_events(conn, after.run_id)


def test_a_stopped_backfill_resumes_and_stays_a_backfill(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    part = run(conn, routes(ALL), store, NOV26, budget=5)
    assert_silent_backfill(conn, part)
    value = load_cursor(conn, SOURCE, NV).value
    assert value["backfill_open"] is True and len(value["pending"]) == len(ALL) - 5
    rest = run(conn, routes(ALL), store, NOV26.replace(hour=5))
    assert_silent_backfill(conn, rest)
    assert rest.counts["bills_read"] == len(ALL) - 5
    assert load_cursor(conn, SOURCE, NV).value["backfill_open"] is False
    live = run(conn, routes(ALL), store, NOV26.replace(day=28, hour=6))  # a day after `rest`
    assert_idempotent(conn, live)
    assert (
        count(conn, "select count(*) from ingest.runs where id = %s and kind = 'live'", live.run_id)
        == 1
    )


def test_a_new_bill_is_read_first_and_alerts(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, routes(["AB 1", "SB 10"]), store, NOV26)
    live = run(conn, routes(["AB 1", "SB 10", "AR 1"]), store, NOV26.replace(day=28))
    assert live is not None and live.counts["changed"] == 1
    events = run_events(conn, live.run_id)
    assert ("AR 1", "bill.introduced") in events
    assert all(bill == "AR 1" for bill, _ in events)


def test_out_of_session_the_runner_is_due_once_a_day(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, routes(ALL), store, NOV26)
    assert run(conn, routes(ALL), store, NOV26.replace(minute=2)) is None


def test_a_tree_of_another_shape_fails_the_run(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    http = routes(ALL)
    http.routes[endpoints.tree(SLUG, endpoints.TREE_NODES["senate"])] = Recorded(b"<html>")
    with pytest.raises(ShapeChanged):
        run(conn, http, store, NOV26)
    assert count(conn, "select count(*) from core.bills") == 0
    assert count(conn, "select count(*) from ingest.runs where status = 'failed'") == 1


# --- K-290: stored roll calls are read back, and prefiling walks an hourly pass (decision 0368) ---


def stored_objects(conn: Any, run_id: int) -> int:
    return count(conn, "select count(*) from ingest.raw_objects where run_id = %s", run_id)


def test_k290_a_changed_bill_reads_its_roll_calls_back_from_the_raw_store(
    conn: Any, store: LocalRawStore
) -> None:
    """Every bill's Overview changes (a new history row after its votes) and nothing else does.
    Before K-290 the run fetched and stored again each of the 17 member lists under the 14
    bills, the placeholder of SB 2 among them: 70 requests, 68 stored objects. Now the 16 real
    roll calls are read back from the raw store and the placeholder is not read: 53 and 51."""
    seed(conn)
    first = run(conn, routes(ALL), store, NOV26)
    assert first.counts["requests"] == 2 + 14 * 3 + 9 + 16  # trees, 3 tabs, 9 panels, 16 lists
    http = routes(ALL)
    for url, rec in list(http.routes.items()):
        if "selectedTab=Overview" in url:
            http.routes[url] = Recorded(rec.body + b"\n<!-- a later row -->", rec.media_type)
    again = run(conn, http, store, NOV26.replace(day=28))
    assert_idempotent(conn, again)  # the votes and the history parse as before
    assert again.counts["roll_calls_reused"] == 16
    assert not any("GetBillVoteMembers" in u for u in http.urls)
    assert again.counts["requests"] == 2 + 14 * 3 + 9 == 53
    assert stored_objects(conn, again.run_id) == 14 * 3 + 9 == 51


def test_k290_a_roll_call_missing_from_the_raw_store_is_fetched(
    conn: Any, store: LocalRawStore, tmp_path: Any
) -> None:
    """A stored copy that cannot be read is fetched again, and stored."""
    seed(conn)
    run(conn, routes(["AB 44"]), store, NOV26)
    empty = LocalRawStore(tmp_path / "empty")
    http = routes(["AB 44"])
    for url, rec in list(http.routes.items()):
        if "selectedTab=Overview" in url:
            http.routes[url] = Recorded(rec.body + b"\n<!-- a later row -->", rec.media_type)
    again = run(conn, http, empty, NOV26.replace(day=28))
    assert_idempotent(conn, again)
    assert sum("GetBillVoteMembers" in u for u in http.urls) == 3
    assert "roll_calls_reused" not in again.counts


def test_k290_prefiling_walks_an_hourly_pass(
    conn: Any, store: LocalRawStore, monkeypatch: Any
) -> None:
    """Before the session convenes, with its prefiled bills in core, a run read every bill:
    production's 190 prefiled bills of the 2027 session cost 192 requests every 5 minutes to
    find nothing changed. A run now reads a twelfth of them (at least `PREFILING_MIN`, 25 in
    production, so 27 requests). Here the minimum is 1 so 14 bills show it: 16 requests before,
    4 now. A new bill is still read by the first run that sees it."""
    from kestrel_ingest.adapters.nv_nelis import live

    monkeypatch.setattr(live, "PREFILING_MIN", 1)
    seed(conn)
    jan = datetime(2025, 1, 10, 20, 0, tzinfo=UTC)  # the 2025 session convenes on February 3
    some = [b for b in ALL if b != "AR 1"]
    run(conn, routes(some), store, jan)
    quiet = run(conn, routes(some), store, jan.replace(minute=5))
    assert quiet.counts["requests"] == 2 + 2 and quiet.counts["bills_read"] == 2
    assert stored_objects(conn, quiet.run_id) == 0
    new = run(conn, routes(ALL), store, jan.replace(minute=10))
    assert ("AR 1", "bill.introduced") in run_events(conn, new.run_id)
    assert new.counts["bills_read"] == 2  # AR 1, and the pass's next bill
