"""K-112 North Carolina fast adapter against a scratch database (decisions 0149, 0150, 0159).

The payloads were recorded once from ncleg.gov (tests/fixtures/nc_ncleg). Three bills that
moved in the June 2026 reconvened session are played as the site stood on June 22 (the
backfill) and on June 25 (the first live run), cut from the recorded files (`nc_fixtures`). No
test calls the live source (rule 14).

Checked here: the first run is a silent backfill; a live run fetches only the bills with a new
action id and writes exactly the expected events; the same payloads read again write nothing,
and unchanged roll calls come from the raw store, not the site; a bill that fails is retried by
the next run; and every stored roll call's casts add up to its counts.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from kestrel_ingest.adapters.nc_ncleg import parse
from kestrel_ingest.adapters.nc_ncleg.live import run_live
from kestrel_ingest.adapters.nc_ncleg.parse import NC, SOURCE
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast import nc_fixtures as nc
from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

JUNE22 = datetime(2026, 6, 23, 3, 0, tzinfo=UTC)  # 11 PM Eastern on June 22
JUNE25 = datetime(2026, 6, 26, 3, 0, tzinfo=UTC)  # 11 PM Eastern on June 25
BACKFILL_FEEDS = ((date(2026, 6, 20), date(2026, 6, 22)),)
# The first live run reads from the backfill's last day; later starts that day from LOOKBACK.
LIVE_FEEDS = ((date(2026, 6, 22), date(2026, 6, 25)), (date(2026, 6, 23), date(2026, 6, 25)))


def backfill(conn: Any, store: LocalRawStore) -> Any:
    http = nc.replay(date(2026, 6, 22), BACKFILL_FEEDS)
    return run_live(conn, http, store, now=JUNE22)


# What June 23 to 25 added to the three bills, from their history feeds and bill pages.
JUNE_EVENTS = [
    # H34: the Senate amended and passed it (rolls S-606 and S-607), sent it back to the House for
    # concurrence, and the House referred the concurrence to Rules.
    *[("HB 34", "action.added")] * 7,
    ("HB 34", "stage.changed"),
    *[("HB 34", "vote.recorded")] * 2,
    # H83: the House concurred (roll H-722), the bill was enrolled, ratified, and presented to the
    # Governor.
    *[("HB 83", "action.added")] * 4,
    ("HB 83", "stage.changed"),
    ("HB 83", "vote.recorded"),
    # S876: the conference report came back to both chambers, which held it material and
    # sent it to Rules or the calendar. Its stage stays passed_both.
    *[("SB 876", "action.added")] * 6,
]


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    result = backfill(conn, store)
    assert_silent_backfill(conn, result)
    assert result is not None and result.counts["changed"] == 3
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", NC) == 3
    assert count(conn, "select count(*) from core.bill_events") == 0
    # The feeds and the listing were stored raw before they were read (rule 3).
    assert (
        count(
            conn,
            "select count(*) from ingest.raw_objects where source = %s and url like %s",
            SOURCE,
            "%ChamberActionsByDay%",
        )
        == 2
    )
    cursor = load_cursor(conn, SOURCE, NC).value
    assert cursor["year"] == 2025 and cursor["through"] == "2026-06-22"
    assert "backfill" not in cursor and cursor["retry"] == {}
    assert cursor["seen"], "the backfill remembers the action ids it read"


def test_a_live_run_writes_exactly_the_new_actions_and_roll_calls(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    http = nc.replay(date(2026, 6, 25), LIVE_FEEDS)
    result = run_live(conn, http, store, now=JUNE25)
    assert_changes(conn, result, JUNE_EVENTS)
    assert result is not None and result.counts["bills_with_new_actions"] == 3
    # Roll calls read in the backfill are read from the raw store, not the site.
    assert not any("/H/17" in u or "/S/583" in u for u in http.urls)
    assert result.counts["rolls_from_store"] == 9
    # The stage follows the actions: H34 passed the Senate, H83 went to the Governor.
    cur = conn.cursor()
    cur.execute(
        "select identifier, stage from core.bills where jurisdiction_id = %s order by 1", (NC,)
    )
    assert [tuple(r) for r in cur.fetchall()] == [
        ("HB 34", "passed_both"),
        ("HB 83", "to_executive"),
        ("SB 876", "passed_both"),
    ]
    conn.commit()


def test_the_same_payloads_twice_write_no_new_events(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run_live(conn, nc.replay(date(2026, 6, 25), LIVE_FEEDS), store, now=JUNE25)
    # A second start on the same feeds: every action id is known, so no bill is fetched.
    quiet = nc.replay(date(2026, 6, 25), LIVE_FEEDS)
    result = run_live(conn, quiet, store, now=JUNE25)
    assert_idempotent(conn, result)
    assert len(quiet.urls) == 2, quiet.urls  # the two chamber feeds only
    # Forget the action ids: every bill is fetched again from the same payloads and writes
    # nothing new, and no roll call is read from the site again.
    cursor = load_cursor(conn, SOURCE, NC)
    save_cursor(conn, SOURCE, NC, type(cursor)({**cursor.value, "seen": {}}))
    again = nc.replay(date(2026, 6, 25), LIVE_FEEDS)
    result = run_live(conn, again, store, now=JUNE25)
    assert_idempotent(conn, result)
    assert result is not None and result.counts["unchanged"] == 3
    assert not any("RollCallVoteTranscript" in u for u in again.urls)


def test_a_failed_bill_is_retried_by_the_next_run(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    routes = nc.site(date(2026, 6, 25), LIVE_FEEDS)
    page = parse.page_url(nc.YEAR, nc.ref("H83"))
    good = routes[page]
    routes[page] = Recorded(b"Service Unavailable", "text/html", status=503)
    result = run_live(conn, ReplayHttp(routes), store, now=JUNE25)
    assert result is not None and result.status == "partial"
    assert [e["ref"] for e in result.errors] == ["2025/H83"]
    assert load_cursor(conn, SOURCE, NC).value["retry"] == {"H83": {"attempts": 1}}
    # The next start: the feed shows nothing new for H83 (its ids stayed unseen, so it is
    # wanted again), and the retry writes its events once.
    routes[page] = good
    result = run_live(conn, ReplayHttp(routes), store, now=JUNE25)
    assert result is not None and result.status == "succeeded"
    assert [e for e in run_events(conn, result.run_id) if e[0] == "HB 83"] == sorted(
        e for e in JUNE_EVENTS if e[0] == "HB 83"
    )
    assert load_cursor(conn, SOURCE, NC).value["retry"] == {}


def test_every_stored_roll_call_adds_up(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run_live(conn, nc.replay(date(2026, 6, 25), LIVE_FEEDS), store, now=JUNE25)
    cur = conn.cursor()
    cur.execute(
        "select v.source_key, v.counts_match, count(c.*) from core.votes v"
        " join core.bills b on b.id = v.bill_id left join core.vote_casts c on c.vote_id = v.id"
        " where b.jurisdiction_id = %s and v.removed_at is null group by 1, 2 order by 1",
        (NC,),
    )
    rows = cur.fetchall()
    conn.commit()
    assert len(rows) == 12
    assert all(match is True and casts > 0 for _, match, casts in rows), rows


def test_out_of_session_the_runner_reads_once_a_day(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    conn.cursor().execute(
        "update core.sessions set end_date = %s where jurisdiction_id = %s",
        (date(2026, 6, 24), NC),
    )
    conn.commit()
    first = run_live(conn, nc.replay(date(2026, 6, 25), LIVE_FEEDS), store, now=JUNE25)
    assert first is not None
    assert run_live(conn, ReplayHttp({}), store, now=JUNE25) is None
