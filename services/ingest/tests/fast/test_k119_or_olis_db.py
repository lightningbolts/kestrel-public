"""K-119 Oregon fast adapter against a scratch database (decision 0149, section 1).

Every payload was recorded once from the real API (tests/fixtures/or_olis/README.md). The tests
replay the last afternoon of the 2026 session, March 6, at the runner's own URLs:

* 14:30 Pacific: the first run, a silent backfill of the six fixture bills.
* 14:58: a live run. The House concurred in the Senate amendments to HB 4145 at 14:54, and the
  history row was posted at 14:54:08 with its vote text; the member rows came at 16:19.
* 16:45: a live run after sine die (16:17): HB 4145's vote explanation, its 60 member votes, and
  the "upon adjournment" rows of HB 4014 and SB 1514.

The API keeps no history, so each run is served the recorded payloads as they stood at its time:
child rows created later are taken out, and a ModifiedDate after that time is blanked, as the
source shows a row before it is modified. The change lists were recorded for the fixture bills
only, so each run is served exactly the bills a test expects (an unrecorded URL fails the test).
No test calls the API (rule 14).
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.or_olis import endpoints
from kestrel_ingest.adapters.or_olis.live import OVERLAP, State, run_live
from kestrel_ingest.adapters.or_olis.parse import OR, SOURCE, TZ, parse_batch
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, save_cursor, start_run
from kestrel_ingest.snapshot import BillSnapshot

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "or_olis"
PACIFIC = ZoneInfo(TZ)
SESSION = "2026R1"
BILLS = [("HB", 4014), ("HB", 4145), ("HB", 4177), ("HCR", 201), ("SB", 1501), ("SB", 1514)]
T0 = datetime(2026, 3, 6, 14, 30)  # Pacific, as the source writes it
T1 = datetime(2026, 3, 6, 14, 58)
T2 = datetime(2026, 3, 6, 16, 45)


def utc(local: datetime) -> datetime:
    return local.replace(tzinfo=PACIFIC).astimezone(UTC)


def read(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.json.gz").read_bytes())


def _when(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def _as_of(row: dict[str, Any], at: datetime) -> dict[str, Any] | None:
    """The row as the source showed it at `at`: absent before its CreatedDate, unmodified
    before its ModifiedDate."""
    created = _when(row.get("CreatedDate"))
    if created is not None and created > at:
        return None
    out = dict(row)
    modified = _when(row.get("ModifiedDate"))
    if modified is not None and modified > at:
        out["ModifiedDate"] = None
    return out


def _children(rows: list[dict[str, Any]], at: datetime) -> list[dict[str, Any]]:
    return [r for r in (_as_of(r, at) for r in rows) if r is not None]


def measures_at(at: datetime, bills: list[tuple[str, int]]) -> bytes:
    doc = json.loads(read("measures"))
    out = []
    for m in doc["value"]:
        if (m["MeasurePrefix"], m["MeasureNumber"]) not in bills:
            continue
        m = dict(m)
        if (_when(m["ModifiedDate"]) or at) > at:
            # Fields set after `at` (the chapter, the effective date, a veto) were not there yet.
            m.update(ModifiedDate=None, ChapterNumber=None, EffectiveDate=None, Vetoed=False)
        actions = []
        for h in _children(m["MeasureHistoryActions"], at):
            h["MeasureVotes"] = _children(h["MeasureVotes"], at)
            actions.append(h)
        m["MeasureHistoryActions"] = actions
        m["MeasureSponsors"] = _children(m["MeasureSponsors"], at)
        m["MeasureDocuments"] = _children(m["MeasureDocuments"], at)
        out.append(m)
    return json.dumps({**doc, "value": out}).encode()


def agenda_at(at: datetime, bills: list[tuple[str, int]]) -> bytes:
    doc = json.loads(read("agenda"))
    out = []
    for item in _children(doc["value"], at):
        if (item["MeasurePrefix"], item["MeasureNumber"]) not in bills:
            continue
        item["CommitteeVotes"] = _children(item["CommitteeVotes"], at)
        out.append(item)
    return json.dumps({**doc, "value": out}).encode()


def changes_at(table: endpoints.ChangeTable, since: datetime, at: datetime) -> bytes:
    """The table's change list for `gt since`, as of `at`."""
    doc = json.loads(read(f"changes-{table.name}"))
    out = []
    for row in doc["value"]:
        holder = row.get("CommitteeMeeting") if table.dates else row
        shown = _as_of(holder, at)
        if shown is None:
            continue
        stamps = [_when(shown.get("CreatedDate")), _when(shown.get("ModifiedDate"))]
        if not any(s is not None and s > since for s in stamps):
            continue
        out.append({**row, "CommitteeMeeting": shown} if table.dates else shown)
    return json.dumps({**doc, "value": out}).encode()


