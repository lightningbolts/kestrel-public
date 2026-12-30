"""K-277: a Wisconsin live start reads only what changed (decision 0355).

Played from the recorded payloads (tests/fixtures/wi_legis, cut by `wi_fixtures`), against a
scratch database. No test calls the live source (rule 14).

Checked here: a start whose lists show no change reads no proposal page; a bill whose list
entry changed is read alone and writes exactly its new events; the same payloads read again
write nothing; the sweep reads a few bills a start, in number order, wrapping at the end, and
reads more after a longer gap; and failed bills are read again at most `RETRY_PER_RUN` a start,
fewest attempts first, until `MAX_ATTEMPTS`.
"""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.wi_legis import live, parse
from kestrel_ingest.adapters.wi_legis.live import run_live
from kestrel_ingest.adapters.wi_legis.parse import SOURCE, WI
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast import wi_fixtures as wi
from fast.kit import Recorded, ReplayHttp, assert_changes, assert_idempotent, count
from fast.test_k129_wi_db import FEB19, FEB19_EVENTS, backfill

# The night of February 18, as the backfill saw it: no new roll call, no calendar or meeting.
QUIET = {"last_vote": wi.LAST_VOTE_BEFORE, "calendars": (), "meetings": ()}
LISTS = 2 + 2 + 1  # both vote lists, both calendar lists, the committee schedule
PROPOSAL_LISTS = len(parse.LISTS)


def edit(conn: Any, **values: Any) -> None:
    cursor = load_cursor(conn, SOURCE, WI)
    save_cursor(conn, SOURCE, WI, type(cursor)({**cursor.value, **values}))


def pages(http: ReplayHttp) -> list[str]:
    """The proposal pages a start read, in order."""
    return [u.rsplit("/", 1)[1] for u in http.urls if "/proposals/" in u and "/reg/" not in u]


def quiet_routes() -> dict[str, Recorded]:
    return wi.site(wi.BEFORE, **QUIET)  # type: ignore[arg-type]


def stored_pages(conn: Any) -> int:
    sql = (
        "select count(*) from ingest.raw_objects where source = %s and url like %s"
        " and url not like '%%/proposals/reg/%%'"
    )
    return count(conn, sql, SOURCE, f"{parse.BASE}/{wi.YEAR}/proposals/%")


