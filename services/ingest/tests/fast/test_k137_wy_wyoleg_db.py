"""K-137 Wyoming fast adapter against a scratch database (decision 0149, section 1).

Every payload was recorded once from the real API (tests/fixtures/wy_wyoleg/README.md). The
tests replay the last days of the 2026 budget session at the runner's own URLs:

* March 5, 12:00 Mountain: the first run, a silent backfill of the ten fixture bills.
* March 5, 17:00: a live run. The Senate failed HB 83 on third reading at 14:42 and refused to
  reconsider at 16:34; it passed HB 178 at 16:32.
* March 11, 12:00, after the session: the Governor's actions, chapters, and the House's failed
  override of the HB 178 veto at 10:29, a roll call that adds no action line.

The API keeps no history, so each run is served the recorded payloads as they stood at its time:
actions and roll calls after that time are taken out, with the fields that follow from them, and
the change list is made from what is left. Its rows are cut to the fixture bills, so a fetch of
any other bill is unrecorded and fails the test. No test calls the API (rule 14).
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from kestrel_ingest.adapters.wy_wyoleg import endpoints
from kestrel_ingest.adapters.wy_wyoleg.live import LOOKBACK, State, run_live
from kestrel_ingest.adapters.wy_wyoleg.parse import SOURCE, TZ, WY, ShapeChanged, parse_bill
from kestrel_ingest.adapters.wy_wyoleg.record import BILLS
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

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "wy_wyoleg"
MOUNTAIN = ZoneInfo(TZ)
YEAR = 2026
T0 = datetime(2026, 3, 5, 12, 0)  # Mountain wall-clock time, as the source writes it
T1 = datetime(2026, 3, 5, 17, 0)
T2 = datetime(2026, 3, 11, 12, 0)


def utc(local: datetime) -> datetime:
    return local.replace(tzinfo=MOUNTAIN).astimezone(UTC)


def read(name: str) -> dict[str, Any]:
    doc: dict[str, Any] = json.loads(gzip.decompress((FIXTURES / f"{name}.json.gz").read_bytes()))
    return doc


def _at(value: str) -> datetime:
    return datetime.fromisoformat(value.rstrip("Z"))


def bill_doc(number: str, at: datetime) -> dict[str, Any]:
    """The bill as the API showed it at `at`."""
    doc = read(f"bill-{number}")
    actions = [a for a in doc["billActions"] if _at(a["statusDate"]) <= at]
    doc["billActions"] = actions
    doc["rollCalls"] = [r for r in doc["rollCalls"] if _at(r["voteDate"]) <= at]
    said = " ".join(a["statusMessage"] for a in actions)
    if "Assigned Chapter Number" not in said:
        doc.update(chapter=None, effectiveDate=None, signedDate=None)
    if "Assigned Number" not in said:
        doc.update(enrolledAct=None)
    if "Governor" not in said:
        doc.update(vetoes=[])
    if "3rd Reading:Passed" not in said:
        doc.update(engrossedVersion=None)
    if actions:
        newest = max(actions, key=lambda a: a["statusDate"])
        doc.update(lastAction=newest["statusMessage"], lastActionDate=newest["statusDate"])
    return doc


def bill_body(number: str, at: datetime) -> bytes:
    return json.dumps(bill_doc(number, at)).encode()


def list_body(at: datetime, since: date | None) -> bytes:
    """The change list at `at` for the fixture bills: each row's last action is its newest."""
    doc = read(f"list-{YEAR}")
    rows = {r["billNum"]: r for r in doc["value"]}
    out = []
    for number in BILLS:
        b = bill_doc(number, at)
        if not b["billActions"]:
            continue
        day = b["lastActionDate"][:10]
        if since is not None and day < since.isoformat():
            continue
        status = "enrolled" if "Assigned Number" in json.dumps(b["billActions"]) else "inactive"
        out.append(
            {
                **rows[number],
                "lastAction": b["lastAction"],
                "lastActionDate": f"{day}T00:00:00Z",
                "billStatus": status,
            }
        )
    return json.dumps({**doc, "value": out}).encode()


def http(conn: Any, at: datetime) -> ReplayHttp:
    """The list at the runner's next URL (from its cursor), and every fixture bill as of `at`."""
    state = State.load(load_cursor(conn, SOURCE, WY).value)
    last = state.since.get(str(YEAR))
    since = None if last is None else date.fromisoformat(last) - LOOKBACK
    routes = {endpoints.bill_list(YEAR, since): Recorded(list_body(at, since))}
    for number in BILLS:
        routes[endpoints.bill(YEAR, number)] = Recorded(bill_body(number, at))
    return ReplayHttp(routes)


