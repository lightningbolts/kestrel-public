"""K-127 Indiana fast adapter against a scratch database (decision 0163).

The IGA payloads are hand-written to the field names the Open States Indiana scraper reads (see
the fixtures' README). No test calls a live source: `ReplayHttp` fails on any URL it was not
given.

Checked here: a first run is a silent backfill (no events, no deliveries); the same payloads
again write nothing; a before-and-after pair writes exactly the expected events; a newly filed
bill is read at the next listing; every bill is re-read within the hour in session (the
target); a hint endpoint that fails costs only the hints; a failed bill is retried; no stored
URL holds the key.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pg8000.dbapi
from kestrel_ingest.adapters.in_iga import endpoints
from kestrel_ingest.adapters.in_iga.live import ROTATION, RUN_EVERY, ensure_in, run_live
from kestrel_ingest.adapters.in_iga.parse import IN
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from wa_wslws.conftest import HOST

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
)

SHAPE = Path(__file__).resolve().parents[1] / "fixtures" / "in_iga" / "shape"
T0 = datetime(2027, 1, 14, 15, 0, tzinfo=UTC)  # 10 AM in Indianapolis
T1 = T0 + timedelta(minutes=20)
API = endpoints.API


def api(name: str) -> Recorded:
    return Recorded((SHAPE / name).read_bytes())


def routes(hb1001: str = "", page2: str = "listing-2027-2.json") -> ReplayHttp:
    """Every URL as IgaHttp sends it (the key travels in a header, never in the URL)."""
    out = {
        endpoints.bills("2027"): api("listing-2027-1.json"),
        f"{API}/2027/bills?page=2": api(page2),
        f"{API}/2027/bills/hb1001": api(f"bill-2027-HB1001{hb1001}.json"),
        f"{API}/2027/bills/hb1001/actions": api(f"actions-2027-HB1001{hb1001}.json"),
        f"{API}/2027/bills/hb1002": api("bill-2027-HB1002.json"),
        f"{API}/2027/bills/sb0001": api("bill-2027-SB1.json"),
        f"{API}/2027/bills/sb0001/actions": api("actions-2027-SB1.json"),
        f"{API}/2027/bills/hc0001": api("bill-2027-HCR1.json"),
        f"{API}/2027/bills/hc0001/actions": api("actions-2027-HCR1.json"),
        f"{API}/2027/bills/sb0002": api("bill-2027-SB2.json"),
        f"{API}/2027/bills/sb0002/actions": api("actions-2027-SB2.json"),
        f"{API}/2027/bills/hb1003": api("bill-2027-HB1003.json"),
        f"{API}/2027/bills/hb1003/actions": api("actions-2027-HB1003.json"),
        endpoints.meetings("2027"): api("meetings-2027.json"),
        f"{API}/2027/meetings/5101": api("meeting-2027-01-14.json"),
        endpoints.calendars("2027"): Recorded(b'{"message": "Not Found"}', status=404),
    }
    return ReplayHttp(out)


def in_session(conn: Any) -> None:
    """Indiana's 2027 session, dated as Open States dates it, so every start runs."""
    ensure_in(conn, "2027")
    conn.cursor().execute(
        "update core.sessions set start_date = '2026-11-17', end_date = '2027-04-29'"
        " where jurisdiction_id = %s and identifier = '2027'",
        (IN,),
    )
    conn.commit()


def run(conn: Any, store: LocalRawStore, http: ReplayHttp, now: datetime) -> RunResult | None:
    return run_live(conn, http, store, now=now)


def backfilled(conn: Any, store: LocalRawStore) -> RunResult | None:
    in_session(conn)
    return run(conn, store, routes(), T0)


def deliveries(scratch_db: str) -> int:
    """app.deliveries, read as the local superuser: the normalizer cannot see the app schema."""
    admin = pg8000.dbapi.connect(host=HOST, database=scratch_db, user="kestrel", password="kestrel")
    try:
        return count(
            admin,
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
        )
    finally:
        admin.close()


def read_at(conn: Any) -> dict[str, str]:
    value = load_cursor(conn, "in-iga", IN).value
    conn.commit()
    return dict(value["read_at"])


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore, scratch_db: str) -> None:
    result = backfilled(conn, store)
    assert_silent_backfill(conn, result)
    assert result is not None
    assert result.counts["changed"] == 4 and result.counts["vehicle_bills"] == 1
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", IN) == 4
    assert (
        count(
            conn,
            "select count(*) from core.bills where jurisdiction_id = %s and stage = 'enacted'",
            IN,
        )
        == 1
    )
    # Rule 5: no event, so no delivery.
    assert deliveries(scratch_db) == 0


