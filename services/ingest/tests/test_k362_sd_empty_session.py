"""K-362: South Dakota keeps polling when the new session has no bills yet (decision 0433).

On 2026-11-30 the Legislature marked session 174 (2027) current. Its BillStatus answers
`{"Bills":[],"ActionLogs":[]}`, an object, where a session with bills answers a list. Both
bodies were recorded on 2026-12-01 (tests/fixtures/sd_legislature_k362): the Sessions list with
174 current, and the empty BillStatus of 174. The 2026 side is the K-142 recording
(tests/fixtures/sd_legislature). No test calls the site (rule 14).
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pg8000
import pytest
from fast.kit import Recorded, ReplayHttp, count, run_events, run_kind
from fast.test_k142_sd_db import open_session
from fast.test_k279_sd_legislature_incremental import BEFORE
from fast.test_k279_sd_legislature_incremental import serve as serve_2026
from kestrel_ingest.adapters.sd_legislature import parse as p
from kestrel_ingest.adapters.sd_legislature.live import run_live
from kestrel_ingest.adapters.sd_legislature.record import fixture_name
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor
from wa_wslws.conftest import HOST, conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "sd_legislature_k362"
NEW = 174  # the 2027 session's SessionId
SWITCHED = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)  # noon in Pierre, out of session


def body(url: str) -> bytes:
    return gzip.decompress((FIXTURES / fixture_name(url)).read_bytes())


def serve() -> ReplayHttp:
    return ReplayHttp(
        {
            p.sessions_url(): Recorded(body(p.sessions_url())),
            p.bill_status_url(NEW): Recorded(body(p.bill_status_url(NEW))),
        }
    )


def deliveries(scratch_db: str) -> int:  # noqa: F811
    """app.deliveries, read as the local superuser: the normalizer cannot see the app schema."""
    admin = pg8000.dbapi.connect(host=HOST, database=scratch_db, user="kestrel", password="kestrel")
    try:
        return count(
            admin,
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
        )
    finally:
        admin.close()


# --- the parser ----------------------------------------------------------------------------------


def test_the_recorded_sessions_list_names_2027_current() -> None:
    current = p.current_session(p.parse_sessions(body(p.sessions_url())))
    assert (current.session_id, current.identifier, current.special) == (NEW, "2027", False)


def test_the_empty_session_object_is_zero_bills() -> None:
    assert body(p.bill_status_url(NEW)) == b'{"Bills":[],"ActionLogs":[]}'
    assert p.parse_bill_status(body(p.bill_status_url(NEW))) == []


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"Bills": []},
        {"ActionLogs": []},
        {"Bills": None, "ActionLogs": []},
        {"Bills": [], "ActionLogs": None},
        {"Bills": {}, "ActionLogs": []},
        {"Bills": [], "ActionLogs": [], "Session": 174},
        {"Bills": [{"BillId": 1, "BillType": "HB", "BillNumberOnly": 1001}], "ActionLogs": []},
        {"Bills": [], "ActionLogs": [{"ActionLogId": 1}]},
        {"bills": [], "actionLogs": []},
    ],
)
def test_any_other_object_still_raises(payload: dict[str, Any]) -> None:
    with pytest.raises(p.ShapeError):
        p.parse_bill_status(json.dumps(payload).encode())


@pytest.mark.parametrize("raw", [b"null", b'"none"', b"7", b"not json"])
def test_a_body_that_is_neither_still_raises(raw: bytes) -> None:
    with pytest.raises(p.ShapeError):
        p.parse_bill_status(raw)


# --- the runner ----------------------------------------------------------------------------------


def test_the_switch_to_an_empty_session_succeeds_and_writes_nothing(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    scratch_db: str,  # noqa: F811
) -> None:
    """2026 backfilled, then the site names 2027 current with no bills: the run succeeds as a
    live run, lists zero bills, reads no bill page, and writes no event and no delivery."""
    open_session(conn)
    first = run_live(conn, serve_2026(), store, now=BEFORE)
    assert first is not None and first.status == "succeeded", first and first.errors
    bills_2026 = count(conn, "select count(*) from core.bills")
    assert bills_2026 == 8

    http = serve()
    switched = run_live(conn, http, store, now=SWITCHED)
    assert switched is not None and switched.status == "succeeded", switched and switched.errors
    assert run_kind(conn, switched.run_id) == "live"
    assert switched.counts["bills_listed"] == 0
    assert switched.counts["new_session"] == 1
    assert switched.counts["bills_changed"] == 0
    assert http.urls == [p.sessions_url(), p.bill_status_url(NEW)]
    assert run_events(conn, switched.run_id) == []
    assert deliveries(scratch_db) == 0
    # The 2026 bills stay stored; only the cursor moved to 2027, with nothing read yet.
    assert count(conn, "select count(*) from core.bills") == bills_2026
    cursor = load_cursor(conn, p.SOURCE, p.SD).value
    assert (cursor["session_id"], cursor["session"]) == (NEW, "2027")
    assert cursor["bills"] == {} and cursor["retry"] == {} and cursor["recent"] == {}
    assert (
        count(
            conn,
            "select count(*) from core.sessions where jurisdiction_id = %s and identifier = '2027'",
            p.SD,
        )
        == 1
    )

    # The next day's run polls the same empty body: it succeeds again and stores nothing new.
    http = serve()
    again = run_live(conn, http, store, now=SWITCHED + timedelta(days=1))
    assert again is not None and again.status == "succeeded", again and again.errors
    assert again.counts["bills_listed"] == 0 and again.counts["unchanged_polls"] == 1
    assert run_events(conn, again.run_id) == []
    assert deliveries(scratch_db) == 0


def test_a_first_run_on_an_empty_session_succeeds(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    scratch_db: str,  # noqa: F811
) -> None:
    """No cursor yet and the current session is empty: the backfill lists zero bills and
    finishes, so the next run is live."""
    result = run_live(conn, serve(), store, now=SWITCHED)
    assert result is not None and result.status == "succeeded", result and result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    assert result.counts["bills_listed"] == 0
    assert run_events(conn, result.run_id) == []
    assert deliveries(scratch_db) == 0
    cursor = load_cursor(conn, p.SOURCE, p.SD).value
    assert cursor["session_id"] == NEW and cursor["backfill"] is None
