"""K-129 Wisconsin fast adapter against a scratch database (decisions 0149, 0150, 0151, 0164).

The payloads were recorded once from the Legislature's sites (tests/fixtures/wi_legis). Eleven
proposals are played as the site stood the night of February 18, 2026 (the backfill) and the
night of February 19 (the first live run), cut from the recorded files (`wi_fixtures`). No test
calls the live source (rule 14).

Checked here: the first run is a silent backfill; a live run reads the bills with a new roll
call, the bills on that day's floor calendar and committee meetings, and the new proposals, and
writes exactly the expected events; the same payloads read again write nothing, and roll calls
already stored come from the raw store, not the site; a bill that fails is retried by the next
run; the rotation reads the other bills within its request budget and picks up where it
stopped; every stored roll call's casts add up to its counts; and out of session the runner
reads once a day.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest
from kestrel_ingest.adapters.wi_legis import live, parse
from kestrel_ingest.adapters.wi_legis.live import run_live
from kestrel_ingest.adapters.wi_legis.parse import SOURCE, WI
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast import wi_fixtures as wi
from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FEB18 = datetime(2026, 2, 19, 5, 0, tzinfo=UTC)  # 11 PM Central on February 18
FEB19 = datetime(2026, 2, 20, 5, 30, tzinfo=UTC)  # 11:30 PM Central on February 19


def backfill(conn: Any, store: LocalRawStore) -> Any:
    return run_live(conn, wi.replay(wi.BEFORE, last_vote=wi.LAST_VOTE_BEFORE), store, now=FEB18)


def on_the_day(**kw: Any) -> ReplayHttp:
    return wi.replay(wi.DAY, last_vote=wi.LAST_VOTE, **kw)


# What February 19 added, from the proposal pages as they stood that night.
FEB19_EVENTS = [
    # The 9:30 PM special order calendar: AB 670 and SB 439 passed the Assembly on roll calls
    # av0285 and av0286; AB 604, AB 759 and AB 905 were taken up, amended and passed by voice.
    *[("AB 604", "action.added")] * 9,
    ("AB 604", "stage.changed"),
    *[("AB 670", "action.added")] * 7,
    ("AB 670", "stage.changed"),
    ("AB 670", "vote.recorded"),
    *[("AB 759", "action.added")] * 9,
    ("AB 759", "stage.changed"),
    *[("AB 905", "action.added")] * 6,
    ("AB 905", "stage.changed"),
    *[("SB 439", "action.added")] * 8,
    ("SB 439", "stage.changed"),
    ("SB 439", "vote.recorded"),
    # AR 15, the calendar's own special order resolution, introduced and adopted that day.
    ("AR 15", "bill.introduced"),
    *[("AR 15", "action.added")] * 3,
    ("AR 15", "sponsor.changed"),
    ("AR 15", "stage.changed"),
    ("AR 15", "version.added"),
    # The committee meetings: Senate Natural Resources recommended SB 628 and SB 929; Assembly
    # Agriculture took executive action on AB 493, which moves no stage. Each report's roll
    # call, with the members by name from the committee's record (K-353, decision 0424): SB 628's
    # amendment and passage, and SB 929's passage.
    *[("SB 628", "action.added")] * 4,
    ("SB 628", "stage.changed"),
    *[("SB 628", "vote.recorded")] * 2,
    *[("SB 929", "action.added")] * 3,
    ("SB 929", "stage.changed"),
    ("SB 929", "vote.recorded"),
    ("AB 493", "action.added"),
]


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    result = backfill(conn, store)
    assert_silent_backfill(conn, result)
    assert result is not None and result.counts["changed"] == 10
    assert "new_roll_calls" not in result.counts
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", WI) == 10
    assert count(conn, "select count(*) from core.bill_events") == 0
    # The lists were stored raw before they were read (rule 3).
    lists = [parse.vote_list_url(wi.YEAR, h) for h in ("assembly", "senate")]
    sql = "select count(*) from ingest.raw_objects where source = %s and url = any(%s)"
    assert count(conn, sql, SOURCE, lists) == 2
    cursor = load_cursor(conn, SOURCE, WI).value
    assert cursor["year"] == 2025 and cursor["votes"] == wi.LAST_VOTE_BEFORE
    assert "backfill" not in cursor and cursor["retry"] == {}
    assert len(cursor["pages"]) == 10 and "ar15" not in cursor["listed"]


def test_a_live_run_writes_exactly_the_day_s_actions_and_roll_calls(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    http = on_the_day()
    result = run_live(conn, http, store, now=FEB19)
    assert_changes(conn, result, FEB19_EVENTS)
    assert result is not None
    counts = result.counts
    assert (counts["new_roll_calls"], counts["bills_voted"]) == (2, 2)
    assert counts["bills_today"] == 9 and counts["bills_listed_changed"] == 1
    # AB 3 and SB 18 had nothing that day: the rotation read them, and their pages had the
    # bytes last committed.
    assert counts["bills_rotated"] == 2 and counts["pages_unchanged"] == 2
    # SB 439's Senate roll call (sv0114) was read in the backfill and comes from the raw store.
    assert counts["rolls_from_store"] == 1
    assert parse.vote_url(wi.YEAR, "sv0114") not in http.urls
    cur = conn.cursor()
    cur.execute(
        "select bill_type || ' ' || base_number, stage from core.bills"
        " where jurisdiction_id = %s order by 1",
        (WI,),
    )
    stages = dict(cur.fetchall())
    conn.commit()
    assert stages["AB 670"] == "passed_origin" and stages["SB 439"] == "passed_both"
    assert stages["SB 628"] == "passed_committee"


def test_the_same_payloads_twice_write_no_new_events(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run_live(conn, on_the_day(), store, now=FEB19)
    # A second start that night: no new roll call, the day's bills read again with the same
    # bytes, the lists not due again within the hour.
    quiet = on_the_day()
    result = run_live(conn, quiet, store, now=FEB19)
    assert_idempotent(conn, result)
    assert result is not None and result.counts["changed"] == 0
    assert not any("/proposals/reg/" in u for u in quiet.urls)
    # Forget the pages: every bill is parsed and committed again from the same payloads and
    # writes nothing new, and no roll call is read from the site again.
    cursor = load_cursor(conn, SOURCE, WI)
    save_cursor(conn, SOURCE, WI, type(cursor)({**cursor.value, "pages": {}}))
    again = on_the_day()
    result = run_live(conn, again, store, now=FEB19)
    assert_idempotent(conn, result)
    assert result is not None and result.counts["unchanged"] == 11
    assert not any("/document/votes/" in u or "/related/votes/av" in u for u in again.urls)


def test_a_new_roll_call_alone_reads_its_bill(conn: Any, store: LocalRawStore) -> None:
    # No calendar and no meeting that day, and no budget left for the rotation: the vote list
    # alone brings AB 670 and SB 439 in, and the hourly lists bring AR 15.
    backfill(conn, store)
    http = on_the_day(calendars=(), meetings=())
    result = run_live(conn, http, store, now=FEB19, budget=0)
    assert_changes(conn, result, [e for e in FEB19_EVENTS if e[0] in ("AB 670", "SB 439", "AR 15")])
    pages = [u for u in http.urls if "/proposals/" in u and "/reg/" not in u]
    assert sorted(pages) == sorted(
        parse.proposal_url(wi.YEAR, wi.ref(c)) for c in ("ab670", "ar15", "sb439")
    )


def test_a_failed_bill_is_retried_by_the_next_run(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    routes = wi.site(wi.DAY, last_vote=wi.LAST_VOTE)
    page = parse.proposal_url(wi.YEAR, wi.ref("ab670"))
    good = routes[page]
    routes[page] = Recorded(b"Service Unavailable", "text/html", status=503)
    result = run_live(conn, ReplayHttp(routes), store, now=FEB19)
    assert result is not None and result.status == "partial"
    assert [e["ref"] for e in result.errors] == ["2025/ab670"]
    assert load_cursor(conn, SOURCE, WI).value["retry"] == {"ab670": {"attempts": 1}}
    # The next start: av0285 is no longer new, but AB 670 is on the day's calendar and on the
    # retry list, and its events are written once.
    routes[page] = good
    result = run_live(conn, ReplayHttp(routes), store, now=FEB19)
    assert result is not None and result.status == "succeeded"
    assert run_events(conn, result.run_id) == sorted(e for e in FEB19_EVENTS if e[0] == "AB 670")
    assert load_cursor(conn, SOURCE, WI).value["retry"] == {}


def test_the_rotation_keeps_to_its_budget_and_resumes(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    backfill(conn, store)
    monkeypatch.setattr(live, "CHUNK", 2)
    # No new roll call, no calendar, no meeting: 11 requests for the lists (both vote lists,
    # both calendar lists, the schedule, the six proposal lists) and AR 15, then the rotation.
    quiet = {"calendars": (), "meetings": (), "last_vote": wi.LAST_VOTE_BEFORE}
    first = wi.replay(wi.DAY, **quiet)
    result = run_live(conn, first, store, now=FEB19, budget=13)
    assert result is not None and result.status == "succeeded"
    assert result.counts["bills_rotated"] == 2
    assert load_cursor(conn, SOURCE, WI).value["after"] == "ab493"
    # The next start (the lists not due again) goes on from AB 604, skipping nothing.
    second = wi.replay(wi.DAY, **quiet)
    result = run_live(conn, second, store, now=FEB19, budget=13)
    assert result is not None
    read = [u.rsplit("/", 1)[1] for u in second.urls if "/proposals/" in u and "/reg/" not in u]
    assert read[:4] == ["ab604", "ab670", "ab759", "ab905"]


def test_every_stored_roll_call_adds_up(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run_live(conn, on_the_day(), store, now=FEB19)
    cur = conn.cursor()
    cur.execute(
        "select v.source_key, v.counts_match, count(c.*) from core.votes v"
        " join core.bills b on b.id = v.bill_id left join core.vote_casts c on c.vote_id = v.id"
        " where b.jurisdiction_id = %s and v.removed_at is null group by 1, 2 order by 1",
        (WI,),
    )
    rows = cur.fetchall()
    conn.commit()
    # The floor roll calls, and the committee roll calls the histories report, each from its
    # committee's record (K-353, decision 0424).
    assert [r[0] for r in rows] == [
        "av0007",
        "av0285",
        "av0286",
        "rocp1900584.1",
        "rocp1909161.1",
        "rocp1952172.1",
        "rocp1952823.1",
        "rocp1960946.1",
        "rocp1960946.2",
        "rocp1963188.1",
        "rocp1963188.2",
        "rocp1964407.1",
        "rocp1970268.1",
        "rocp1970268.2",
        "rocp1970457.1",
        "rocp1975019.1",
        "sv0114",
    ]
    assert all(match is True and casts > 0 for _, match, casts in rows), rows


def test_out_of_session_the_runner_reads_once_a_day(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    conn.cursor().execute(
        "update core.sessions set end_date = %s where jurisdiction_id = %s",
        (date(2026, 2, 18), WI),
    )
    conn.commit()
    first = run_live(conn, on_the_day(), store, now=FEB19)
    assert first is not None and first.status == "succeeded"
    # Out of session the start has no budget: every listed bill is read.
    assert first.counts["bills_rotated"] + first.counts["bills_today"] >= 9
    assert run_live(conn, ReplayHttp({}), store, now=FEB19) is None
