"""K-1200 (decision 0975): Kansas commits only the hearings that changed, and loses nothing.

Before, every live run compared every meeting row by row. Now a meeting committed whole before
with the same digest is skipped. Checked: an unchanged list commits nothing; a real change alerts;
a bill loaded later is linked; a meeting that leaves and returns is cancelled and restored; a run
killed between a meeting's commit and the memo's save leaves no memo that hides the old text; the
backfill empties the memo; an empty complete list saves an empty memo; the session is ensured once
a run. Fixtures and helpers are K-513's.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

import pytest
from fast.kit import Recorded, ReplayHttp, count
from kestrel_ingest.adapters.ks_kslegislature import hearings as H
from kestrel_ingest.adapters.ks_kslegislature import hearings_backfill as B
from kestrel_ingest.adapters.ks_kslegislature import live as ks_live
from kestrel_ingest.adapters.ks_kslegislature.parse import KS
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor
from test_k513_ks_hearings import (
    BIENNIUM,
    NOW,
    events_of,
    hearing,
    paged,
    recorded,
    routes,
    run,
    seed,
    without,
)
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

_FIXTURES = (_conn, _scratch_db, _store)
JUD = "ks-kslegislature:hearing:ctte_s_jud_1:20260317:1030"
TRN = "ks-kslegislature:hearing:ctte_h_trnsprt_1:20260317:1330"


@pytest.fixture()
def conn(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture()
def store(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_store")


@pytest.fixture()
def scratch_db(request: pytest.FixtureRequest) -> str:
    return str(request.getfixturevalue("_scratch_db"))


def meetings() -> int:
    return len(H.parse(json.dumps(recorded()).encode(), BIENNIUM))


def memo(conn: Any) -> dict[str, str]:
    return dict(load_cursor(conn, H.MEMO, KS).value.get("digests") or {})


def moved_room() -> bytes:
    data = recorded()
    for row in data["results"]:
        if row["committee_kpid"] == "ctte_s_jud_1" and row["hearing_date"] == "2026-03-17":
            row["room"] = "548-S"
    return json.dumps(data).encode()


def room(conn: Any, key: str) -> str:
    cur = conn.cursor()
    cur.execute("select location from core.hearings where source_key = %s", (key,))
    out = str(cur.fetchone()[0])
    conn.commit()
    return out


def test_an_unchanged_list_commits_no_meeting(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    first = run(conn, store, routes(), NOW)
    assert first.counts["hearings_unchanged"] == 0
    rows = count(conn, "select count(*) from core.hearings")
    again = run(conn, store, routes(), NOW + timedelta(minutes=5))
    assert again.status == "succeeded", again.errors
    assert again.counts["hearings_unchanged"] == len(memo(conn)) > 0
    assert again.counts["changed"] == 0
    assert events_of(conn, again.run_id) == []
    assert count(conn, "select count(*) from core.hearings") == rows


def test_the_session_is_ensured_once_a_run(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(conn)
    calls: list[str] = []
    real = ks_live.ensure_ks
    monkeypatch.setattr(ks_live, "ensure_ks", lambda c, b: (calls.append(b), real(c, b)))
    run(conn, store, routes(), NOW)
    assert calls == [BIENNIUM]


def test_a_real_change_after_a_quiet_run_alerts(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes(), NOW)
    run(conn, store, routes(), NOW + timedelta(minutes=5))
    later = run(conn, store, routes(page=moved_room()), NOW + timedelta(minutes=10))
    assert later.status == "succeeded", later.errors
    assert ("HB 2613", "hearing.changed") in events_of(conn, later.run_id)
    assert room(conn, JUD) == "548-S"


def test_a_kill_between_a_commit_and_the_memo_save_hides_nothing(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run that commits the new room dies before the memo is saved; the source then goes back
    to the old room. The memo must not say the old text is what the database holds."""
    seed(conn)
    run(conn, store, routes(), NOW)
    old_room = room(conn, JUD)

    def killed(*args: Any, **kw: Any) -> None:
        raise KeyboardInterrupt("killed")

    monkeypatch.setattr(H, "save_cursor", killed)
    with pytest.raises(KeyboardInterrupt):
        run(conn, store, routes(page=moved_room()), NOW + timedelta(minutes=5))
    conn.rollback()
    monkeypatch.undo()
    assert room(conn, JUD) == "548-S"  # the commit before the kill stands
    assert memo(conn) == {}  # emptied in that commit's own transaction
    back = run(conn, store, routes(), NOW + timedelta(minutes=10))
    assert back.status == "succeeded", back.errors
    assert room(conn, JUD) == old_room


def test_a_bill_loaded_after_its_hearing_is_linked(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    cur = conn.cursor()
    cur.execute("delete from core.bills where identifier = 'HB 2613'")
    conn.commit()
    run(conn, store, routes(), NOW)
    run(conn, store, routes(), NOW + timedelta(minutes=5))
    assert "HB 2613" not in hearing(conn, JUD)[5]
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, content_hash, changed_at)"
        " select %s, id, 'ks-lower', 'HB', 2613, 'HB 2613', 'Title', 'in_committee', '\\x00',"
        " now() from core.sessions where jurisdiction_id = %s and identifier = '2025-2026'",
        (KS, KS),
    )
    conn.commit()
    later = run(conn, store, routes(), NOW + timedelta(minutes=10))
    assert "HB 2613" in hearing(conn, JUD)[5]
    assert ("HB 2613", "hearing.scheduled") in events_of(conn, later.run_id)


def test_a_meeting_that_leaves_and_returns(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes(), NOW)
    run(conn, store, routes(), NOW + timedelta(minutes=5))
    dropped = without("ctte_h_trnsprt_1", "2026-03-17", "1:30 PM")
    gone = run(conn, store, routes(page=dropped), NOW + timedelta(minutes=10))
    assert gone.status == "succeeded", gone.errors
    assert hearing(conn, TRN)[0] == "cancelled"
    assert TRN not in memo(conn)
    back = run(conn, store, routes(), NOW + timedelta(minutes=15))
    assert back.status == "succeeded", back.errors
    assert hearing(conn, TRN)[0] == "scheduled"


def test_a_kill_between_a_cancel_and_the_memo_save_hides_nothing(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a cancel happens in the run that dies; the meeting is back on the next start."""
    seed(conn)
    run(conn, store, routes(), NOW)
    dropped = without("ctte_h_trnsprt_1", "2026-03-17", "1:30 PM")
    known = set(memo(conn))

    def killed(*args: Any, **kw: Any) -> None:
        raise KeyboardInterrupt("killed")

    assert TRN in known
    monkeypatch.setattr(H, "save_cursor", killed)
    with pytest.raises(KeyboardInterrupt):
        run(conn, store, routes(page=dropped), NOW + timedelta(minutes=5))
    conn.rollback()
    monkeypatch.undo()
    assert hearing(conn, TRN)[0] == "cancelled"
    assert memo(conn) == {}
    run(conn, store, routes(), NOW + timedelta(minutes=10))
    assert hearing(conn, TRN)[0] == "scheduled"


def test_the_backfill_empties_a_memo_saved_between_its_pages(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(conn)
    run(conn, store, routes(), NOW)
    saved = load_cursor(conn, H.MEMO, KS)
    real = H._get

    def live_run_saves(*args: Any, **kw: Any) -> Any:
        H.save_cursor(conn, H.MEMO, KS, saved)
        return real(*args, **kw)

    monkeypatch.setattr(H, "_get", live_run_saves)
    B.run(conn, ReplayHttp(paged(2)), store, now=NOW, end=date(2026, 3, 12), limit_pages=1, page=2)
    assert memo(conn) == {}


def test_the_backfill_empties_the_memo(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes(), NOW)
    assert memo(conn)
    B.run(conn, ReplayHttp(paged(2)), store, now=NOW, end=date(2026, 3, 12), limit_pages=1, page=2)
    assert memo(conn) == {}
    again = run(conn, store, routes(), NOW + timedelta(minutes=5))
    assert again.counts["hearings_unchanged"] == 0


def test_an_empty_complete_list_saves_an_empty_memo(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes(), NOW)
    assert memo(conn)
    empty = json.dumps({"count": 0, "next_offset": None, "results": []}).encode()
    run(conn, store, {H.hearings_url(BIENNIUM, 0, H.PAGE): Recorded(empty, "application/json")},
        NOW + timedelta(minutes=5))  # fmt: skip
    assert memo(conn) == {}


def test_a_new_day_commits_every_meeting(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes(), NOW)
    tomorrow = run(conn, store, routes(), NOW + timedelta(days=1))
    assert tomorrow.counts["hearings_unchanged"] == 0
    assert meetings() > 0
