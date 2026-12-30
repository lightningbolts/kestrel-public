"""K-1211 New Jersey: every meeting of a day is kept, at the time the Legislature prints
(decision 0980).

`schedules-same-day.json` holds nine rows recorded from njleg.state.nj.us on 2026-12-28: the
Assembly Budget Committee's three hearings of May 20 and two of May 11, a Senate committee's public
hearing and meeting at one time on November 30, and one meeting each in winter and in October. All
nine are labelled '-05:00'.

Checked here: each time equals the printed one, in summer too; all nine are stored, and again
change nothing; rows stored before this change move to the right times with no event and no
cancellation; and on a day still ahead, a new time, an added meeting and a dropped one each touch
only the meeting they are about.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fast.kit import Recorded, ReplayHttp, assert_idempotent, count
from kestrel_ingest.adapters.nj_njleg import hearings as H
from kestrel_ingest.adapters.nj_njleg import hearings_backfill as B
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from test_k511_nj_hearings import EASTERN, body, events_of, run, seed
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

_FIXTURES = (_conn, _scratch_db, _store)
ROWS: list[dict[str, Any]] = json.loads(body("schedules-same-day.json"))[0]
NOW = datetime(2026, 12, 28, 16, 0, tzinfo=UTC)
AHEAD = "2027-01-14"  # winter: a day still ahead of NOW
KEY = f"{H.PREFIX}ASL:{AHEAD}"


@pytest.fixture()
def conn(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture()
def store(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")


@pytest.fixture()
def scratch_db(request: pytest.FixtureRequest) -> str:
    return request.getfixturevalue("_scratch_db")


def site(rows: list[dict[str, Any]]) -> dict[str, Recorded]:
    return {
        H.schedules_url(h): Recorded(
            json.dumps([[r for r in rows if r["Committee_House"][0] == h], []]).encode(),
            "application/json",
        )
        for h in "AS"
    }


def row(hour: int, bill: str) -> dict[str, Any]:
    """An Assembly State and Local Government meeting on AHEAD, as the API writes one."""
    base = next(r for r in ROWS if r["Committee_House"] == "AAN")
    return {
        **base,
        "Committee_House": "ASL",
        "Code_Description": "Assembly State and Local Government",
        "Agenda_Time_Start": f"{AHEAD}T{hour:02d}:00:00-05:00",
        "Agenda_Date_Parameter": f"{AHEAD}-{hour:02d}:00:00",
        "Agenda_Status": "S",
        "AgendaComment": bill,
    }


def stored(conn: Any, prefix: str = H.PREFIX) -> dict[str, tuple[str, str, list[str]]]:
    cur = conn.cursor()
    cur.execute(
        "select h.source_key, h.starts_at, h.status, array(select b.identifier"
        " from core.hearing_items i join core.bills b on b.id = i.bill_id"
        " where i.hearing_id = h.id order by 1) from core.hearings h"
        " where h.source_key like %s",
        (f"{prefix}%",),
    )
    rows = cur.fetchall()
    conn.commit()
    return {
        str(k).removeprefix(prefix): (
            t.astimezone(EASTERN).strftime("%m-%d %H:%M"),
            str(s),
            list(b),
        )
        for k, t, s, b in rows
    }


def live(conn: Any, store: LocalRawStore, rows: list[dict[str, Any]], n: int = 0) -> RunResult:
    result = run(conn, store, site(rows), NOW + n * timedelta(minutes=5))
    assert result.status == "succeeded", result.errors
    return result


def test_each_time_is_the_one_the_legislature_prints() -> None:
    assert {r["Agenda_Time_Start"][-6:] for r in ROWS} == {"-05:00"}
    meetings = H.parse_schedules(json.dumps([ROWS]).encode())
    assert len(meetings) == len(ROWS) == 9
    for r, m in zip(ROWS, meetings, strict=True):
        assert m.starts_at.strftime("%I:%M %p").lstrip("0") == r["AgendaTime"]
        assert m.starts_at.date().isoformat() == r["Agenda_Date_Parameter"][:10]
    assert {m.starts_at.utcoffset() for m in meetings} == {timedelta(hours=-5), timedelta(hours=-4)}


def test_every_meeting_of_a_day_is_stored_and_again_changes_nothing(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    live(conn, store, ROWS)
    held = stored(conn)
    assert len(held) == 9
    assert sorted(v[0] for k, v in held.items() if k.startswith("ABUB:2026-05-20")) == [
        "05-20 10:00",
        "05-20 11:00",
        "05-20 13:00",
    ]
    assert [v[0] for k, v in held.items() if k.startswith("SCU")] == ["11-30 10:00"] * 2
    again = run(conn, store, site(ROWS), NOW + timedelta(minutes=5), force=True)
    assert_idempotent(conn, again)
    # The order the API lists them in does not matter.
    assert_idempotent(conn, run(conn, store, site(ROWS[::-1]), NOW, force=True))
    assert stored(conn) == held


def test_rows_stored_before_this_change_move_quietly(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(conn)

    def old_when(r: dict[str, Any]) -> datetime:
        return datetime.fromisoformat(r["Agenda_Time_Start"]).astimezone(EASTERN)

    with monkeypatch.context() as m:
        m.setattr(H, "_when", old_when)
        m.setattr(H, "keyed", lambda conn, meetings, seen=(): meetings)
        live(conn, store, ROWS)
    before = stored(conn)
    assert len(before) == 5 and before["AAN:2026-10-22"][0] == "10-22 15:00"
    result = live(conn, store, ROWS, 1)
    after = stored(conn)
    assert len(after) == 9 and set(before) <= set(after)
    assert after["AAN:2026-10-22"][0] == "10-22 14:00"
    assert after["AAN:2026-02-12"] == before["AAN:2026-02-12"]
    assert events_of(conn, result.run_id) == []
    assert "cancelled" not in {s for _, s, _ in after.values()}
    assert_idempotent(conn, live(conn, store, ROWS, 2))


def test_changes_on_a_day_ahead_touch_only_their_own_meeting(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    first = live(conn, store, [row(13, "A5828")])
    assert events_of(conn, first.run_id) == [("A 5828", "hearing.scheduled")]
    # An earlier meeting is added: the first keeps its key and its bill hears nothing.
    added = live(conn, store, [row(10, "A5830"), row(13, "A5828")], 1)
    assert events_of(conn, added.run_id) == [("A 5830", "hearing.scheduled")]
    assert stored(conn, KEY) == {
        "": ("01-14 13:00", "scheduled", ["A 5828"]),
        ":2": ("01-14 10:00", "scheduled", ["A 5830"]),
    }
    # The later one moves an hour.
    moved = live(conn, store, [row(10, "A5830"), row(14, "A5828")], 2)
    assert events_of(conn, moved.run_id) == [("A 5828", "hearing.changed")]
    # And then leaves the schedule: the day holds one meeting, which keeps its own key.
    dropped = live(conn, store, [row(10, "A5830")], 3)
    assert events_of(conn, dropped.run_id) == [("A 5828", "hearing.changed")]
    assert stored(conn, KEY) == {
        "": ("01-14 14:00", "cancelled", ["A 5828"]),
        ":2": ("01-14 10:00", "scheduled", ["A 5830"]),
    }
    assert_idempotent(conn, live(conn, store, [row(10, "A5830")], 4))


def test_an_only_meeting_with_a_new_time_is_a_change(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    live(conn, store, [row(13, "A5828")])
    result = live(conn, store, [row(15, "A5828")], 1)
    assert events_of(conn, result.run_id) == [("A 5828", "hearing.changed")]
    assert stored(conn, KEY) == {"": ("01-14 15:00", "scheduled", ["A 5828"])}


def test_the_backfill_keeps_every_meeting_too(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    result = B.run(conn, ReplayHttp(site(ROWS)), store, now=NOW)
    assert result.status == "succeeded", result.errors
    assert len(stored(conn)) == 9 and events_of(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.hearings where status = 'cancelled'") == 0
