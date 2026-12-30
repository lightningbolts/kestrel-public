"""K-139 Maine fast adapter against a scratch database (decision 0149, section 1).

The fixtures were recorded once from the Bill Tracker backend (tests/fixtures/me_legislature,
`kestrel_ingest.adapters.me_legislature.record`). The backfill runs on 2026-04-14 after LD 127's
House roll call 819; the live run on 2026-04-30, after the 132nd adjourned. Between them LD 127
gained four stamps and four roll calls and died at sine die, LD 323 became law without the
Governor's signature (a change to the bill's own fields, not a stamp), and the House received
a communication, which is not a bill. No test calls the backend (rule 14).
"""

from __future__ import annotations

import gzip
import json
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from kestrel_ingest.adapters.me_legislature import endpoints
from kestrel_ingest.adapters.me_legislature.live import GOVERNOR_WINDOW, run_live
from kestrel_ingest.adapters.me_legislature.parse import ME, SOURCE
from kestrel_ingest.adapters.me_legislature.sessions import ensure_me
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.raw_store import LocalRawStore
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

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "me_legislature"
EASTERN = ZoneInfo("America/New_York")
BACKFILL_AT = datetime(2026, 4, 14, 21, 0, tzinfo=EASTERN).astimezone(UTC)
LIVE_AT = datetime(2026, 4, 30, 12, 0, tzinfo=EASTERN).astimezone(UTC)
BACKFILL = (
    "sessions",
    "members",
    "last-stamp",
    "last-rollcall",
    "governor-backfill",
    "backfill-page",
)
LIVE = ("sessions", "members", "stamps-live", "rollcalls-live", "governor-live", "items-live")


def body(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.json.gz").read_bytes())


def manifest() -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = json.loads((FIXTURES / "manifest.json").read_text())
    return result


def replay(*names: str, edit: Callable[[str, bytes], bytes] | None = None) -> ReplayHttp:
    """The runner's URLs, each answered by its recorded fixture. A live day also answers the
    sweep (K-275): out of session the daily run reads the legislature again, 100 bills a page."""
    m = manifest()
    http = ReplayHttp(
        {m[n]["runner_url"]: Recorded(edit(n, body(n)) if edit else body(n)) for n in names}
    )
    if "items-live" in names:
        http.routes[endpoints.session_items(16, 0)] = Recorded(swept())
    return http


def swept() -> bytes:
    """The legislature's bills as the live day's sweep reads them: the real read of the items,
    without the communication (the sweep's URL asks for LDs only)."""
    return json.dumps([i for i in json.loads(body("items-live")) if i["LDNum"]]).encode()


def in_session(conn: Any) -> None:
    """The 132nd and its second regular session (January 7 to sine die on April 29, 2026)."""
    ensure_me(conn, 132)
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, parent_id, identifier, name, kind,"
        " bill_numbering, start_date, end_date) select %s, id, '132-2',"
        " '132nd Legislature, Second Regular Session', 'regular', false, '2026-01-07',"
        " '2026-04-29' from core.sessions where jurisdiction_id = %s and identifier = '132'"
        " on conflict do nothing",
        (ME, ME),
    )
    conn.commit()


def backfill(conn: Any, store: LocalRawStore) -> Any:
    in_session(conn)
    return run_live(conn, replay(*BACKFILL), store, now=BACKFILL_AT)


def bill_stage(conn: Any, number: int) -> str:
    cur = conn.cursor()
    cur.execute(
        "select b.stage from core.bills b join core.sessions s on s.id = b.session_id"
        " where b.jurisdiction_id = %s and s.identifier = '132' and b.bill_type = 'LD'"
        " and b.base_number = %s",
        (ME, number),
    )
    stage = str(cur.fetchone()[0])
    conn.commit()
    return stage


# --- the required checks -------------------------------------------------------------------------


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    first = backfill(conn, store)
    assert_silent_backfill(conn, first)
    assert first is not None and first.counts["changed"] == 2
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", ME) == 2
    # Raw first (rule 3): sessions and members, the start reads, and the page.
    assert (
        count(conn, "select count(*) from ingest.raw_objects where run_id = %s", first.run_id) == 6
    )
    value = load_cursor(conn, SOURCE, ME).value
    assert value["stamp_id"] == 339803 and value["rollcall_id"] == 15978
    assert "backfill" not in value
    assert bill_stage(conn, 323) == "passed_both"