def fetched(replay: ReplayHttp) -> list[str]:
    """The bills a run fetched."""
    return sorted(u.split("billNumber=")[1].split("&")[0] for u in replay.urls if "billNumber" in u)


def seed(conn: Any) -> None:
    """Wyoming and its 2026 budget session, as the Open States backstop stores them."""
    ensure_state(conn, "wy")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026', '2026 Budget Session', 'regular', true,"
        " '2026-02-09', '2026-03-06')",
        (WY,),
    )
    conn.commit()


def backfill(conn: Any, store: LocalRawStore) -> Any:
    seed(conn)
    result = run_live(conn, http(conn, T0), store, now=utc(T0))
    assert_silent_backfill(conn, result)
    return result


def stages(conn: Any) -> dict[str, str]:
    cur = conn.cursor()
    cur.execute("select identifier, stage from core.bills where jurisdiction_id = %s", (WY,))
    out = {str(r[0]): str(r[1]) for r in cur.fetchall()}
    conn.commit()
    return out


# --- the four required tests -------------------------------------------------------------------


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    result = backfill(conn, store)
    assert result.counts["changed"] == len(BILLS)
    assert result.counts["requests"] == 1 + len(BILLS)  # the list and one request a bill
    # No events, so no deliveries: every delivery comes from one event (rule 5).
    assert count(conn, "select count(*) from core.bill_events") == 0
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", WY) == 10
    # Raw first (rule 3): the list and each bill, each with its raw_objects row.
    assert count(
        conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE
    ) == 1 + len(BILLS)
    state = State.load(load_cursor(conn, SOURCE, WY).value)
    assert state.backfill is None and state.since == {"2026": "2026-03-05"}
    assert sorted(state.lists["2026"]) == sorted(BILLS)
    # Every roll call so far is stored, and adds up (section 6, vote sums).
    assert count(conn, "select count(*) from core.votes where counts_match is not true") == 0


def test_a_live_run_writes_exactly_the_new_events(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)

    # March 5, 17:00: HB 83 failed (with its reconsideration), and HB 178 passed the Senate.
    replay = http(conn, T1)
    first = run_live(conn, replay, store, now=utc(T1), rotate=0)
    assert_changes(
        conn,
        first,
        [
            ("HB 178", "action.added"),
            ("HB 178", "stage.changed"),
            ("HB 178", "vote.recorded"),
            ("HB 83", "action.added"),
            ("HB 83", "action.added"),
            ("HB 83", "stage.changed"),
            ("HB 83", "vote.recorded"),
            ("HB 83", "vote.recorded"),
        ],
    )
    assert fetched(replay) == ["HB0083", "HB0178"]  # only the bills whose last action changed
    assert first is not None and first.counts["requests"] == 3
    assert stages(conn)["HB 83"] == "dead" and stages(conn)["HB 178"] == "passed_both"

    # March 11, after the session: the Governor's actions and the chapters.
    replay = http(conn, T2)
    second = run_live(conn, replay, store, now=utc(T2), rotate=0)
    assert second is not None
    events = run_events(conn, second.run_id)
    assert ("HB 178", "stage.changed") in events and ("HB 2", "stage.changed") in events
    final = stages(conn)
    assert final["HB 178"] == "vetoed" and final["HB 2"] == "enacted"
    assert final["SF 1"] == "enacted"
    # The override vote added no action line, so the change list did not name HB 178 for it:
    # the bill was read for its veto, and the vote came with it.
    assert (
        count(
            conn,
            "select count(*) from core.votes v join core.bills b on b.id = v.bill_id"
            " where b.identifier = 'HB 178' and v.motion_kind = 'override'",
        )
        == 1
    )