def test_no_stored_url_holds_the_key(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    assert count(conn, "select count(*) from ingest.raw_objects where source = 'in-iga'") > 0
    assert count(conn, "select count(*) from ingest.raw_objects where url like '%key%'") == 0
    assert (
        count(
            conn,
            "select count(*) from core.bill_versions v join core.bills b on b.id = v.bill_id"
            " where b.jurisdiction_id = %s and v.url not like 'https://iga.in.gov/pdf-documents/%%'",
            IN,
        )
        == 0
    )


def test_the_same_payloads_again_write_no_new_events(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    http = routes()
    result = run(conn, store, http, T1)
    assert_idempotent(conn, result)
    assert result is not None
    # Today's Judiciary agenda names SB 2 and HB 1001: both are read first.
    assert result.counts["bills_hinted"] == 2
    assert (
        result.counts["calendars_unavailable"] == 1
    )  # a hint endpoint that fails costs only hints
    # K-290: the hinted bills' payloads are the backfill's, byte for byte: not stored again and
    # not committed.
    assert result.counts["same_payload"] >= 2 and "unchanged" not in result.counts
    assert f"{API}/2027/bills/sb0002" in http.urls
    # With the prints forgotten, the same payloads go through the committer: nothing changes.
    value = load_cursor(conn, "in-iga", IN).value
    save_cursor(conn, "in-iga", IN, Cursor({**value, "prints": {}, "hints": {}}))
    again = run(conn, store, routes(), T1 + timedelta(minutes=20))
    assert_idempotent(conn, again)
    assert again is not None and again.counts["unchanged"] >= 2


def test_a_before_and_after_pair_writes_exactly_the_expected_events(
    conn: Any, store: LocalRawStore
) -> None:
    backfilled(conn, store)
    result = run(conn, store, routes("-after"), T1)
    assert_changes(
        conn,
        result,
        [
            ("HB 1001", "action.added"),
            ("HB 1001", "action.added"),
            ("HB 1001", "stage.changed"),
            ("HB 1001", "version.added"),
        ],
    )
    # The next start skips HB 1001 (read 5 minutes ago) and writes nothing new.
    again = run(conn, store, routes("-after"), T1 + RUN_EVERY)
    assert_idempotent(conn, again)


def test_a_newly_filed_bill_is_read_at_the_next_listing(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    later = T0 + timedelta(minutes=31)
    result = run(conn, store, routes(page2="listing-2027-2-new.json"), later)
    assert result is not None and result.counts["bills_new"] == 1
    # A new bill is news: its introduction, actions, sponsor and first version.
    assert_changes(
        conn,
        result,
        [
            ("HB 1003", "action.added"),
            ("HB 1003", "action.added"),
            ("HB 1003", "bill.introduced"),
            ("HB 1003", "sponsor.changed"),
            ("HB 1003", "stage.changed"),
            ("HB 1003", "version.added"),
        ],
    )


def test_every_bill_is_read_within_the_hour(conn: Any, store: LocalRawStore) -> None:
    """The target (decision 0163): with no change list, the rotation alone re-reads every bill
    within an hour of 5-minute starts, whatever the hints do."""
    backfilled(conn, store)
    http = routes()
    del http.routes[endpoints.meetings("2027")]  # no hints at all: an unrecorded URL fails
    http.routes[endpoints.meetings("2027")] = Recorded(b"{}", status=500)
    start = T0 + RUN_EVERY
    now = start
    while now < T0 + ROTATION:
        result = run(conn, store, http, now)
        assert result is not None and result.status == "succeeded", result and result.errors
        now += RUN_EVERY
    stamps = read_at(conn)
    assert set(stamps) == {"HB1001", "HB1002", "SB1", "HCR1", "SB2"}
    assert all(datetime.fromisoformat(s) >= start for s in stamps.values()), stamps


def test_a_failed_bill_is_retried_at_the_next_start(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    http = routes("-after")
    del http.routes[f"{API}/2027/bills/hb1001/actions"]
    first = run(conn, store, http, T1)
    assert first is not None and first.status == "partial"
    assert [e["ref"] for e in first.errors] == ["2027/HB1001"]
    retry = run(conn, store, routes("-after"), T1 + RUN_EVERY)
    assert_changes(
        conn,
        retry,
        [
            ("HB 1001", "action.added"),
            ("HB 1001", "action.added"),
            ("HB 1001", "stage.changed"),
            ("HB 1001", "version.added"),
        ],
    )


def test_a_start_that_flock_skipped_is_made_up(conn: Any, store: LocalRawStore) -> None:
    """The rotation's share is the time since the last start over the hour, and the hints do
    not shrink it: after a 25-minute gap, a start reads 25/60 of the bills on top of the
    agenda bills."""
    backfilled(conn, store)
    result = run(conn, store, routes(), T0 + timedelta(minutes=25))
    assert result is not None and result.status == "succeeded", result and result.errors
    assert result.counts["bills_hinted"] == 2  # SB 2 and HB 1001, from today's agenda
    assert result.counts["bills_rotation"] == 3  # ceil(5 x 25 / 60) of the other three


# --- K-290: a bill read again with the same payloads is not stored or committed (0368) ---------


def test_k290_an_unchanged_rotation_stores_nothing(conn: Any, store: LocalRawStore) -> None:
    """Out of session every bill is read once a day; in session a twelfth of them each start.
    Before K-290 each read stored the bill's JSON and actions pages again and committed the
    bill: the daily run here made 11 requests and stored 11 objects to find nothing changed.
    Now an identical read stores nothing and writes nothing; the requests are the same (the
    API sends no change list)."""
    ensure_in(conn, "2027")  # undated: out of session, a run a day
    run(conn, store, routes(), T0)
    result = run(conn, store, routes(), T0 + timedelta(days=1))
    assert result is not None and result.status == "succeeded", result
    assert_idempotent(conn, result)
    assert result.counts["requests"] == 11
    assert result.counts["same_payload"] == 5 and "unchanged" not in result.counts
    stored = count(conn, "select count(*) from ingest.raw_objects where run_id = %s", result.run_id)
    assert stored == 2  # the two listing pages


def test_k290_the_print_turns_with_the_year() -> None:
    """`parse_bill` reads whether the session has ended (the year turned), so the print holds
    it: the first read after the year turns goes through the committer again."""
    from datetime import datetime as dt

    from kestrel_ingest.adapters.in_iga.live import payload_print
    from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef

    part = RawPart("bill", "u", dt.now(UTC), 200, None, b"{}")
    raw = RawObject(RawRef("in-iga", "2027/HB1001"), (part,))
    assert payload_print(raw, False) == payload_print(raw, False)
    assert payload_print(raw, False) != payload_print(raw, True)
