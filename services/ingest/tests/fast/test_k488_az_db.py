"""K-488 Arizona fast adapter against a scratch database (decision 0540).

The responses are the recorded ones in `fixtures/az_legservice` (the 57th Legislature's second
session, ID 130), and the clock is June 11, 2026, two days before sine die. HCR 2001's
'before' files are its recording cut at June 12 (see the fixtures' README). No test calls the
service: `ReplaySoap` fails on any call it was not given.

Checked here: a first run is a silent backfill (no events, no deliveries); the same responses
again write nothing; a before-and-after pair from BillsUpdated writes exactly the expected
events; a newly listed bill is read at once; a failed BillsUpdated costs only that list; a
failed bill is retried; no stored URL holds a credential; a refused login fails the run.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.adapters.az_legservice import endpoints
from kestrel_ingest.adapters.az_legservice.live import RUN_EVERY, ensure_az, run_live
from kestrel_ingest.adapters.az_legservice.parse import AZ
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from wa_wslws.conftest import HOST

from fast.kit import (
    Unrecorded,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "az_legservice"
T0 = datetime(2026, 6, 11, 17, 0, tzinfo=UTC)  # 10 AM in Phoenix
T1 = T0 + timedelta(minutes=10)
SESSION = "57th-2nd-regular"
SID = 130
BILLS = ("HB2001", "HB2003", "HB4161", "HCR2001", "HR2001", "SB1001", "SB1216", "SCM1001")
OPS = ("BillInfo", "StandingByBillNum", "FloorActionsByBill")


@dataclass
class ReplaySoap:
    """Recorded responses by call URL (the operation and its parameters)."""

    routes: dict[str, bytes | Exception]
    calls: list[str] = field(default_factory=list)
    user_agent: str = "Kestrel/test"

    def call(self, op: str, params: Mapping[str, Any] | None = None) -> Response:
        url = endpoints.call_url(op, params or {})
        self.calls.append(url)
        if url not in self.routes:
            raise Unrecorded(f"no recorded response for {url} (rule 14: never the live service)")
        found = self.routes[url]
        if isinstance(found, Exception):
            raise found
        return Response(url, 200, "text/xml", found)


def url(op: str, **params: Any) -> str:
    return endpoints.call_url(op, params)


def routes(*, after: bool = False, listing: str = "") -> ReplaySoap:
    """Before: HCR 2001 as of June 11 and BillsUpdated with its older stamp. After: both as
    recorded."""
    out: dict[str, bytes | Exception] = {
        url("Sessions"): (FIX / "Sessions.xml").read_bytes(),
        url("BillsBySessionID", SessionID=SID): (
            FIX / f"BillsBySessionID-130{listing}.xml"
        ).read_bytes(),
    }
    updated = (FIX / f"BillsUpdated-130{'' if after else '-before'}.xml").read_bytes()
    for day in ("2026-06-10", "2026-06-11"):
        out[url("BillsUpdated", SessionID=SID, UpdatedDate=day)] = updated
    for bill in BILLS:
        suffix = "-before" if bill == "HCR2001" and not after else ""
        for op in OPS:
            out[url(op, SessionID=SID, BillNum=bill)] = (
                FIX / f"{op}-130-{bill}{suffix}.xml"
            ).read_bytes()
    return ReplaySoap(out)


def in_session(conn: Any) -> None:
    """The 57th Legislature's second session, dated as Open States dates it, so every start
    runs."""
    ensure_az(conn, SESSION)
    conn.cursor().execute(
        "update core.sessions set start_date = '2026-01-12', end_date = '2026-06-13'"
        " where jurisdiction_id = %s and identifier = %s",
        (AZ, SESSION),
    )
    conn.commit()


def run(conn: Any, store: LocalRawStore, soap: ReplaySoap, now: datetime) -> RunResult | None:
    return run_live(conn, soap, store, now=now)


def backfilled(conn: Any, store: LocalRawStore) -> RunResult | None:
    in_session(conn)
    return run(conn, store, routes(), T0)


def deliveries(scratch_db: str) -> int:
    admin = pg8000.dbapi.connect(host=HOST, database=scratch_db, user="kestrel", password="kestrel")
    try:
        return count(
            admin,
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
        )
    finally:
        admin.close()


def cursor_value(conn: Any) -> dict[str, Any]:
    value = dict(load_cursor(conn, "az-legservice", AZ).value)
    conn.commit()
    return value


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore, scratch_db: str) -> None:
    result = backfilled(conn, store)
    assert_silent_backfill(conn, result)
    assert result is not None
    assert result.counts["changed"] == 7 and result.counts["empty_bills"] == 0
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", AZ) == 7
    stages = count(
        conn,
        "select count(*) from core.bills where jurisdiction_id = %s and stage = 'enacted'",
        AZ,
    )
    assert stages == 2  # HB 4161 and SB 1216, signed
    assert deliveries(scratch_db) == 0  # rule 5: no event, no delivery
    value = cursor_value(conn)
    assert (value["session"], value["session_id"], value["year"]) == (SESSION, SID, 2026)
    assert "backfill" not in value


def test_every_response_is_stored_raw_and_no_url_holds_a_credential(
    conn: Any, store: LocalRawStore
) -> None:
    result = backfilled(conn, store)
    assert result is not None
    stored = count(conn, "select count(*) from ingest.raw_objects where run_id = %s", result.run_id)
    assert stored == 2 + 3 * 7  # Sessions, the listing, three calls for each of seven bills
    assert (
        count(
            conn,
            "select count(*) from ingest.raw_objects where source = 'az-legservice'"
            " and url not like 'https://www.azleg.gov/xml/legservice.asmx?op=%%'",
        )
        == 0
    )
    assert count(conn, "select count(*) from ingest.raw_objects where url ~* 'password|user'") == 0


def test_the_same_responses_again_write_no_new_events(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    soap = routes()
    result = run(conn, store, soap, T1)
    assert_idempotent(conn, result)
    assert result is not None
    # BillsUpdated lists HCR 2001 and HR 2001 with stamps the backfill never saw: both are read,
    # find the backfill's bytes, and are neither stored nor committed again (K-290).
    assert result.counts["bills_updated"] == 2
    assert result.counts["same_payload"] >= 2 and "unchanged" not in result.counts
    # The stamps are kept: the next start reads neither again.
    again = run(conn, store, routes(), T1 + RUN_EVERY)
    assert again is not None and again.counts["bills_updated"] == 0
    # With the prints forgotten, the same responses go through the committer: nothing changes.
    value = cursor_value(conn)
    save_cursor(conn, "az-legservice", AZ, Cursor({**value, "prints": {}, "stamps": {}}))
    third = run(conn, store, routes(), T1 + 2 * RUN_EVERY)
    assert_idempotent(conn, third)
    assert third is not None and third.counts["unchanged"] >= 2


def test_a_before_and_after_pair_writes_exactly_the_expected_events(
    conn: Any, store: LocalRawStore
) -> None:
    backfilled(conn, store)
    first = run(conn, store, routes(), T1)
    assert_idempotent(conn, first)
    # The next start: BillsUpdated gives HCR 2001 a new stamp; June 12's floor actions in both
    # chambers, its two transmittals and two versions are news.
    result = run(conn, store, routes(after=True), T1 + RUN_EVERY)
    assert result is not None and result.counts["bills_updated"] == 1
    assert_changes(
        conn,
        result,
        [
            *[("HCR 2001", "action.added")] * 6,
            # The Senate failed it, then passed it the same day, and it went to the Secretary of
            # State: the failure is not the end of the bill (decision 0848).
            *[("HCR 2001", "stage.changed")] * 3,
            ("HCR 2001", "version.added"),
            ("HCR 2001", "version.added"),
        ],
    )
    cur = conn.cursor()
    cur.execute("select stage from core.bills where identifier = 'HCR 2001'")
    assert [r[0] for r in cur.fetchall()] == ["to_executive"]
    again = run(conn, store, routes(after=True), T1 + 2 * RUN_EVERY)
    assert_idempotent(conn, again)


def test_a_newly_listed_bill_is_read_at_once(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    result = run(conn, store, routes(listing="-new"), T0 + timedelta(minutes=31))
    assert result is not None and result.counts["bills_new"] == 1
    events = [e for e in run_events(conn, result.run_id) if e[0] == "HB 2003"]
    assert ("HB 2003", "bill.introduced") in events
    assert ("HB 2003", "version.added") in events


def test_a_failed_bills_updated_costs_only_that_list(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    soap = routes()
    for day in ("2026-06-10", "2026-06-11"):
        soap.routes[url("BillsUpdated", SessionID=SID, UpdatedDate=day)] = endpoints.SoapFault(
            "Server was unable to process request."
        )
    result = run(conn, store, soap, T0 + timedelta(hours=2))
    assert result is not None and result.status == "partial"
    assert result.counts["updated_unavailable"] == 1
    assert result.counts["bills_rotation"] >= 1  # the daily rotation goes on


def test_a_failed_bill_is_retried_at_the_next_start(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    soap = routes(after=True)
    del soap.routes[url("FloorActionsByBill", SessionID=SID, BillNum="HCR2001")]
    first = run(conn, store, soap, T1)
    assert first is not None and first.status == "partial"
    assert [e["ref"] for e in first.errors] == [f"{SESSION}/HCR2001"]
    retry = run(conn, store, routes(after=True), T1 + RUN_EVERY)
    assert retry is not None and retry.status == "succeeded", retry.errors
    events = run_events(conn, retry.run_id)
    assert events.count(("HCR 2001", "action.added")) == 6


def test_a_refused_login_fails_the_run(conn: Any, store: LocalRawStore) -> None:
    in_session(conn)
    soap = routes()
    soap.routes[url("Sessions")] = endpoints.CredentialsRejected("Invalid creditials provided.")
    with pytest.raises(endpoints.CredentialsRejected):
        run(conn, store, soap, T0)
    assert (
        count(
            conn,
            "select count(*) from ingest.runs"
            " where adapter = 'az-legservice' and status = 'failed'",
        )
        == 1
    )


def test_a_session_the_service_does_not_list_writes_nothing(
    conn: Any, store: LocalRawStore
) -> None:
    """Before the Legislature opens the next session's ID, the run only counts it."""
    soap = routes()
    soap.routes[url("Sessions")] = (
        (FIX / "Sessions.xml").read_bytes().replace(b'Session_ID="131"', b'Session_ID="x"')
    )
    # December 4, 2026: the 58th Legislature's first session is followed (prefiling).
    result = run(conn, store, soap, datetime(2026, 12, 4, 17, 0, tzinfo=UTC))
    assert result is not None and result.status == "succeeded"
    assert result.counts["session_unknown"] == 1
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", AZ) == 0


def test_unfiled_bill_waits_for_rotation(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    soap = routes(after=True)
    info = url("BillInfo", SessionID=SID, BillNum="HCR2001")
    soap.routes[info] = endpoints.SoapFault(f"{info}: Invalid Bill Number value.")
    result = run(conn, store, soap, T1)
    assert result is not None and result.status == "succeeded"
    assert soap.calls.count(info) == 1
    assert not cursor_value(conn)["retry"]
    assert cursor_value(conn)["read_at"]["HCR2001"] == T1.isoformat()


def test_other_soap_fault_still_fails_bill(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    soap = routes(after=True)
    info = url("BillInfo", SessionID=SID, BillNum="HCR2001")
    soap.routes[info] = endpoints.SoapFault(f"{info}: Service unavailable")
    result = run(conn, store, soap, T1)
    assert result is not None and result.status == "partial"
    assert result.errors[0]["ref"] == f"{SESSION}/HCR2001"
