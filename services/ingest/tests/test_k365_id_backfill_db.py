"""K-365: the Idaho `--backfill <session>` command against a scratch database (decision 0435).

The measures are first stored as the adapter stored them before K-364: the same pages, parsed
with no floor sponsor. Their page digests are the ones the live runner keeps, because decision
0434 did not bump the digest version. The command then reads each measure of the session again
as one backfill run: the floor sponsors are written, with no event and no delivery (rule 5), and
the next live run over the same pages writes nothing.

The pages are the recorded K-155 fixtures (tests/fixtures/id_legislature), replayed as in
`fast.test_k155_id_legislature_db`. No test calls the site (rule 14).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pg8000.dbapi
import pytest
from fast.kit import assert_idempotent, assert_silent_backfill, count, run_events, run_kind
from fast.test_k155_id_legislature_db import T0, T1, T2, YEAR, fetched, http, seed, utc
from kestrel_ingest.adapters.id_legislature import live as id_live
from kestrel_ingest.adapters.id_legislature.live import (
    BackfillRefused,
    State,
    backfill_plan,
    run_live,
)
from kestrel_ingest.adapters.id_legislature.parse import ID, SOURCE, parse_bill
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot
from wa_wslws.conftest import HOST, conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FLOOR = (
    "select count(*) from core.bill_sponsors s join core.bills b on b.id = s.bill_id"
    " where b.jurisdiction_id = %s and s.kind = 'floor'"
)


def without_floor(body: bytes, year: int, number: str) -> BillSnapshot:
    """The parser as it was before K-364: no floor sponsor."""
    snap = parse_bill(body, year, number)
    kept = tuple(s for s in snap.sponsors if s.kind != "floor")
    return snap.model_copy(update={"sponsors": kept})


def stored_before_k364(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    at: Any = T2,
) -> State:
    """The first run (a silent backfill) with the pre-K-364 parser: no floor sponsor row."""
    seed(conn)
    with monkeypatch.context() as m:
        m.setattr(id_live, "parse_bill", without_floor)
        result = run_live(conn, http(at), store, now=utc(at[0]))
    assert_silent_backfill(conn, result)
    assert count(conn, FLOOR, ID) == 0
    return state(conn)


def state(db: Any) -> State:
    return State.load(load_cursor(db, SOURCE, ID).value)


def deliveries(name: str) -> int:
    """app.deliveries, read as the local superuser (the normalizer role cannot read app)."""
    admin = pg8000.dbapi.connect(host=HOST, database=name, user="kestrel", password="kestrel")
    try:
        cur = admin.cursor()
        cur.execute(
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end"  # noqa: E501
        )
        return int(cur.fetchone()[0])
    finally:
        admin.close()


def later(at: Any, days: int, hours: int = 0) -> datetime:
    return utc(at[0] + timedelta(days=days, hours=hours))


# --- the backfill ------------------------------------------------------------------------------


def test_backfill_writes_the_missing_floor_sponsors_silently(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    scratch_db: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = stored_before_k364(conn, store, monkeypatch)
    measures = sorted(before.lists[str(YEAR)])
    events = count(conn, "select count(*) from core.bill_events")
    replay = http(T2)
    result = run_live(conn, replay, store, now=later(T2, 1), backfill=YEAR)
    assert result is not None and result.status == "succeeded", result and result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    # Every measure of the session read once, the list not at all (one request a measure).
    assert fetched(replay) == measures
    assert result.counts["requests"] == len(measures)
    assert count(conn, FLOOR, ID) > 0
    # Rule 5: no event, so no delivery.
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events == 0
    assert deliveries(scratch_db) == 0
    # Rule 3: each page read is stored with its raw_objects row.
    assert count(
        conn,
        "select count(*) from ingest.raw_objects where source = %s and run_id = %s",
        SOURCE,
        result.run_id,
    ) == len(measures)
    after = state(conn)
    assert after.backfill is None
    # The live cursor keeps its place: the list, its table digest, the check time, and the page
    # digests (the same pages, so the same digests); each measure's read time moves.
    assert after.lists == before.lists and after.tables == before.tables
    assert after.checked_at == before.checked_at
    assert after.pages == before.pages
    assert all(after.fetched[k] > before.fetched[k] for k in before.fetched)


def test_the_next_live_run_writes_nothing(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored_before_k364(conn, store, monkeypatch)
    run_live(conn, http(T2), store, now=later(T2, 1), backfill=YEAR)
    floor = count(conn, FLOOR, ID)
    replay = http(T2)
    measures = sorted(state(conn).lists[str(YEAR)])
    result = run_live(conn, replay, store, now=later(T2, 2), rotate=len(measures))
    assert_idempotent(conn, result)
    assert result is not None and run_kind(conn, result.run_id) == "live"
    # The rotation read every page again: each is the one the backfill committed.
    assert sorted(fetched(replay)) == measures
    assert result.counts["pages_unchanged"] == len(measures)
    assert result.counts["list_unchanged"] == 1
    assert result.counts["parsed"] == 0
    assert count(conn, FLOOR, ID) == floor


def test_a_page_changed_since_the_last_commit_is_left_to_the_live_run(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A measure whose page moved since the live runner last committed it holds news: the
    backfill leaves it unread so the live run writes its events."""
    before = stored_before_k364(conn, store, monkeypatch, at=T0)
    moved = ["H0500", "H0610", "H0674", "SCR114"]  # their history moved on March 9 and 10
    result = run_live(conn, http(T1), store, now=utc(T1[0]), backfill=YEAR)
    assert result is not None and result.status == "succeeded", result and result.errors
    assert result.counts["pages_changed"] == len(moved)
    assert run_events(conn, result.run_id) == []
    after = state(conn)
    for number in moved:
        key = f"{YEAR}/{number}"
        assert after.pages[key] == before.pages[key]
        assert after.fetched[key] == before.fetched[key]
    # The live run reads them from the changed list and records their events.
    live = run_live(conn, http(T1), store, now=later(T1, 0, 1), rotate=0)
    assert live is not None and run_kind(conn, live.run_id) == "live"
    assert live.counts["changed"] == len(moved)
    events = run_events(conn, live.run_id)
    assert events and {bill for bill, _ in events} <= {"H 500", "H 610", "H 674", "SCR 114"}