def test_the_rotation_finds_a_roll_call_with_no_action_line(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    # March 10, 15:00: the veto (14:12) is read through the change list.
    at = datetime(2026, 3, 10, 15, 0)
    run_live(conn, http(conn, at), store, now=utc(at), rotate=0)
    # March 11, 12:00: the failed override (10:29) changed no list row. With no rotation the
    # run reads nothing; with it, the recently active bills come first and HB 178 is read.
    value = load_cursor(conn, SOURCE, WY).value
    value["checked_at"] = None  # due again, though out of session
    save_cursor(conn, SOURCE, WY, State.load(value).cursor())
    replay = http(conn, T2)
    quiet = run_live(conn, replay, store, now=utc(T2), rotate=0)
    assert_idempotent(conn, quiet)
    assert fetched(replay) == []
    value = load_cursor(conn, SOURCE, WY).value
    value["checked_at"] = None
    save_cursor(conn, SOURCE, WY, State.load(value).cursor())
    replay = http(conn, T2)
    rotated = run_live(conn, replay, store, now=utc(T2), rotate=3)
    assert rotated is not None and rotated.counts["rotated"] == 3
    assert "HB0178" in fetched(replay)
    assert ("HB 178", "vote.recorded") in run_events(conn, rotated.run_id)


def test_the_same_payloads_twice_write_nothing(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run_live(conn, http(conn, T1), store, now=utc(T1), rotate=0)

    # The same list again: no row changed, so no bill is fetched.
    replay = http(conn, T1)
    again = run_live(conn, replay, store, now=utc(T1), rotate=0)
    assert_idempotent(conn, again)
    assert fetched(replay) == [] and again is not None and again.counts["requests"] == 1

    # Forgotten, the whole year is listed again: every bill is fetched and committed again, and
    # writes no event.
    value = load_cursor(conn, SOURCE, WY).value
    value.update(lists={}, since={})
    save_cursor(conn, SOURCE, WY, State.load(value).cursor())
    replay = http(conn, T1)
    replay_run = run_live(conn, replay, store, now=utc(T1), rotate=0)
    assert_idempotent(conn, replay_run)
    assert replay_run is not None and replay_run.counts["unchanged"] == len(BILLS)


def test_out_of_session_it_runs_at_its_idle_pace(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    first = run_live(conn, http(conn, T2), store, now=utc(T2))
    assert first is not None and first.status == "succeeded"
    later = datetime(2026, 3, 11, 12, 2)
    assert run_live(conn, http(conn, later), store, now=utc(later)) is None
    tomorrow = datetime(2026, 3, 12, 12, 0)
    assert run_live(conn, http(conn, tomorrow), store, now=utc(tomorrow)) is not None


def test_a_changed_shape_stops_the_run(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    before = load_cursor(conn, SOURCE, WY).value
    replay = http(conn, T1)
    doc = bill_doc("HB0083", T1)
    del doc["rollCalls"]
    replay.routes[endpoints.bill(YEAR, "HB0083")] = Recorded(json.dumps(doc).encode())
    with pytest.raises(ShapeChanged, match="no field 'rollCalls'"):
        run_live(conn, replay, store, now=utc(T1), rotate=0)
    assert load_cursor(conn, SOURCE, WY).value == before  # nothing moved
    cur = conn.cursor()
    cur.execute(
        "select status from ingest.runs where adapter = %s order by id desc limit 1", (SOURCE,)
    )
    assert cur.fetchone()[0] == "failed"
    conn.commit()
    # Once the API answers in the known shape again, the next run writes the events.
    result = run_live(conn, http(conn, T1), store, now=utc(T1), rotate=0)
    assert result is not None and ("HB 83", "stage.changed") in run_events(conn, result.run_id)


# --- source precedence with the Open States backstop (decision 0014) ------------------------------


def open_states_copy(snap: BillSnapshot) -> BillSnapshot:
    """The bill as the Open States backstop stores it: its Wyoming scraper reads the same API,
    so the actions are the same lines; its ids are its own."""
    return snap.model_copy(
        update={
            "source": "openstates",
            "source_key": f"ocd-bill/wy-{snap.bill_type.lower()}{snap.base_number}",
            "votes": (),
            "committees": (),
            "sponsors": (),
            "actions": tuple(
                a.model_copy(update={"committee_source_key": None}) for a in snap.actions
            ),
        }
    )


def commit_open_states(conn: Any, at: datetime, kind: str) -> int:
    snap = parse_bill(bill_body("HB0083", at), "HB0083")
    run_id = start_run(conn, "openstates", WY, kind)  # type: ignore[arg-type]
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
    result = run_live(conn, http(conn, T0), store, now=utc(T0))
    assert_silent_backfill(conn, result)
    assert count(conn, "select count(*) from core.bills where identifier = 'HB 83'") == 1

    # The fast adapter sees the third reading first and alerts.
    first = run_live(conn, http(conn, T1), store, now=utc(T1), rotate=0)
    assert first is not None
    assert ("HB 83", "action.added") in run_events(conn, first.run_id)
    # The backstop's later run of the same history writes nothing new.
    os_run = commit_open_states(conn, T1, "live")
    assert run_events(conn, os_run) == []
    cur = conn.cursor()
    cur.execute(
        "select source from core.bill_source_ids s join core.bills b on b.id = s.bill_id"
        " where b.identifier = 'HB 83' order by 1"
    )
    assert [r[0] for r in cur.fetchall()] == ["openstates", SOURCE]
    conn.commit()
