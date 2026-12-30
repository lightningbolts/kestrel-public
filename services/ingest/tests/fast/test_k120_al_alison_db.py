"""K-120 ALISON runs against a scratch database (decision 0236).

The server is `FakeAlison` (fast/al_fake.py): Alabama's 2026 First Special Session as recorded
once from ALISON on alaleg.gov (K-400, decision 0459), served as it stood on an earlier day. No
test calls the live source (rule 14).

The story: the adapter's first run is on the evening of Monday, May 4, 2026, after every bill
was read the first time. It backfills the session silently. The Wednesday evening poll finds the
committee reports, the Senate's and the House's third readings, and the roll calls. A Friday
evening poll finds the House's passage of SB 1, the governor's act on HB 1, and the new HR 3;
Tuesday, May 12 brings SB 1's act.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.al_alison import live
from kestrel_ingest.adapters.al_alison.parse import AL, SOURCE, ShapeChanged
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast.al_fake import FakeAlison
from fast.kit import (
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)


def central(day: int, hour: int, minute: int = 0, month: int = 5) -> datetime:
    """A Central daylight time instant in 2026."""
    return datetime(2026, month, day, hour, minute, tzinfo=UTC) + timedelta(hours=5)


def run(
    conn: Any, store: LocalRawStore, cut: date, now: datetime, **kw: Any
) -> tuple[RunResult | None, FakeAlison]:
    fake = FakeAlison(cut, **kw)
    return live.run_live(conn, fake, store, now=now), fake


def backfill(conn: Any, store: LocalRawStore) -> RunResult | None:
    result, _ = run(conn, store, date(2026, 5, 4), central(4, 21))
    return result


def through_wednesday(conn: Any, store: LocalRawStore) -> RunResult | None:
    backfill(conn, store)
    result, _ = run(conn, store, date(2026, 5, 6), central(6, 21))
    return result


def cursor(conn: Any) -> dict[str, Any]:
    value = dict(load_cursor(conn, SOURCE, AL).value)
    conn.commit()
    return value


WEDNESDAY = (
    [("HB 1", "action.added")] * 6
    + [("HB 1", "stage.changed")] * 3
    + [("HB 1", "vote.recorded")] * 2
    + [("SB 1", "action.added")] * 12
    + [("SB 1", "stage.changed")] * 3
    + [("SB 1", "vote.recorded")] * 4
    + [("SJR 2", "action.added"), ("SJR 2", "stage.changed")]  # the House adopted it
)


# --- backfill silence ----------------------------------------------------------------------------


def test_the_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    result, fake = run(conn, store, date(2026, 5, 4), central(4, 21))
    assert_silent_backfill(conn, result)
    assert result is not None and result.counts["changed"] == 8  # HR 3 is not read until May 8
    # The sessions and the bill list from REST, what REST lacks of the bills from GraphQL, then
    # the upcoming meetings and their agendas from REST for the bills' hearings (decision 0490).
    assert fake.operations == [
        "GET /sessions",
        "GET /instruments/2026SS1",
        "alBillParts",
        "GET /meetings",
        "GET /agendas",
    ]
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", AL) == 8
    # The committee meetings of May 5 are on the bills already.
    assert (
        count(conn, "select count(*) from core.hearings where source_key like 'al-alison/%%'") == 5
    )
    assert (
        count(
            conn,
            "select count(*) from core.sessions where jurisdiction_id = %s"
            " and identifier = '2026s1' and start_date = '2026-05-01' and end_date = '2026-06-16'",
            AL,
        )
        == 1
    )
    value = cursor(conn)
    assert value["backfill"] == {} and value["state"]["2026SS1"]["max_id"] == "34395402"
    # Every response was stored before it was parsed (rule 3): a GraphQL request with its request
    # and the headers sent, a REST GET as its response, whose URL says what was asked.
    assert (
        count(conn, "select count(*) from ingest.raw_objects where run_id = %s", result.run_id)
        == 3 * 1 + 4
    )


def test_a_stopped_backfill_resumes_where_it_stopped(conn: Any, store: LocalRawStore) -> None:
    fake = FakeAlison(date(2026, 5, 4), broken="GET /meetings")
    with pytest.raises(ShapeChanged):
        live.run_live(conn, fake, store, now=central(4, 21))
    # The list was saved before the bills were read: the next run reads no list again.
    result, fake = run(conn, store, date(2026, 5, 4), central(4, 21, 2))
    assert_silent_backfill(conn, result)
    assert "GET /instruments/2026SS1" not in fake.operations


# --- change detection ----------------------------------------------------------------------------


def test_wednesday_records_exactly_its_events(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    result, fake = run(conn, store, date(2026, 5, 6), central(6, 21))
    assert_changes(conn, result, WEDNESDAY)
    # The day's first poll sweeps every bill of the session (its history from GraphQL, its fields
    # from REST), then reads the three bills that changed, and writes each roll call once from
    # their rows (SB 1 lists Senate roll call 4 twice). The bills' fields come from the sweep's
    # list, so no bill is asked of REST one at a time.
    assert fake.operations == [
        "GET /sessions",
        "alChanges",
        "GET /instruments/2026SS1",
        "GET /meetings",
        "GET /agendas",
        "alBillParts",
    ]
    assert result is not None and result.counts["votes_written"] == 6
    bills = next(v for op, v in fake.requests if op == "alBillParts")["bills"]
    assert bills == ["HB1", "SB1", "SJR2"]
    assert fake.requests[1][1]["since"] == live.FULL_SINCE


def test_a_history_row_reaches_the_events_on_the_next_poll(conn: Any, store: LocalRawStore) -> None:
    """The freshness target: a row ALISON shows at one poll is an event when that poll ends.
    Cron starts the runner every 2 minutes, so a row waits at most one interval."""
    through_wednesday(conn, store)
    run(conn, store, date(2026, 5, 6), central(6, 21, 2))
    run(conn, store, date(2026, 5, 7), central(8, 8))
    # Friday 8:58 PM: nothing new. 9:00 PM: the House passed SB 1.
    quiet, _ = run(conn, store, date(2026, 5, 7), central(8, 20, 58))
    assert_idempotent(conn, quiet)

    def passed_by_house(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [r for r in rows if r["calendarDate"] <= "2026-05-07" or r["rollCallNbr"] == 4]

    found, fake = run(conn, store, date(2026, 5, 8), central(8, 21), edits={"SB1": passed_by_house})
    assert found is not None
    assert ("SB 1", "vote.recorded") in run_events(conn, found.run_id)
    assert next(v for op, v in fake.requests if op == "alChanges")["since"] == "2026-05-07"
    assert (
        count(
            conn,
            "select count(*) from core.bill_events e join core.bills b on b.id = e.bill_id"
            " where e.run_id = %s and b.identifier = 'SB 1' and e.type = 'action.added'"
            " and e.payload->>'description' like 'Motion to Read a Third Time%%'",
            found.run_id,
        )
        == 1
    )


def test_friday_and_tuesday(conn: Any, store: LocalRawStore) -> None:
    through_wednesday(conn, store)
    run(conn, store, date(2026, 5, 7), central(8, 8))
    friday, fake = run(conn, store, date(2026, 5, 8), central(8, 21))
    assert friday is not None and friday.status == "succeeded", friday and friday.errors
    events = run_events(conn, friday.run_id)
    assert ("HB 1", "bill.enacted") in events
    assert ("HR 3", "bill.introduced") in events  # new: its id is above the highest seen
    assert ("SB 1", "bill.enacted") not in events
    asked = next(v for op, v in fake.requests if op == "alBillParts")["bills"]
    assert asked == ["HB1", "HR3", "SB1"]
    assert cursor(conn)["state"]["2026SS1"]["max_id"] == "34398283"
    tuesday, _ = run(conn, store, date(2026, 5, 12), central(12, 10))
    assert_changes(
        conn,
        tuesday,
        [("SB 1", "action.added"), ("SB 1", "bill.enacted"), ("SB 1", "stage.changed")],
    )


def test_a_row_taken_away_reads_the_bill_again(conn: Any, store: LocalRawStore) -> None:
    through_wednesday(conn, store)
    run(conn, store, date(2026, 5, 6), central(6, 21, 2))

    def without_the_referral(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [r for r in rows if not r["matter"].startswith("Pending Committee Action in Second")]

    _, fake = run(
        conn, store, date(2026, 5, 6), central(6, 21, 4), edits={"HB1": without_the_referral}
    )
    assert next(v for op, v in fake.requests if op == "alBillParts")["bills"] == ["HB1"]


# --- idempotency ---------------------------------------------------------------------------------


def test_the_same_list_twice_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    through_wednesday(conn, store)
    second, fake = run(conn, store, date(2026, 5, 6), central(6, 21, 2))
    assert_idempotent(conn, second)
    # No bill was read again: the change list, the meetings and their agendas only.
    assert fake.operations == ["alChanges", "GET /meetings", "GET /agendas"]
    raw = count(conn, "select count(*) from ingest.raw_objects")
    third, fake = run(conn, store, date(2026, 5, 6), central(6, 21, 4))
    assert_idempotent(conn, third)
    assert third is not None and third.counts["unchanged_lists"] == 1
    assert count(conn, "select count(*) from ingest.raw_objects") == raw  # rule 4


def test_the_same_payload_twice_writes_no_events(conn: Any, store: LocalRawStore) -> None:
    through_wednesday(conn, store)
    value = cursor(conn)
    # Forget what the last poll saw, so the same bills are read and committed again.
    state = value["state"]["2026SS1"]
    state["full"], state["window"], state["full_on"] = {}, {}, None
    save_cursor(conn, SOURCE, AL, Cursor(value))
    conn.commit()
    votes_raw = "select count(*) from ingest.raw_objects where source = 'al-alison-votes'"
    held = count(conn, votes_raw)
    again, fake = run(conn, store, date(2026, 5, 6), central(6, 21, 2))
    assert_idempotent(conn, again)
    assert again is not None and again.counts["unchanged"] == 8
    # Every roll call is held already: none is written, and no copy is stored for the votes.
    assert again.counts["votes_written"] == 0 and count(conn, votes_raw) == held


# --- votes ---------------------------------------------------------------------------------------


def test_vote_sums(conn: Any, store: LocalRawStore) -> None:
    through_wednesday(conn, store)
    assert count(conn, "select count(*) from core.votes where source_key like 'al-alison:%%'") == 6
    assert (
        count(
            conn,
            "select count(*) from core.vote_tallies t join core.votes v on v.id = t.vote_id"
            " where v.source_key like 'al-alison:%%' and t.casts_match",
        )
        == 6
    )
    assert (
        count(
            conn,
            "select count(*) from core.vote_casts c join core.votes v on v.id = c.vote_id"
            " where v.source_key = 'al-alison:2026SS1:House:2:HB1' and c.position = 'aye'",
        )
        == 75
    )


def test_a_roll_call_that_fails_is_written_next_run(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A roll call that fails to write leaves its bill for the next run, which writes it. (Before
    the move, the failure came from a history tally that disagreed with the roll call; now both
    come from one `voteSummary`, so the test makes the write fail instead, decision 0459.)"""
    backfill(conn, store)
    write = live.commit_bill_votes

    def failing(conn: Any, votes: list[Any], **kw: Any) -> Any:
        if votes[0].source_key == "al-alison:2026SS1:House:2:HB1":
            raise ValueError("history says 76-29, the roll call 75-29")
        return write(conn, votes, **kw)

    monkeypatch.setattr(live, "commit_bill_votes", failing)
    partial, _ = run(conn, store, date(2026, 5, 6), central(6, 21))
    assert partial is not None and partial.status == "partial"
    assert [e["ref"] for e in partial.errors] == ["al-alison:2026SS1:House:2:HB1"]
    assert cursor(conn)["state"]["2026SS1"]["retry"] == ["HB1"]
    monkeypatch.setattr(live, "commit_bill_votes", write)
    fixed, fake = run(conn, store, date(2026, 5, 6), central(6, 21, 2))
    assert fixed is not None and fixed.status == "succeeded", fixed.errors
    assert ("HB 1", "vote.recorded") in run_events(conn, fixed.run_id)
    assert next(v for op, v in fake.requests if op == "alBillParts")["bills"] == ["HB1"]
    assert fixed.counts["votes_written"] == 1  # roll call 2; roll call 1 was held already


