"""K-115 Georgia runs against a scratch database (decision 0309).

The server is `FakeGeorgia` (fast/ga_fake.py): fifteen 2025-2026 bills and seven roll calls as
recorded once from the site API. No test calls the live source (rule 14).

The story: the adapter's first run is on the evening of Thursday, April 2, 2026, Sine Die eve,
before the House agreed to the Senate's substitute to HB 1409. It backfills silently. The live
poll on May 13 finds the House's agreement and its roll call, the bill sent to the governor,
and the veto. The local calendar of April 2 names SB 622, which core does not hold, so that
roll call waits for its bill, silently.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.ga_legis import api, live
from kestrel_ingest.adapters.ga_legis.parse import GA, SOURCE, VOTES_SOURCE
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast.ga_fake import FakeGeorgia
from fast.kit import assert_changes, assert_idempotent, assert_silent_backfill, count, run_events

HB_1409 = 73462


def eastern(month: int, day: int, hour: int, minute: int = 0) -> datetime:
    """An Eastern daylight time instant in 2026."""
    return datetime(2026, month, day, hour, minute, tzinfo=UTC) + timedelta(hours=4)


def before_agreement(row: dict[str, Any]) -> None:
    row.update(status="Senate Passed/Adopted By Substitute ", statusDate="04/02/2026")
    row.update(actVetoNumber="")


def april_2() -> FakeGeorgia:
    fake = FakeGeorgia()
    fake.before(HB_1409, 4, before_agreement)
    fake.without_votes(26581)
    return fake


def run(conn: Any, store: LocalRawStore, fake: FakeGeorgia, now: datetime) -> RunResult | None:
    """One start, with the K-271 rotation off: these tests watch the listing alone (the
    rotation's tests are in test_k271_ga_legis_incremental.py)."""
    result = live.run_live(conn, fake, store, now=now, rotate=0)
    in_session(conn)
    return result


def in_session(conn: Any) -> None:
    """Dates for the session the first run made: Open States gives the 2025-2026 session its
    dates in production; here the session runs through 2026, so every poll is due."""
    conn.cursor().execute(
        "update core.sessions set start_date = '2025-01-13', end_date = '2026-12-31'"
        " where jurisdiction_id = %s and identifier = '2025_26' and start_date is null",
        (GA,),
    )
    conn.commit()


def backfill(conn: Any, store: LocalRawStore) -> RunResult | None:
    return run(conn, store, april_2(), eastern(4, 2, 21))


def cursor(conn: Any) -> dict[str, Any]:
    value = dict(load_cursor(conn, SOURCE, GA).value)
    conn.commit()
    return value


MAY_13 = [
    ("HB 1409", "action.added"),  # House Agreed Senate Amend or Sub
    ("HB 1409", "action.added"),  # House Sent to Governor
    ("HB 1409", "action.added"),  # House Date Vetoed by Governor
    ("HB 1409", "action.added"),  # Veto V7
    ("HB 1409", "bill.vetoed"),
    ("HB 1409", "stage.changed"),  # to the governor
    ("HB 1409", "stage.changed"),  # vetoed
    ("HB 1409", "vote.recorded"),  # Agree to Senate Substitute, 155 to 12
]


# --- backfill silence ------------------------------------------------------------------------


def test_the_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    result = backfill(conn, store)
    assert_silent_backfill(conn, result)
    assert result is not None
    assert result.counts["changed"] == 15
    assert result.counts["token_calls"] == 1
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", GA) == 15
    # Six roll calls: three on the local calendar's bills core holds, three Senate agreements.
    assert (
        count(conn, "select count(*) from core.votes where source_key like 'ga-legis-votes:%%'")
        == 8
    )
    assert result.counts["roll_calls_no_bill"] == 1  # SB 622 is not in core
    value = cursor(conn)
    state = value["state"]["20252026"]
    assert not value["backfill"]
    assert "26547" in state["vote_retry"] and state["vote_retry"]["26547"]["backfill"] is True
    assert len(state["markers"]) == 15
    assert value["watch"] == [
        {"id": 1033, "library": "20252026", "name": "2025-2026 Regular Session", "current": True}
    ]


def test_raw_payloads_are_stored_before_parsing(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    by_source = {
        str(r[0]): int(r[1])
        for r in _rows(conn, "select source, count(*) from ingest.raw_objects group by source")
    }
    # sessions, search page 0, and fifteen bills; the two vote lists and six roll calls
    assert by_source == {SOURCE: 17, VOTES_SOURCE: 8}
    assert count(conn, "select count(*) from ingest.raw_objects where url like '%%token%%'") == 0


def test_a_backfill_resumes_across_starts(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "BACKFILL_BUDGET", 6)
    monkeypatch.setattr(live, "BACKFILL_CHUNK", 4)
    runs = []
    for minute in range(0, 20, 2):
        result = run(conn, store, april_2(), eastern(4, 2, 21, minute))
        assert result is not None
        runs.append(result)
        if not cursor(conn)["backfill"]:
            break
    assert len(runs) == 4  # 15 bills and 6 roll calls, 6 details a start
    assert runs[0].counts["backfill_left"] == 15
    for result in runs:
        assert result.status == "succeeded", result.errors
        assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", GA) == 15
    assert (
        count(conn, "select count(*) from core.votes where source_key like 'ga-legis-votes:%%'")
        == 8
    )


# --- change detection ------------------------------------------------------------------------


def test_a_status_change_and_a_roll_call(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    fake = FakeGeorgia()
    result = run(conn, store, fake, eastern(5, 13, 9))
    assert_changes(conn, result, MAY_13)
    assert result is not None
    assert result.counts["bills"] == 1 + result.counts["rechecked"]
    assert result.counts["changed"] == 1
    assert result.counts["vote_lists_unchanged"] == 1  # the Senate's
    assert fake.calls.count(api.vote_detail_url(26581)) == 1
    assert fake.calls.count(api.vote_detail_url(26579)) == 0  # done in the backfill
    assert (
        count(conn, "select count(*) from core.votes where source_key like 'ga-legis-votes:%%'")
        == 9
    )


def test_a_quiet_poll_fetches_no_detail(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run(conn, store, FakeGeorgia(), eastern(5, 13, 9))
    fake = FakeGeorgia()
    result = run(conn, store, fake, eastern(5, 13, 9, 7))
    assert_idempotent(conn, result)
    assert result is not None and result.counts["pages_unchanged"] == 1
    assert result.counts["vote_lists_unchanged"] == 2
    assert [u for u in fake.calls if "Legislation/detail" in u] == []
    # The roll call waiting for SB 622 is read again from the raw store, not the site (K-271).
    assert [u for u in fake.calls if "Vote/detail" in u] == []
    assert result.counts["vote_details_reused"] == 1
    # Two minutes later the sweep waits for SWEEP_EVERY: the vote lists only.
    fake = FakeGeorgia()
    result = run(conn, store, fake, eastern(5, 13, 9, 9))
    assert result is not None and result.counts["sweeps_skipped"] == 1
    assert not any("Legislation/Search" in u for u in fake.calls)


def test_the_same_payloads_twice_write_nothing(conn: Any, store: LocalRawStore) -> None:
    """Idempotency: with the markers and page digests forgotten, every bill is fetched and
    committed again, and no event is written."""
    backfill(conn, store)
    value = cursor(conn)
    state = value["state"]["20252026"]
    state["markers"], state["pages"], state["lists"], state["done"] = {}, {}, {}, []
    save_cursor(conn, SOURCE, GA, Cursor(value))
    conn.commit()
    result = run(conn, store, april_2(), eastern(4, 2, 21, 10))
    assert_idempotent(conn, result)
    assert result is not None
    assert (result.counts["unchanged"], result.counts["changed"]) == (15, 0)
    assert result.counts["votes_written"] == 0


def test_a_bill_that_failed_in_the_backfill_comes_in_silently(
    conn: Any, store: LocalRawStore
) -> None:
    fake = april_2()
    fake.missing = {69285}
    result = run(conn, store, fake, eastern(4, 2, 21))
    assert result is not None and result.status == "partial"
    assert run_events(conn, result.run_id) == []
    assert cursor(conn)["state"]["20252026"]["retry"] == {
        "69285": {"attempts": 1, "backfill": True}
    }
    result = run(conn, store, april_2(), eastern(4, 3, 9))
    assert result is not None and result.status == "succeeded", result.errors
    assert run_events(conn, result.run_id) == []  # HB 5's history is old news
    assert cursor(conn)["state"]["20252026"]["retry"] == {}
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", GA) == 15


def test_a_changed_shape_stops_the_run(conn: Any, store: LocalRawStore) -> None:
    fake = april_2()
    del fake.rows[HB_1409]["status"]
    with pytest.raises(api.ShapeChanged, match="status"):
        run(conn, store, fake, eastern(4, 2, 21))
    assert count(conn, "select count(*) from ingest.runs where status = 'failed'") == 1


def _rows(conn: Any, sql: str) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql)
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows
