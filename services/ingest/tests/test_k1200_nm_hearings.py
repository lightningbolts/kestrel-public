"""K-1200 (decision 0975): a New Mexico meeting listed on two schedules is committed once a run.

A live run reads the newest schedules, and one House schedule lists a week of meetings, so the
same meeting is on several of them, each under that schedule's URL. It was committed from each in
turn, so its row flipped between the two URLs on every run. Fixtures and helpers are K-515's; the
archive here adds a second schedule day whose House schedule lists the same meetings.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from typing import Any

import pytest
from fast.kit import Recorded
from kestrel_ingest.adapters.nm_nmlegis import hearings as H
from test_k515_nm_hearings import NOW, body, events_of, run, seed
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

_FIXTURES = (_conn, _scratch_db, _store)
FEB3 = date(2025, 2, 3)
FEB4 = date(2025, 2, 4)


@pytest.fixture()
def conn(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture()
def store(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_store")


@pytest.fixture()
def scratch_db(request: pytest.FixtureRequest) -> str:
    return str(request.getfixturevalue("_scratch_db"))


def two_days(*, newest: bool = True) -> dict[str, Recorded]:
    """The archive with House schedules on February 3 and 4; both list the same meetings. With
    `newest` false, the February 4 House schedule answers 500."""
    house = body("house-2025-02-04.pdf")
    archive = body("archive-2025.html").replace(
        b'<a href="/Agendas/Standing/hSched020425.pdf"',
        b'<a href="/Agendas/Standing/hSched020325.pdf">House Committee Schedule</a>'
        b'<a href="/Agendas/Standing/hSched020425.pdf"',
        1,
    )
    out = {
        H.archive_url(2025): Recorded(archive, "text/html"),
        H.schedule_url("House", FEB3): Recorded(house, "application/pdf"),
        H.schedule_url("House", FEB4): Recorded(house, "application/pdf"),
        H.schedule_url("Senate", FEB4): Recorded(body("senate-2025-02-04.pdf"), "application/pdf"),
    }
    if not newest:
        out[H.schedule_url("House", FEB4)] = Recorded(b"oops", "text/html", status=500)
    return out


def agenda_urls(conn: Any) -> set[str]:
    cur = conn.cursor()
    cur.execute("select distinct agenda_url from core.hearings where source_key like %s",
                (f"{H.PREFIX}%",))  # fmt: skip
    out = {str(r[0]) for r in cur.fetchall()}
    conn.commit()
    return out


def statuses(conn: Any) -> dict[str, str]:
    cur = conn.cursor()
    cur.execute("select source_key, status from core.hearings")
    out = {str(k): str(s) for k, s in cur.fetchall()}
    conn.commit()
    return out


def test_a_meeting_on_two_schedules_is_committed_once_from_the_newest(
    conn: Any, store: Any
) -> None:
    seed(conn)
    first = run(conn, store, two_days(), NOW)
    assert first.status == "succeeded", first.errors
    assert first.counts["hearings_listed_again"] > 0
    house = agenda_urls(conn) - {H.schedule_url("Senate", FEB4)}
    assert house == {H.schedule_url("House", FEB4)}
    again = run(conn, store, two_days(), NOW + timedelta(minutes=5))
    assert again.status == "succeeded", again.errors
    assert again.counts["changed"] == 0  # rewritten on every run before
    assert events_of(conn, again.run_id) == []


def test_an_unreadable_newest_schedule_falls_back_and_cancels_nothing(
    conn: Any, store: Any
) -> None:
    seed(conn)
    run(conn, store, two_days(), NOW)
    before = statuses(conn)
    broken = run(conn, store, two_days(newest=False), NOW + timedelta(minutes=5))
    assert broken.status == "partial"
    # The February 3 schedule's version stands for this run, and nothing is cancelled.
    assert H.schedule_url("House", FEB3) in agenda_urls(conn)
    assert "cancelled" not in set(statuses(conn).values()) - set(before.values())
    assert set(statuses(conn)) == set(before)


def test_the_session_is_ensured_once_a_run(
    conn: Any, store: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(conn)
    calls: list[int] = []
    real = H.ensure_session
    monkeypatch.setattr(H, "ensure_session", lambda c, y: (calls.append(y), real(c, y)))
    run(conn, store, two_days(), NOW)
    assert calls == [2025]


def test_a_meeting_printed_twice_in_one_schedule_ends_as_its_last_printing(
    conn: Any, store: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(conn)
    real = H.parse

    def twice(*args: Any, **kwargs: Any) -> list[Any]:
        found = list(real(*args, **kwargs))
        return found + [replace(found[0], location="Room 999")]

    monkeypatch.setattr(H, "parse", twice)
    run(conn, store, two_days(), NOW)
    cur = conn.cursor()
    cur.execute("select count(*) from core.hearings where location = 'Room 999'")
    assert cur.fetchone()[0] == 2  # one House meeting, one Senate meeting
    conn.commit()