@pytest.fixture
def after_backfill(conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The backfill done, and the next start due with its lists 10 minutes old and no sweep."""
    backfill(conn, store)
    monkeypatch.setattr(live, "SWEEP_MIN", 0)
    edit(conn, checked_at=FEB19.isoformat(), listed_at=(FEB19 - timedelta(minutes=10)).isoformat())
    return conn


def test_an_unchanged_listing_reads_no_proposal_page(
    after_backfill: Any, store: LocalRawStore
) -> None:
    conn = after_backfill
    before = stored_pages(conn)
    http = ReplayHttp(quiet_routes())
    result = run_live(conn, http, store, now=FEB19)
    assert_idempotent(conn, result)
    assert result is not None
    # The lists are read on every start in session; none moved, so no bill is read.
    assert pages(http) == []
    assert result.counts["requests"] == LISTS + PROPOSAL_LISTS
    assert result.counts["bills_listed_changed"] == 0 and result.counts["bills_rotated"] == 0
    assert result.counts["changed"] == 0 and stored_pages(conn) == before


def _moved(routes: dict[str, Recorded], code: str, status: str) -> None:
    """`code`'s page as it stood the night of the 19th, and its list entry with `status`."""
    routes[parse.proposal_url(wi.YEAR, wi.ref(code))] = Recorded(
        wi.page_until(code, wi.DAY).encode(), "text/html"
    )
    url = parse.listing_url(wi.YEAR, "sen", "bill")
    row = re.compile(rf'(/{code}">[^<]*</a></div>\s*<div class="span3">)[^<]*(</div>)')
    body, n = row.subn(rf"\g<1>{status}\g<2>", routes[url].body.decode())
    assert n == 1
    routes[url] = Recorded(body.encode(), "text/html")


def test_a_changed_entry_reads_that_bill_alone_and_twice_writes_nothing(
    after_backfill: Any, store: LocalRawStore
) -> None:
    conn = after_backfill
    routes = quiet_routes()
    # Senate Natural Resources recommended SB 628 on the 19th: its status moved.
    _moved(routes, "sb628", "S - Natural Resources, Veteran and Military Affairs (reported)")
    http = ReplayHttp(routes)
    result = run_live(conn, http, store, now=FEB19)
    assert_changes(conn, result, [e for e in FEB19_EVENTS if e[0] == "SB 628"])
    assert result is not None
    assert pages(http) == ["sb628"]
    assert result.counts["requests"] == LISTS + PROPOSAL_LISTS + 1
    assert result.counts["bills_listed_changed"] == 1
    # The next start, five minutes on, over the same payloads: the lists are read again and
    # nothing moved. Five minutes' share of a day's sweep is one bill (AB 3), unchanged.
    later = FEB19 + timedelta(minutes=5)
    again = ReplayHttp(routes)
    result = run_live(conn, again, store, now=later)
    assert_idempotent(conn, result)
    assert result is not None and pages(again) == ["ab3"]
    assert result.counts["changed"] == 0 and result.counts["pages_unchanged"] == 1
    # With its page digest and list entry forgotten, the bill is read and parsed again from
    # the same payload, and its hash matches: no write (rule 4).
    held = load_cursor(conn, SOURCE, WI).value
    edit(
        conn,
        pages={k: v for k, v in held["pages"].items() if k != "sb628"},
        listed={k: v for k, v in held["listed"].items() if k != "sb628"},
        listed_at=FEB19.isoformat(),
    )
    third = ReplayHttp(routes)
    result = run_live(conn, third, store, now=later + timedelta(minutes=5))
    assert_idempotent(conn, result)
    assert result is not None and pages(third) == ["sb628", "ab493"]  # SB 628, then the sweep
    assert (result.counts["unchanged"], result.counts["changed"]) == (1, 0)


def test_the_sweep_reads_a_few_bills_a_start_and_wraps(
    after_backfill: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = after_backfill
    monkeypatch.setattr(live, "SWEEP_MIN", 3)
    edit(conn, listed_at=FEB19.isoformat())  # the lists not due: the sweep alone reads bills
    order = sorted(load_cursor(conn, SOURCE, WI).value["listed"], key=wi.ref)
    assert len(order) == 10  # AR 15 is not listed before the 19th
    seen: list[list[str]] = []
    for _ in range(4):
        http = ReplayHttp(quiet_routes())
        result = run_live(conn, http, store, now=FEB19)
        assert_idempotent(conn, result)
        assert result is not None and result.counts["bills_rotated"] == 3
        assert result.counts["pages_unchanged"] == 3
        seen.append(sorted(pages(http), key=wi.ref))  # each batch commits in number order
    assert seen == [order[0:3], order[3:6], order[6:9], [*order[0:2], order[9]]]
    assert load_cursor(conn, SOURCE, WI).value["after"] == order[1]
    # Twelve hours since the last start: half of the listed bills.
    monkeypatch.setattr(live, "SWEEP_MIN", 1)
    edit(conn, checked_at=(FEB19 - timedelta(hours=12)).isoformat())
    http = ReplayHttp(quiet_routes())
    result = run_live(conn, http, store, now=FEB19)
    assert result is not None and pages(http) == order[2:7]


def test_failed_bills_are_retried_under_a_cap(
    after_backfill: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = after_backfill
    monkeypatch.setattr(live, "RETRY_PER_RUN", 2)
    edit(
        conn,
        listed_at=FEB19.isoformat(),
        retry={"ab3": {"attempts": 1}, "ab493": {"attempts": 3}, "sb18": {"attempts": 1}},
    )
    routes = quiet_routes()
    ab3 = parse.proposal_url(wi.YEAR, wi.ref("ab3"))
    routes[ab3] = Recorded(b"Service Unavailable", "text/html", status=503)
    # Fewest attempts first: AB 3 (fails again) and SB 18 (reads fine); AB 493 waits.
    http = ReplayHttp(routes)
    result = run_live(conn, http, store, now=FEB19)
    assert result is not None and result.status == "partial"
    assert sorted(pages(http)) == ["ab3", "sb18"]
    assert result.counts["retry_waiting"] == 1
    assert load_cursor(conn, SOURCE, WI).value["retry"] == {
        "ab3": {"attempts": 2},
        "ab493": {"attempts": 3},
    }
    # The next start: both left are read; AB 493 clears, AB 3 fails a third time.
    http = ReplayHttp(routes)
    result = run_live(conn, http, store, now=FEB19)
    assert result is not None and sorted(pages(http)) == ["ab3", "ab493"]
    assert load_cursor(conn, SOURCE, WI).value["retry"] == {"ab3": {"attempts": 3}}
    # At MAX_ATTEMPTS the bill is reported and dropped; the sweep reads it again in time.
    edit(conn, retry={"ab3": {"attempts": live.MAX_ATTEMPTS - 1}})
    result = run_live(conn, ReplayHttp(routes), store, now=FEB19)
    assert result is not None
    assert {"ref": "ab3", "error": f"gave up after {live.MAX_ATTEMPTS} runs"} in result.errors
    assert load_cursor(conn, SOURCE, WI).value["retry"] == {}