# --- the schedule and unknown shapes -------------------------------------------------------------


def test_out_of_session_it_runs_once_a_day(conn: Any, store: LocalRawStore) -> None:
    through_wednesday(conn, store)
    june = date(2026, 6, 20)
    first, _ = run(conn, store, june, central(20, 10, month=6))
    assert first is not None and first.status == "succeeded"
    assert run(conn, store, june, central(20, 10, 2, month=6))[0] is None
    assert run(conn, store, june, central(21, 10, 1, month=6))[0] is not None


@pytest.mark.parametrize(
    "operation",
    [
        "alChanges",
        "alBillParts",
        "GET /instruments/2026SS1",
        "GET /meetings",
        "GET /agendas",
    ],
)
def test_an_unknown_shape_stops_the_run(conn: Any, store: LocalRawStore, operation: str) -> None:
    backfill(conn, store)
    before = cursor(conn)
    with pytest.raises(ShapeChanged):
        run(conn, store, date(2026, 5, 6), central(6, 21), broken=operation)
    cur = conn.cursor()
    cur.execute("select status, errors::text from ingest.runs order by id desc limit 1")
    status, errors = cur.fetchone()
    conn.commit()
    assert status == "failed" and "ShapeChanged" in errors
    if operation == "alChanges":
        assert cursor(conn) == before  # nothing moved


# --- instruments that are not bills (K-199, decision 0285) ---------------------------------------


def test_a_confirmation_is_skipped_not_fatal(conn: Any, store: LocalRawStore) -> None:
    """ALISON lists Senate confirmations (SCF13, type CF) among the bills. The run skips them,
    counts them, and still writes every bill."""
    result, _ = run(conn, store, date(2026, 5, 4), central(4, 21), confirmation=True)
    assert_silent_backfill(conn, result)
    assert result is not None and result.counts["changed"] == 8
    assert result.counts["skipped_non_bill"] == 1
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", AL) == 8
    assert (
        count(conn, "select count(*) from core.bill_source_ids where source_key like '%%SCF%%'")
        == 0
    )
    assert cursor(conn)["backfill"] == {}  # nothing is left pending
    # The next poll does not read the confirmation again: its history has not moved.
    _, fake = run(conn, store, date(2026, 5, 6), central(6, 21), confirmation=True)
    asked = [v["bills"] for op, v in fake.requests if op == "alBillParts"]
    assert asked and all("SCF13" not in bills for bills in asked)