def listing() -> bytes:
    doc = json.loads(read(f"listing-{SESSION}"))
    rows = [m for m in doc["value"] if (m["MeasurePrefix"], m["MeasureNumber"]) in BILLS]
    assert len(rows) == len(BILLS) and len(doc["value"]) == 304
    return json.dumps({**doc, "value": rows}).encode()


def batch_routes(at: datetime, bills: list[tuple[str, int]]) -> dict[str, Recorded]:
    routes = {}
    for chunk in endpoints.batches(SESSION, bills):
        routes[endpoints.measures(SESSION, chunk)] = Recorded(measures_at(at, chunk))
        routes[endpoints.agenda_items(SESSION, chunk)] = Recorded(agenda_at(at, chunk))
    return routes


def backfill_http() -> ReplayHttp:
    return ReplayHttp(
        {endpoints.session_measures(SESSION): Recorded(listing()), **batch_routes(T0, BILLS)}
    )


def live_http(conn: Any, at: datetime, bills: list[tuple[str, int]]) -> ReplayHttp:
    """The change lists at the runner's next URLs (from its cursor), and the batch for exactly
    `bills`: a fetch of any other bill is unrecorded and fails the test."""
    state = State.load(load_cursor(conn, SOURCE, OR).value)
    routes = batch_routes(at, bills)
    for t in endpoints.CHANGE_TABLES:
        since = datetime.fromisoformat(state.since[t.name]) - OVERLAP
        routes[endpoints.changes(t, [SESSION], since)] = Recorded(changes_at(t, since, at))
    return ReplayHttp(routes)


def seed(conn: Any) -> None:
    """Oregon and its 2026 session, as the Open States backstop stores them."""
    ensure_state(conn, "or")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, '2026 Regular Session', 'regular', true,"
        " '2026-02-02', '2026-03-08')",
        (OR, SESSION),
    )
    conn.commit()


def backfill(conn: Any, store: LocalRawStore) -> Any:
    seed(conn)
    result = run_live(conn, backfill_http(), store, now=utc(T0))
    assert_silent_backfill(conn, result)
    return result


# --- the four required tests -------------------------------------------------------------------


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    result = backfill(conn, store)
    assert result.counts["changed"] == 6
    assert result.counts["requests"] == 3  # the listing and one batch of two
    # No events, so no deliveries: every delivery comes from one event (rule 5).
    assert count(conn, "select count(*) from core.bill_events") == 0
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", OR) == 6
    # Raw first (rule 3): the listing and both batch payloads, each with its raw_objects row.
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == 3
    state = State.load(load_cursor(conn, SOURCE, OR).value)
    assert state.backfill is None and state.loaded == [SESSION]
    assert set(state.since.values()) == {T0.isoformat()}


def test_a_live_run_writes_exactly_the_new_events(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)

    # 14:58: the concurrence vote (14:54) is new. HB 4177's Senate passage (14:28) is in the
    # overlap, so it is read again and writes nothing.
    http = live_http(conn, T1, [("HB", 4145), ("HB", 4177)])
    first = run_live(conn, http, store, now=utc(T1))
    assert_changes(conn, first, [("HB 4145", "action.added"), ("HB 4145", "vote.recorded")])
    assert first is not None
    assert first.counts["requests"] == len(endpoints.CHANGE_TABLES) + 2  # 8 polls and one batch
    # The vote is stored from its vote text before the member rows exist.
    cur = conn.cursor()
    cur.execute(
        "select v.reported_counts, v.counts_match, (select count(*) from core.vote_casts c"
        " where c.vote_id = v.id) from core.votes v where v.source_key = %s",
        ("or-olis:2026R1:floor:670289",),
    )
    assert cur.fetchone() == [{"aye": 50, "nay": 3, "excused": 7}, None, 0]
    conn.commit()

    # 16:45: the vote explanation, the member votes, and two bills that died at sine die.
    http = live_http(conn, T2, [("HB", 4014), ("HB", 4145), ("SB", 1514)])
    second = run_live(conn, http, store, now=utc(T2))
    assert_changes(
        conn,
        second,
        [
            ("HB 4014", "action.added"),
            ("HB 4014", "stage.changed"),
            ("HB 4145", "action.added"),
            ("SB 1514", "action.added"),
            ("SB 1514", "stage.changed"),
        ],
    )
    cur.execute(
        "select v.counts_match, (select count(*) from core.vote_casts c where c.vote_id = v.id)"
        " from core.votes v where v.source_key = %s",
        ("or-olis:2026R1:floor:670289",),
    )
    assert cur.fetchone() == [True, 60]  # the casts joined the vote without a second alert
    cur.execute(
        "select b.identifier, b.stage from core.bills b where b.jurisdiction_id = %s order by 1",
        (OR,),
    )
    stages = dict(cur.fetchall())
    conn.commit()
    assert stages["HB 4014"] == "dead" and stages["SB 1514"] == "dead"