def test_a_stopped_backfill_resumes_as_a_backfill(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cursor keeps the backfill's place, so a later start (cron's, with no argument) goes
    on with it as a backfill, and the pages it reads are still committed."""
    stored_before_k364(conn, store, monkeypatch)
    measures = sorted(state(conn).lists[str(YEAR)])
    value = load_cursor(conn, SOURCE, ID).value
    plan = backfill_plan(State.load(value), YEAR)
    value["backfill"] = {"bills": plan, "done": 5, "reload": str(YEAR)}
    save_cursor(conn, SOURCE, ID, State.load(value).cursor())
    replay = http(T2)
    result = run_live(conn, replay, store, now=later(T2, 1))  # no argument, as cron starts it
    assert result is not None and run_kind(conn, result.run_id) == "backfill"
    assert fetched(replay) == measures[5:]
    assert run_events(conn, result.run_id) == []
    assert state(conn).backfill is None


def test_dry_run_lists_the_measures_and_fetches_nothing(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    before = stored_before_k364(conn, store, monkeypatch)
    runs = count(conn, "select count(*) from ingest.runs")
    plan = backfill_plan(before, YEAR)
    assert plan == [f"{YEAR}/{n}" for n in sorted(before.lists[str(YEAR)])]
    # The command line's dry run: the plan from the cursor, no request, no run, no write.
    monkeypatch.setattr(id_live, "_connect", lambda: conn)
    monkeypatch.setattr(conn, "close", lambda: None)
    capsys.readouterr()
    assert id_live.main(["--backfill", str(YEAR), "--dry-run"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[-len(plan) :] == [f"  {k}" for k in plan]
    assert count(conn, "select count(*) from ingest.runs") == runs
    assert state(conn) == before


# --- refusals ----------------------------------------------------------------------------------


def test_refused_with_no_cursor(conn: Any, store: LocalRawStore) -> None:  # noqa: F811
    seed(conn)
    with pytest.raises(BackfillRefused, match="no cursor"):
        run_live(conn, http(T2), store, now=utc(T2[0]), backfill=YEAR)
    assert count(conn, "select count(*) from ingest.runs") == 0


def test_refused_for_a_session_not_tracked(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored_before_k364(conn, store, monkeypatch)
    runs = count(conn, "select count(*) from ingest.runs")
    with pytest.raises(BackfillRefused, match="2024"):
        run_live(conn, http(T2), store, now=later(T2, 1), backfill=2024)
    assert count(conn, "select count(*) from ingest.runs") == runs


def test_refused_while_another_backfill_is_open(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored_before_k364(conn, store, monkeypatch)
    value = load_cursor(conn, SOURCE, ID).value
    value["backfill"] = {"bills": [f"{YEAR}/H0500"], "done": 0}  # the first run's, unfinished
    save_cursor(conn, SOURCE, ID, State.load(value).cursor())
    with pytest.raises(BackfillRefused, match="unfinished"):
        run_live(conn, http(T2), store, now=later(T2, 1), backfill=YEAR)


def test_usage() -> None:
    assert id_live.main(["--backfill"]) == 2
    assert id_live.main(["--backfill", "2026RS"]) == 2
    assert id_live.main(["--backfill", "2026", "--now"]) == 2
    assert id_live.main(["--dry-run"]) == 2
