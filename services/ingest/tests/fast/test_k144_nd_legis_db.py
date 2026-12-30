"""K-144 North Dakota fast adapter against a scratch database (decision 0242).

Every response comes from files recorded once (tests/fixtures/nd_legis, rule 14) through the K-105
`ReplayHttp`, which answers If-Modified-Since with a 304. The host keeps no history of its files,
so the earlier state a change-detection test needs is made here from the recorded files: HB 1001
cut back to its Senate passage (its last roll call taken out too), and SB 2008 not yet filed.

Checked here: a first run is a silent backfill; an unchanged poll costs three 304s and stores
nothing; the same payload committed twice writes no events; a before-and-after pair writes exactly
the expected events; a failed bill is retried at the next start; a stopped backfill resumes and
stays silent; and out of session a second start the same day is not due.
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.nd_legis import live
from kestrel_ingest.adapters.nd_legis.live import ensure_nd, run_live
from kestrel_ingest.adapters.nd_legis.parse import ASSEMBLIES_URL, SOURCE, assembly_url
from kestrel_ingest.identity import ND
from kestrel_ingest.pipeline import commit as committer
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.precedence import primary_source
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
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

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "nd_legis"
NOW = datetime(2026, 11, 27, 16, 0, tzinfo=UTC)
BILLS_URL = assembly_url("69-2025", "bills")
ROLLS_URL = assembly_url("69-2025", "roll_call")
HEADERS = json.loads((FIXTURES / "headers.json").read_text())
CUT_ROLL = "202501H00920"  # HB 1001's last roll call: the House's vote on the Senate's changes


def body(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.json.gz").read_bytes())


def http(bills: bytes, rolls: bytes, *, stamp: str = "") -> ReplayHttp:
    """The three files, with their recorded Last-Modified (or `stamp` for a changed file)."""

    def lm(name: str) -> str:
        return stamp or str(HEADERS[name]["last_modified"])

    return ReplayHttp(
        {
            ASSEMBLIES_URL: Recorded(body("assemblies"), last_modified=lm("assemblies")),
            BILLS_URL: Recorded(bills, last_modified=lm("bills")),
            ROLLS_URL: Recorded(rolls, last_modified=lm("roll_call")),
        }
    )


def recorded() -> ReplayHttp:
    return http(body("bills"), body("roll_call"))


def before() -> tuple[bytes, bytes]:
    """The recorded files as they stood before HB 1001's last steps and SB 2008's filing."""
    bills = json.loads(body("bills"))
    hb = bills["bills"]["1001"]
    cut = next(
        i for i, a in enumerate(hb["actions"]) if a["description"] == "Returned to House (12)"
    )
    hb["actions"] = hb["actions"][:cut]
    hb["current_status"] = "Passed in Senate"
    del bills["bills"]["2008"]
    rolls = json.loads(body("roll_call"))
    rolls["roll_call"] = [
        r for r in rolls["roll_call"] if r["id"] != CUT_ROLL and r["bill"] != "SB 2008"
    ]
    return json.dumps(bills).encode(), json.dumps(rolls).encode()


def in_session(conn: Any) -> None:
    """A dated North Dakota session that covers NOW, so every start is due."""
    ensure_nd(conn, "69-2025")
    conn.cursor().execute(
        "update core.sessions set start_date = '2026-11-01', end_date = '2026-12-31'"
        " where jurisdiction_id = %s and identifier = '69'",
        (ND,),
    )
    conn.commit()


def run(conn: Any, client: ReplayHttp, store: LocalRawStore, now: datetime = NOW) -> RunResult:
    result = run_live(conn, client, store, now=now)
    assert result is not None
    return result


def raw_rows(conn: Any) -> int:
    return count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE)


def cursor(conn: Any) -> dict[str, Any]:
    return load_cursor(conn, SOURCE, ND).value


# --- tests ---------------------------------------------------------------------------------------


def test_nd_legis_is_north_dakotas_primary_source() -> None:
    assert primary_source(ND) == SOURCE


def test_a_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    in_session(conn)
    result = run(conn, recorded(), store)
    assert_silent_backfill(conn, result)
    assert result.counts["changed"] == 9
    assert count(conn, "select count(*) from core.bill_events") == 0
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", ND) == 9
    assert count(conn, "select count(*) from core.votes") == 25
    assert raw_rows(conn) == 3  # assemblies, bills, roll_call
    state = cursor(conn)
    assert state["assembly"] == "69-2025" and len(state["digests"]) == 9
    assert "backfill" not in state
    assert state["validators"][BILLS_URL] == {"last_modified": HEADERS["bills"]["last_modified"]}


def test_an_unchanged_poll_costs_three_304s_and_stores_nothing(
    conn: Any, store: LocalRawStore
) -> None:
    in_session(conn)
    run(conn, recorded(), store)
    client = recorded()
    result = run(conn, client, store, NOW + timedelta(minutes=5))
    assert result.status == "succeeded"
    assert client.urls == [ASSEMBLIES_URL, BILLS_URL, ROLLS_URL]
    assert result.counts["files_unchanged"] == 3 and result.counts["requests"] == 3
    assert raw_rows(conn) == 3
    assert run_events(conn, result.run_id) == []


def test_the_same_payload_twice_writes_no_events(conn: Any, store: LocalRawStore) -> None:
    """Idempotency: every bill of the same files committed again by a live run."""
    in_session(conn)
    run(conn, recorded(), store)
    state = cursor(conn)
    save_cursor(conn, SOURCE, ND, Cursor({**state, "digests": {}, "validators": {}}))
    result = run(conn, recorded(), store, NOW + timedelta(minutes=5))
    assert_idempotent(conn, result)
    assert result.counts["bills"] == 9 and result.counts["unchanged"] == 9


def test_a_before_and_after_pair_writes_exactly_the_expected_events(
    conn: Any, store: LocalRawStore
) -> None:
    in_session(conn)
    assert_silent_backfill(conn, run(conn, http(*before()), store))
    result = run(
        conn,
        http(body("bills"), body("roll_call"), stamp="Fri, 27 Nov 2026 16:03:00 GMT"),
        store,
        NOW + timedelta(minutes=5),
    )
    assert result.counts["bills"] == 2  # HB 1001 moved, SB 2008 is new; nothing else
    assert_changes(conn, result, EXPECTED)


EXPECTED = [
    # HB 1001, eight new actions: the House concurs in the Senate's amendments and passes it
    # again (its roll call), then the signatures and the filing. It had passed both chambers
    # already, so it moves to the governor and then to law.
    *[("HB 1001", "action.added")] * 8,
    ("HB 1001", "bill.enacted"),
    ("HB 1001", "stage.changed"),  # passed_both > to_executive
    ("HB 1001", "stage.changed"),  # to_executive > enacted
    ("HB 1001", "vote.recorded"),
    # SB 2008: new, heard five times, and failed on the Senate floor.
    ("SB 2008", "bill.introduced"),
    *[("SB 2008", "action.added")] * 4,
    *[("SB 2008", "hearing.scheduled")] * 5,
    ("SB 2008", "sponsor.changed"),
    *[("SB 2008", "stage.changed")] * 3,  # in_committee, passed_committee, dead
    ("SB 2008", "version.added"),
    ("SB 2008", "vote.recorded"),
]


def test_a_failed_bill_is_retried_at_the_next_start(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    in_session(conn)
    run(conn, http(*before()), store)
    real = committer.commit_snapshot
    calls = {"n": 0}

    def flaky(c: Any, snap: Any, **kw: Any) -> Any:
        if snap.identifier == "SB 2008" and calls["n"] == 0:
            calls["n"] += 1
            raise RuntimeError("database hiccup")
        return real(c, snap, **kw)

    monkeypatch.setattr(committer, "commit_snapshot", flaky)
    after = http(body("bills"), body("roll_call"), stamp="Fri, 27 Nov 2026 16:03:00 GMT")
    first = run(conn, after, store, NOW + timedelta(minutes=5))
    assert first.status == "partial"
    assert [e["ref"] for e in first.errors] == ["2008"]
    assert "2008" not in cursor(conn)["digests"]
    assert BILLS_URL not in cursor(conn)["validators"]  # so the next start reads the files again
    second = run(conn, after, store, NOW + timedelta(minutes=10))
    assert second.status == "succeeded" and second.counts["bills"] == 1
    assert ("SB 2008", "bill.introduced") in run_events(conn, second.run_id)
    assert run_events(conn, first.run_id) == [e for e in EXPECTED if e[0] == "HB 1001"]


def test_a_stopped_backfill_resumes_and_stays_silent(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    in_session(conn)
    monkeypatch.setattr(live, "BACKFILL_CHUNK", 4)
    real = committer.commit_snapshot

    def stop_at_hb_1628(c: Any, snap: Any, **kw: Any) -> Any:
        if snap.identifier == "HB 1628":
            raise KeyboardInterrupt  # the process is stopped mid-backfill
        return real(c, snap, **kw)

    monkeypatch.setattr(committer, "commit_snapshot", stop_at_hb_1628)
    with pytest.raises(KeyboardInterrupt):
        run(conn, recorded(), store)
    conn.rollback()  # the stopped process's open transaction dies with it
    state = cursor(conn)
    assert state["backfill"] is True and len(state["digests"]) == 4  # the first chunk
    monkeypatch.setattr(committer, "commit_snapshot", real)
    result = run(conn, recorded(), store, NOW + timedelta(minutes=5))
    assert_silent_backfill(conn, result)
    # The second chunk's HB 1540 was committed before the stop but not yet saved in the cursor:
    # it is read again and found unchanged.
    assert (result.counts["changed"], result.counts["unchanged"]) == (4, 1)
    assert "backfill" not in cursor(conn) and len(cursor(conn)["digests"]) == 9


def test_out_of_session_a_second_start_within_the_idle_pace_is_not_due(
    conn: Any, store: LocalRawStore
) -> None:
    ensure_nd(conn, "69-2025")  # no dates: not in session
    run(conn, recorded(), store)
    assert run_live(conn, recorded(), store, now=NOW + timedelta(minutes=2)) is None
    assert run_live(conn, recorded(), store, now=NOW + timedelta(hours=24)) is not None