def test_the_same_payloads_twice_write_nothing(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run_live(conn, live_http(conn, T1, [("HB", 4145), ("HB", 4177)]), store, now=utc(T1))
    run_live(
        conn, live_http(conn, T2, [("HB", 4014), ("HB", 4145), ("SB", 1514)]), store, now=utc(T2)
    )

    # Rows already handled are remembered: the same change lists fetch no bill.
    again = run_live(conn, live_http(conn, T2, []), store, now=utc(T2))
    assert_idempotent(conn, again)
    assert again is not None and again.counts["requests"] == len(endpoints.CHANGE_TABLES)

    # Forgotten, the same bills are fetched and committed again, and write no event.
    value = load_cursor(conn, SOURCE, OR).value
    value["recent"] = {}
    save_cursor(conn, SOURCE, OR, State.load(value).cursor())
    bills = [("HB", 4014), ("HB", 4145), ("SB", 1514)]
    replay = run_live(conn, live_http(conn, T2, bills), store, now=utc(T2))
    assert_idempotent(conn, replay)
    assert replay is not None and replay.counts["unchanged"] == 3


def test_out_of_session_it_runs_at_its_idle_pace(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    april = datetime(2026, 4, 2, 9, 0)  # after sine die and the session's end date
    # Its first live run reads every change since the backfill.
    changed = [("HB", 4014), ("HB", 4145), ("HB", 4177), ("SB", 1514)]
    first = run_live(conn, live_http(conn, april, changed), store, now=utc(april))
    assert first is not None and first.status == "succeeded"
    later = datetime(2026, 4, 2, 9, 2)
    assert run_live(conn, live_http(conn, later, []), store, now=utc(later)) is None
    tomorrow = datetime(2026, 4, 3, 9, 0)
    assert run_live(conn, live_http(conn, tomorrow, []), store, now=utc(tomorrow)) is not None


# --- source precedence with the Open States backstop (decision 0014) ------------------------------


def open_states_copy(snap: BillSnapshot) -> BillSnapshot:
    """The bill as the Open States backstop stores it. Its Oregon scraper reads the same API,
    so the actions are the same rows; its ids are its own."""
    return snap.model_copy(
        update={
            "source": "openstates",
            "source_key": f"ocd-bill/or-{snap.bill_type.lower()}{snap.base_number}",
            "votes": (),
            "hearings": (),
            "committees": (),
            "sponsors": (),
        }
    )


def commit_open_states(conn: Any, at: datetime, kind: str) -> int:
    snaps, _ = parse_batch(measures_at(at, [("HB", 4145)]), agenda_at(at, [("HB", 4145)]))
    run_id = start_run(conn, "openstates", OR, kind)  # type: ignore[arg-type]
    for snap in snaps:
        commit_snapshot(
            conn,
            open_states_copy(snap),
            run_id=run_id,
            run_kind=kind,  # type: ignore[arg-type]
            raw_object_id=None,
            timezone=TZ,
        )
    finish_run(conn, run_id, "succeeded", {}, [])
    return run_id


def test_open_states_and_the_fast_adapter_write_each_event_once(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    commit_open_states(conn, T0, "backfill")  # the backstop's earlier run
    result = run_live(conn, backfill_http(), store, now=utc(T0))
    assert_silent_backfill(conn, result)
    assert count(conn, "select count(*) from core.bills where identifier = 'HB 4145'") == 1

    # The fast adapter sees the concurrence first and alerts.
    first = run_live(conn, live_http(conn, T1, [("HB", 4145), ("HB", 4177)]), store, now=utc(T1))
    assert_changes(conn, first, [("HB 4145", "action.added"), ("HB 4145", "vote.recorded")])
    # The backstop's later run of the same history writes nothing new.
    os_run = commit_open_states(conn, T1, "live")
    assert run_events(conn, os_run) == []

    # The backstop is first to the vote explanation this time: it adds the action and alerts.
    os_run = commit_open_states(conn, T2, "live")
    assert run_events(conn, os_run) == [("HB 4145", "action.added")]
    # The fast adapter takes the row over without a second alert (decision 0014).
    second = run_live(
        conn, live_http(conn, T2, [("HB", 4014), ("HB", 4145), ("SB", 1514)]), store, now=utc(T2)
    )
    assert second is not None
    assert ("HB 4145", "action.added") not in run_events(conn, second.run_id)
    assert (
        count(
            conn,
            "select count(*) from core.bill_actions a join core.bills b on b.id = a.bill_id"
            " where b.identifier = 'HB 4145' and a.description like 'Vote explanation(s) filed"
            " by Diehl%%'",
        )
        == 1
    )
    cur = conn.cursor()
    cur.execute(
        "select source from core.bill_source_ids s join core.bills b on b.id = s.bill_id"
        " where b.identifier = 'HB 4145' order by 1"
    )
    assert [r[0] for r in cur.fetchall()] == ["openstates", SOURCE]
    conn.commit()
