"""K-403: Alabama between sessions checks its change list at every idle start and sweeps the
whole session once a day (decision 0461).

Alabama already splits the two: `alChanges` since yesterday, skipped by its bytes when they
match the last poll's, and once a Central day the same list from the session's start
(`full_on`). With the 5-minute idle pace the cheap check runs at every due start and the sweep
stays daily. The server is `FakeAlison` (rule 14); its fake client counts the requests.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.al_alison import live
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.raw_store import LocalRawStore

from fast.al_fake import SESSION, FakeAlison, rest_json

CUT = date(2026, 5, 12)  # the session's last day: every recorded row is in


def current_special_session() -> bytes:
    """The recorded REST session list with only the special session flagged current, as the site
    flags its latest session between sessions, so it stays watched after its dates end. Every
    session is marked ended, so none is taken as the one ahead (decision 0490)."""
    doc = rest_json("sessions")
    for s in doc:
        s["current"] = s["abbreviation"] == SESSION
        s["ended"] = True
    return json.dumps(doc).encode()


def central(month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=UTC) + timedelta(hours=5)


def run(conn: Any, store: LocalRawStore, now: datetime) -> tuple[bool, FakeAlison]:
    fake = FakeAlison(CUT)
    return live.run_live(conn, fake, store, now=now) is not None, fake


def since(fake: FakeAlison) -> list[str]:
    return [v["since"] for op, v in fake.requests if op == "alChanges"]


def test_between_sessions_the_check_runs_every_idle_start_and_the_sweep_daily(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("fast.al_fake.sessions_body", current_special_session)
    assert idle_every("al-alison") == fast.IDLE
    ran, _ = run(conn, store, central(5, 4, 21))  # the backfill, in session
    assert ran
    # June 20: the session ended June 16, so Alabama is between sessions.
    ran, first = run(conn, store, central(6, 20, 9))
    assert ran and since(first) == [live.FULL_SINCE]  # the day's first start sweeps
    swept = len(first.requests)
    # Three minutes later: within the idle pace, nothing is asked.
    ran, early = run(conn, store, central(6, 20, 9, 3))
    assert not ran and early.requests == []
    # Five minutes after the sweep: the cheap check, the change list since yesterday only.
    ran, check = run(conn, store, central(6, 20, 9, 5))
    assert ran and since(check) == ["2026-06-19"]
    assert len(check.requests) < swept
    ops = [op for op, _ in check.requests]
    assert "alBillParts" not in ops and ops.count("alChanges") == 1
    # And again five minutes on, the same cheap check: no second sweep that day.
    ran, again = run(conn, store, central(6, 20, 9, 10))
    assert ran and since(again) == ["2026-06-19"]
    assert len(again.requests) == len(check.requests)
    # The next Central day's first start sweeps again.
    ran, next_day = run(conn, store, central(6, 21, 9))
    assert ran and since(next_day) == [live.FULL_SINCE]
