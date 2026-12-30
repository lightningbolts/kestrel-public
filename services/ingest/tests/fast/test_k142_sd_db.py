"""K-142 South Dakota live runner against a scratch database (decision 0149, section 1).

Every response is recorded (tests/fixtures/sd_legislature, see test_k142_sd_parse). The poll
serves the recorded BillStatus payload cut down to the eight bills whose details, versions and
roll calls were recorded. The "before" side of the change test is the same payload with every
action from February 6, 2026 on taken out, and the versions printed from then on left out: the
Legislature keeps no history, so the earlier state is made from the recorded one. No test calls
the site (rule 14).
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.sd_legislature import parse as p
from kestrel_ingest.adapters.sd_legislature.live import ensure_sd, run_live
from kestrel_ingest.adapters.sd_legislature.record import fixture_name
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "sd_legislature"
RECORDED = ["HB 1001", "HB 1077", "HC 8001", "HR 7001", "SB 3", "SB 6", "SCR 601", "SJR 501"]
IN_SESSION = datetime(2026, 2, 20, 18, 0, tzinfo=UTC)  # noon in Pierre
CUT = date(2026, 2, 6)


def body(url: str) -> bytes:
    return gzip.decompress((FIXTURES / fixture_name(url)).read_bytes())


def recorded_bills() -> list[dict[str, Any]]:
    bills = {p.bill_key(b): b for b in p.parse_bill_status(body(p.bill_status_url(71)))}
    return [bills[k] for k in RECORDED]


def serve(cut: date | None = None) -> ReplayHttp:
    """The recorded responses, as they stood before `cut` when it is given."""
    bills = recorded_bills()
    routes = {p.sessions_url(): Recorded(body(p.sessions_url()))}
    if cut is not None:
        bills = [
            {**b, "ActionLogs": [a for a in b["ActionLogs"] if p.local_date(a["ActionDate"]) < cut]}
            for b in bills
        ]
        bills = [b for b in bills if b["ActionLogs"]]
    routes[p.bill_status_url(71)] = Recorded(json.dumps(bills).encode())
    for bill in recorded_bills():
        bill_id = int(bill["BillId"])
        routes[p.bill_url(bill_id)] = Recorded(body(p.bill_url(bill_id)))
        versions = json.loads(body(p.versions_url(bill_id)))
        if cut is not None:
            versions = [v for v in versions if p.local_date(v["DocumentDate"]) < cut]
        routes[p.versions_url(bill_id)] = Recorded(json.dumps(versions).encode())
        for vote in p.vote_ids(bill):
            routes[p.vote_url(vote)] = Recorded(body(p.vote_url(vote)))
    return ReplayHttp(routes)


def open_session(conn: Any) -> None:
    """South Dakota's 2026 session as Open States dates it: in session from January 13 to
    March 31."""
    ensure_sd(conn, p.current_session(p.parse_sessions(body(p.sessions_url()))))
    conn.cursor().execute(
        "update core.sessions set start_date = '2026-01-13', end_date = '2026-03-31'"
        " where jurisdiction_id = %s and identifier = '2026'",
        (p.SD,),
    )
    conn.commit()


def events(conn: Any) -> int:
    return count(conn, "select count(*) from core.bill_events")


def test_a_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    open_session(conn)
    http = serve()
    result = run_live(conn, http, store, now=IN_SESSION)
    assert_silent_backfill(conn, result)
    assert events(conn) == 0
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", p.SD) == 8
    # Raw first (rule 3): the poll and every bill payload have a raw_objects row.
    raws = count(conn, "select count(*) from ingest.raw_objects where source = %s", p.SOURCE)
    assert raws == len(set(http.urls))
    assert count(conn, "select count(*) from core.votes") == 25
    cursor = load_cursor(conn, p.SOURCE, p.SD).value
    assert cursor["session"] == "2026" and cursor["backfill"] is None
    assert sorted(cursor["bills"]) == RECORDED


def test_an_unchanged_poll_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    open_session(conn)
    run_live(conn, serve(), store, now=IN_SESSION)
    raws = count(conn, "select count(*) from ingest.raw_objects")
    http = serve()
    again = run_live(conn, http, store, now=IN_SESSION.replace(minute=5))
    assert again is not None and again.status == "succeeded"
    # One request (Sessions is read once a day), nothing stored, nothing parsed (rule 4).
    assert http.urls == [p.bill_status_url(71)]
    assert again.counts["unchanged_polls"] == 1
    assert count(conn, "select count(*) from ingest.raw_objects") == raws
    assert_idempotent(conn, again)


def test_the_same_payloads_twice_write_no_events(conn: Any, store: LocalRawStore) -> None:
    """Idempotency: forget what the cursor committed, so every bill is fetched and committed
    again as a live run, and nothing is new."""
    open_session(conn)
    run_live(conn, serve(), store, now=IN_SESSION)
    cursor = load_cursor(conn, p.SOURCE, p.SD).value
    save_cursor(conn, p.SOURCE, p.SD, Cursor({**cursor, "bills": {}, "status_sha": None}))
    again = run_live(conn, serve(), store, now=IN_SESSION.replace(minute=5))
    assert again is not None and again.counts["bills_changed"] == 8
    assert again.counts["unchanged"] == 8 and again.counts["changed"] == 0
    assert_idempotent(conn, again)
    assert events(conn) == 0


def test_a_before_and_after_pair_writes_exactly_the_new_events(
    conn: Any, store: LocalRawStore
) -> None:
    open_session(conn)
    first = run_live(conn, serve(CUT), store, now=datetime(2026, 2, 6, 6, 0, tzinfo=UTC))
    assert_silent_backfill(conn, first)
    after = run_live(conn, serve(), store, now=IN_SESSION)
    assert after is not None
    # Five bills have actions from February 6 on; HC 8001, HR 7001 and SCR 601 do not, and are
    # not fetched again. One action.added per new action (9, 6, 19, 3 and 2), one vote.recorded
    # per new roll call, the stage moves that the new actions cause, and the versions printed
    # from then on.
    assert after.counts["bills_changed"] == 5
    assert_changes(conn, after, EXPECTED)


def _events(bill: str, **n: int) -> list[tuple[str, str]]:
    return [(bill, kind.replace("_", ".", 1)) for kind, k in n.items() for _ in range(k)]


EXPECTED = [
    *_events("HB 1001", action_added=9, bill_enacted=1, hearing_scheduled=1, stage_changed=5,
             version_added=1, vote_recorded=3),
    *_events("HB 1077", action_added=6, bill_vetoed=1, stage_changed=2, version_added=1,
             vote_recorded=1),
    *_events("SB 3", action_added=19, bill_enacted=1, hearing_scheduled=2, stage_changed=5,
             version_added=3, vote_recorded=7),
    # Recalled from committee after its 41st-day deferral, heard again, and tabled.
    *_events("SB 6", action_added=3, hearing_scheduled=1, vote_recorded=2),
    # Passed the Senate in January; deferred to the 41st day in the House on February 25.
    *_events("SJR 501", action_added=2, hearing_scheduled=1, stage_changed=1, vote_recorded=1),
]  # fmt: skip


def test_the_budget_leaves_bills_for_the_next_run(conn: Any, store: LocalRawStore) -> None:
    """In session a run stops fetching bills after its time budget; the next run, on the same
    body, does the rest, and the two write what one run would."""
    open_session(conn)
    run_live(conn, serve(CUT), store, now=datetime(2026, 2, 6, 6, 0, tzinfo=UTC))
    ticks = iter([0.0, 0.0])  # the start, then one bill; every later check is over
    short = run_live(conn, serve(), store, now=IN_SESSION, clock=lambda: next(ticks, 1000.0))
    assert short is not None and short.counts["bills_left"] == 4
    rest = run_live(conn, serve(), store, now=IN_SESSION.replace(minute=5))
    assert rest is not None and rest.counts["bills_changed"] == 4
    assert rest.counts["bills_left"] == 0
    both = sorted(run_events(conn, short.run_id) + run_events(conn, rest.run_id))
    assert both == sorted(EXPECTED)
    # Then the body is done: a third poll is one request and writes nothing.
    http = serve()
    third = run_live(conn, http, store, now=IN_SESSION.replace(minute=10))
    assert third is not None and third.counts["unchanged_polls"] == 1


def test_out_of_session_runs_at_its_idle_pace(conn: Any, store: LocalRawStore) -> None:
    open_session(conn)
    summer = datetime(2026, 6, 1, 15, 0, tzinfo=UTC)
    assert run_live(conn, serve(), store, now=summer) is not None
    assert run_live(conn, serve(), store, now=summer.replace(minute=2)) is None
    assert run_live(conn, serve(), store, now=summer.replace(day=2)) is not None
