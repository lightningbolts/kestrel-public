"""K-138 New Hampshire live runner against a scratch database (decision 0189).

The dump files were recorded once from `gc.nh.gov/dynamicdatadump/` (tests/fixtures/nh_gencourt).
The General Court keeps no history of its files, so an earlier poll is made from the recorded
files: Docket rows entered and last edited by a time, roll calls the summary had by then (the
House's by vote time, the Senate's by their entry stamp), and their positions. Five bills keep
the database small. No test calls a live source (rule 14).

Checked here: a first run is a silent backfill; a regenerated but unchanged dump writes nothing;
an unchanged poll costs three requests and stores nothing; a Docket row with roll call totals
alerts once, and the positions that follow the next morning join that vote without a second
alert; and a stopped first run resumes as a backfill.
"""

from __future__ import annotations

import gzip
from collections.abc import Iterable
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.nh_gencourt import live
from kestrel_ingest.adapters.nh_gencourt.parse import FILES, INDEX_URL, NH, SOURCE, stamp, url
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "nh_gencourt"
BILLS = ("HB1369", "HB1710", "HB561", "SB552", "HB54")
NOW = datetime(2026, 8, 20, 14, 0, tzinfo=UTC)


@cache
def recorded(name: str) -> list[str]:
    body = gzip.decompress((FIXTURES / f"{FILES[name]}.gz").read_bytes())
    return body.decode("utf-8-sig").splitlines()


def _join(lines: Iterable[str]) -> bytes:
    return ("﻿" + "".join(f"{line}\r\n" for line in lines)).encode()


def dump(
    until: str | None = None, *, rc_until: str | None = None, bills: tuple[str, ...] = BILLS
) -> dict[str, bytes]:
    """The bills' files as they stood at `until` ('YYYY-MM-DD HH:MM', Eastern), and the roll
    call files as they stood at `rc_until` (default: `until`)."""
    cut = datetime.strptime(until, "%Y-%m-%d %H:%M") if until else None
    rc_until = rc_until or until
    rc_cut = datetime.strptime(rc_until, "%Y-%m-%d %H:%M") if rc_until else None
    docket = [
        line
        for line in recorded("docket")
        if (f := line.split("|"))[3] in bills
        and (cut is None or (stamp(f[2]) <= cut and stamp(f[6]) <= cut))
    ]
    lsrs = [line for line in recorded("lsrs") if line.split("|")[10] in bills]
    keys = {(f[0], f[1]) for f in (line.split("|") for line in lsrs)}
    sponsors = [line for line in recorded("sponsors") if tuple(line.split("|")[:2]) in keys]

    def had(f: list[str]) -> bool:
        if rc_cut is None:
            return True
        entered = f[14].strip() if f[1] == "S" else f[3]
        return bool(entered) and stamp(entered) <= rc_cut

    summary = [
        line for line in recorded("summary") if (f := line.split("|"))[4] in bills and had(f)
    ]
    votes = {tuple(line.split("|")[:3]) for line in summary}
    history = [line for line in recorded("history") if tuple(line.split("|")[:3]) in votes]
    return {
        "docket": _join(docket),
        "lsrs": _join(lsrs),
        "sponsors": _join(sponsors),
        "members": _join(recorded("members")),
        "summary": _join(summary),
        "history": _join(history),
    }


def serve(files: dict[str, bytes], tag: str) -> ReplayHttp:
    """The dump as served after one regeneration: every file gets a new ETag (`tag`)."""
    routes = {INDEX_URL: Recorded(b"<html>Dynamic Data Files</html>", "text/html")}
    for name, body in files.items():
        routes[url(name)] = Recorded(body, "text/plain", etag=f'"{name}-{tag}"')
    return ReplayHttp(routes)


@pytest.fixture
def nh(conn: Any) -> Any:
    """New Hampshire's jurisdiction and its 2026 session, as the Open States runner stores them,
    with dates that cover NOW so every start polls."""
    ensure_state(conn, "nh")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026', '2026 Regular Session', 'regular', true,"
        " '2026-01-07', '2026-12-31')",
        (NH,),
    )
    conn.commit()
    return conn


def raw_count(conn: Any) -> int:
    return count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE)


def test_the_first_run_is_a_silent_backfill(nh: Any, store: LocalRawStore) -> None:
    http = serve(dump(), "a")
    result = live.run_live(nh, http, store, now=NOW)
    assert_silent_backfill(nh, result)
    assert count(nh, "select count(*) from core.bills where jurisdiction_id = %s", NH) == 5
    assert raw_count(nh) == 6  # every file, stored before it was parsed (rule 3)
    assert http.urls[0] == INDEX_URL
    cursor = load_cursor(nh, SOURCE, NH).value
    assert cursor["backfill_open"] is False and len(cursor["bills"]) == 5


def test_a_regenerated_but_unchanged_dump_writes_nothing(nh: Any, store: LocalRawStore) -> None:
    files = dump()
    live.run_live(nh, serve(files, "a"), store, now=NOW)
    changed_at = count(nh, "select count(distinct changed_at) from core.bills")
    again = serve(files, "b")  # new ETags, same bytes
    result = live.run_live(nh, again, store, now=NOW)
    assert_idempotent(nh, result)
    assert result is not None and result.counts["unchanged"] == 1
    assert again.urls == [INDEX_URL, url("docket"), url("summary")]
    assert raw_count(nh) == 6  # rule 4: nothing new stored
    assert count(nh, "select count(distinct changed_at) from core.bills") == changed_at