def test_new_stamps_roll_calls_and_a_signature_alert_once(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    live = run_live(conn, replay(*LIVE), store, now=LIVE_AT)
    assert_changes(
        conn,
        live,
        [
            ("LD 127", "action.added"),
            ("LD 127", "action.added"),
            ("LD 127", "action.added"),
            ("LD 127", "action.added"),
            ("LD 127", "stage.changed"),
            ("LD 127", "vote.recorded"),
            ("LD 127", "vote.recorded"),
            ("LD 127", "vote.recorded"),
            ("LD 127", "vote.recorded"),
            ("LD 323", "action.added"),
            ("LD 323", "bill.enacted"),
            ("LD 323", "stage.changed"),
        ],
    )
    assert live is not None
    assert live.counts["not_bills"] == 1  # the communication
    # three change lists, sessions, members, one batch, and the out-of-session sweep (K-275),
    # whose two bills were read already this run
    assert live.counts["requests"] == 7
    assert bill_stage(conn, 127) == "dead"
    assert bill_stage(conn, 323) == "enacted"
    value = load_cursor(conn, SOURCE, ME).value
    assert value["stamp_id"] == 340819 and value["rollcall_id"] == 15989
    assert value["retry"] == {} and value["votes"] == {}


def test_the_same_payloads_twice_write_no_new_events(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    after_backfill = load_cursor(conn, SOURCE, ME).value
    run_live(conn, replay(*LIVE), store, now=LIVE_AT)
    # The cursor goes back to where the backfill left it, so the same feeds and the same bills
    # are read and committed again.
    save_cursor(conn, SOURCE, ME, Cursor(after_backfill))
    again = run_live(conn, replay(*LIVE), store, now=LIVE_AT + timedelta(minutes=2))
    assert_idempotent(conn, again)
    assert again is not None and again.counts["unchanged"] == 2


def test_a_quiet_poll_reads_three_change_lists_and_nothing_else(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    run_live(conn, replay(*LIVE), store, now=LIVE_AT)
    next_day = LIVE_AT + timedelta(days=1)
    http = replay("stamps-quiet", "rollcalls-quiet", "sessions", "members")
    http.routes[endpoints.session_items(16, 0)] = Recorded(swept())
    # The governor's list a day later: the recorded list of April 30 stands in (no new action).
    since = next_day.astimezone(EASTERN).date() - GOVERNOR_WINDOW
    http.routes[endpoints.governor_since(since)] = Recorded(body("governor-live"))
    quiet = run_live(conn, http, store, now=next_day)
    assert_idempotent(conn, quiet)
    # Out of session the day's one run also reads the reference lists and sweeps the
    # legislature (K-275): one page here, whose two bills hash the same as the stored ones.
    assert quiet is not None and quiet.counts["requests"] == 6
    assert quiet.counts["items_changed"] == 0
    assert quiet.counts["hash_skipped"] == 2 and quiet.counts["changed"] == 0


def test_out_of_session_a_second_start_within_the_idle_pace_is_not_due(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    run_live(conn, replay(*LIVE), store, now=LIVE_AT)  # April 30: after sine die
    assert run_live(conn, ReplayHttp({}), store, now=LIVE_AT + timedelta(minutes=2)) is None


def test_stored_roll_calls_add_up(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run_live(conn, replay(*LIVE), store, now=LIVE_AT)
    cur = conn.cursor()
    cur.execute(
        "select v.id, v.reported_counts, (select jsonb_object_agg(position, n) from"
        " (select position, count(*) n from core.vote_casts c where c.vote_id = v.id"
        " group by position) x) from core.votes v join core.bills b on b.id = v.bill_id"
        " where b.jurisdiction_id = %s",
        (ME,),
    )
    rows = cur.fetchall()
    conn.commit()
    assert len(rows) == 6  # two before the backfill's cursor, four after it, all on LD 127
    for _id, reported, cast in rows:
        positions = {"aye": "aye", "nay": "nay", "excused": "excused", "absent": "absent"}
        for label, n in reported.items():
            assert cast.get(positions[label], 0) == n, (reported, cast)


def test_a_changed_shape_stops_the_run_and_keeps_the_cursor(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    before = load_cursor(conn, SOURCE, ME).value

    def drop_stamp_text(name: str, raw: bytes) -> bytes:
        if name != "stamps-live":
            return raw
        rows = json.loads(raw)
        for row in rows:
            row.pop("StampText")
        return json.dumps(rows).encode()

    with pytest.raises(ValueError, match="Stamp: field StampText is missing"):
        run_live(conn, replay(*LIVE, edit=drop_stamp_text), store, now=LIVE_AT)
    assert load_cursor(conn, SOURCE, ME).value == before
    cur = conn.cursor()
    cur.execute(
        "select status, errors::text from ingest.runs where adapter = %s order by id desc limit 1",
        (SOURCE,),
    )
    status, errors = cur.fetchone()
    conn.commit()
    assert status == "failed" and "StampText is missing" in errors


def test_a_shape_change_inside_a_bill_stops_the_run(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)

    def unknown_vote(name: str, raw: bytes) -> bytes:
        if name != "items-live":
            return raw
        items = json.loads(raw)
        items[0]["Rollcalls"][-1]["RollcallDetails"][0]["Vote"] = "Q"
        return json.dumps(items).encode()

    with pytest.raises(ValueError, match="vote code 'Q'"):
        run_live(conn, replay(*LIVE, edit=unknown_vote), store, now=LIVE_AT)
    assert run_events(conn, -1) == []


def test_session_rows_for_the_133rd_are_dated(conn: Any) -> None:
    ensure_me(conn, 133)
    cur = conn.cursor()
    cur.execute(
        "select identifier, kind, start_date, end_date from core.sessions"
        " where jurisdiction_id = %s order by identifier",
        (ME,),
    )
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    assert rows == [
        ("133", "biennium", None, None),
        ("133-1", "regular", date(2026, 12, 2), date(2027, 6, 16)),
        ("133-2", "regular", date(2028, 1, 5), date(2028, 4, 19)),
    ]


def test_the_backfill_page_is_the_first_page_of_the_session() -> None:
    assert manifest()["backfill-page"]["runner_url"] == endpoints.session_items(16, 0)


def test_every_recorded_roll_call_adds_up() -> None:
    from kestrel_ingest.adapters.me_legislature import parse

    snaps = parse.snapshots(
        body("items-live"), parse.sessions(body("sessions")), parse.members(body("members"))
    )
    votes = [v for s in snaps for v in s.votes]
    assert votes and all(counts_match(v) is True for v in votes)