def test_an_unchanged_poll_costs_three_requests(nh: Any, store: LocalRawStore) -> None:
    files = dump()
    live.run_live(nh, serve(files, "a"), store, now=NOW)
    quiet = serve(files, "a")  # the files were not regenerated: both answer 304
    result = live.run_live(nh, quiet, store, now=NOW)
    assert_idempotent(nh, result)
    assert quiet.urls == [INDEX_URL, url("docket"), url("summary")]
    assert result is not None and result.counts["requests"] == 3
    assert raw_count(nh) == 6


def _votes(conn: Any, identifier: str, chamber: str) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(
        "select v.source_key, v.reported_counts, (select count(*) from core.vote_casts c"
        " where c.vote_id = v.id) from core.votes v join core.bills b on b.id = v.bill_id"
        " where b.identifier = %s and v.chamber_id = %s and v.removed_at is null order by 1",
        (identifier, chamber),
    )
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows


def test_roll_call_totals_alert_once_and_positions_follow_silently(
    nh: Any, store: LocalRawStore
) -> None:
    """Done when: a Docket row with its roll call totals reaches core.bill_events in one poll.
    The Senate voted to override the veto of HB 1369 at 3:25 PM on 8/19/2026 ("RC 24Y-0N"); its
    summary row and positions were entered at 9:43 AM the next morning. In the same 40 minutes
    the House voted on SB 552's veto: its summary row came first, and its Docket row (edited on
    9/24) is not yet in the file."""
    live.run_live(nh, serve(dump("2026-08-19 15:00"), "a"), store, now=NOW)
    before = serve(dump("2026-08-19 15:40"), "b")
    result = live.run_live(nh, before, store, now=NOW)
    assert_changes(
        nh,
        result,
        [
            ("HB 1369", "action.added"),  # the Senate's override
            ("HB 1369", "vote.recorded"),  # with its totals, before any position is posted
            ("SB 552", "action.added"),  # "the Senate will take up SB 552 at the present time"
            ("SB 552", "vote.recorded"),  # the House's veto vote, from the summary
        ],
    )
    assert _votes(nh, "HB 1369", "nh-upper") == [
        ("2026/S/HB1369/20260819/24-0", {"yea": 24, "nay": 0}, 0)
    ]
    assert ("2026/H/SB552/20260819/161-142", {"yea": 161, "nay": 142}, 384) in _votes(
        nh, "SB 552", "nh-lower"
    )
    # Both files changed, so every file was read again.
    assert url("history") in before.urls and url("lsrs") in before.urls

    morning = serve(dump("2026-08-19 15:40", rc_until="2026-08-20 10:00"), "c")
    result = live.run_live(nh, morning, store, now=NOW)
    # HB 1369's positions join the vote already announced: no second vote.recorded. The one
    # new roll call is the Senate's on SB 552, whose summary row came that morning and whose
    # Docket row (last edited later) is not in this file.
    assert_changes(nh, result, [("SB 552", "vote.recorded")])
    assert _votes(nh, "HB 1369", "nh-upper") == [
        ("2026/S/HB1369/20260819/24-0", {"yea": 24, "nay": 0}, 24)
    ]
    # Only the summary changed: positions are read again, titles and sponsors are not.
    assert url("history") in morning.urls and url("lsrs") not in morning.urls


def test_a_docket_row_after_its_summary_row_is_not_a_second_vote(
    nh: Any, store: LocalRawStore
) -> None:
    """SB 552: the House's veto vote reached the summary on 8/19, and its Docket row ("Veto
    Sustained 08/19/2026: RC 161-142") was last edited on 9/24. The row adds the action, not a
    second House roll call."""
    bills = ("SB552",)
    live.run_live(nh, serve(dump("2026-08-19 15:00", bills=bills), "a"), store, now=NOW)
    live.run_live(nh, serve(dump("2026-08-19 15:40", bills=bills), "b"), store, now=NOW)
    later = serve(dump("2026-09-25 00:00", bills=bills), "c")
    result = live.run_live(nh, later, store, now=NOW)
    assert_changes(
        nh,
        result,
        [
            ("SB 552", "action.added"),  # "Veto Sustained 08/19/2026: RC 161-142 ..."
            ("SB 552", "action.added"),  # the Senate's override, edited after 8/19
            ("SB 552", "action.added"),  # "Enrolled (in recess of) 06/04/2026", edited later
            ("SB 552", "vote.recorded"),  # the Senate's roll call, new in both files
        ],
    )
    assert ("2026/H/SB552/20260819/161-142", {"yea": 161, "nay": 142}, 384) in _votes(
        nh, "SB 552", "nh-lower"
    )
    assert len(_votes(nh, "SB 552", "nh-lower")) == 2  # with May's; no second August vote


def test_a_stopped_first_run_resumes_as_a_backfill(
    nh: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = live.commit_snapshot
    calls = {"n": 0}

    def flaky(conn: Any, snap: Any, **kw: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("worker stopped")
        return real(conn, snap, **kw)

    monkeypatch.setattr(live, "commit_snapshot", flaky)
    files = dump()
    first = live.run_live(nh, serve(files, "a"), store, now=NOW)
    assert first is not None and first.status == "partial"
    assert load_cursor(nh, SOURCE, NH).value["backfill_open"] is True
    monkeypatch.setattr(live, "commit_snapshot", real)
    second = live.run_live(nh, serve(files, "a"), store, now=NOW)
    assert second is not None and second.status == "succeeded"
    assert count(nh, "select kind = 'backfill' from ingest.runs where id = %s", second.run_id)
    assert count(nh, "select count(*) from core.bill_events") == 0
    assert count(nh, "select count(*) from core.bills where jurisdiction_id = %s", NH) == 5
    assert load_cursor(nh, SOURCE, NH).value["backfill_open"] is False
