"""K-122: the Colorado runner against a scratch database, on recorded pages (rule 14).

The runs read the recorded search for the 2026 memorials (six measures) through `ReplayHttp`,
which fails on any URL that was not recorded. The 2026 regular session is over, so the
change-detection test makes its "before" pages from the recorded ones by taking off the
latest history lines (fixtures/co_leg/README.md), then reads the recorded pages as the change.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.co_leg import live, parse
from kestrel_ingest.adapters.co_leg.parse import CO, SOURCE, search_url
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.jobs import PermanentJobError
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor
from kestrel_ingest.text.fetch import fetch_text

from . import kit
from .co_leg_fixtures import MEMORIAL, bill_url, body, manifest
from .kit import Recorded, ReplayHttp

NOW = datetime(2026, 11, 26, 19, 0, tzinfo=UTC)  # out of session: the idle pace
SEARCH = search_url(["2026 Regular Session"], 1, MEMORIAL)


def routes() -> dict[str, Recorded]:
    return {url: Recorded(body(url), "text/html") for url in manifest()}


def run(conn: Any, http: ReplayHttp, store: LocalRawStore, now: datetime, sweep: int = 0) -> Any:
    """One start, with no sweep unless asked: these tests check the listing (K-262 tests the
    sweep, test_k262_co_incremental.py)."""
    return live.run(conn, http, store, now, extra=MEMORIAL, sweep=sweep)


@pytest.fixture
def co(conn: Any) -> Any:
    ensure_state(conn, "co")
    conn.commit()
    return conn


def _history_cut(page: bytes, keep: int) -> bytes:
    """The bill page with only its `keep` oldest history lines (the page lists newest first)."""
    text = page.decode()
    start = text.index('id="bill-activity-bill-history" role="tabpanel"')
    tbody = text.index("<tbody>", start)
    end = text.index("</tbody>", tbody)
    rows = re.findall(r"<tr class='mb-0' role=\"row\">.*?</tr>", text[tbody:end], re.S)
    kept = "".join(rows[len(rows) - keep :])
    return (text[: tbody + len("<tbody>")] + kept + text[end:]).encode()


def _last_action(search: bytes, bill_id: str, when: str, action: str) -> bytes:
    text = search.decode()
    at = text.index(f'href="/bills/{bill_id}"')
    start = text.index("LAST ACTION: </span>", at) + len("LAST ACTION: </span>")
    end = text.index("</div>", start)
    return (text[:start] + f"\n        {when} | {action}\n      " + text[end:]).encode()


def _no_floor_votes(page: bytes) -> bytes:
    return re.sub(rb'href="https://leg\.colorado\.gov/bill_votes/\d+"', b'href="#"', page)


def before_routes() -> dict[str, Recorded]:
    """The memorials before two changes: SJM26-002 had not reached the House, and HM26-1002 had
    neither its roll call posted nor the Speaker's signature."""
    r = routes()
    search = body(SEARCH)
    search = _last_action(
        search, "SJM26-002", "03/10/2026", "Senate Third Reading Passed - No Amendments"
    )
    search = _last_action(search, "HM26-1002", "03/19/2026", "Introduced In House - Assigned to")
    r[SEARCH] = Recorded(search, "text/html")
    sjm = bill_url("SJM26-002")
    r[sjm] = Recorded(_history_cut(body(sjm), 3), "text/html")
    hm = bill_url("HM26-1002")
    r[hm] = Recorded(_no_floor_votes(_history_cut(body(hm), 1)), "text/html")
    return r


def test_first_run_is_a_silent_backfill(co: Any, store: LocalRawStore) -> None:
    http = ReplayHttp(routes())
    result = run(co, http, store, NOW)
    kit.assert_silent_backfill(co, result)
    assert result.counts["changed"] == 6
    # The unfiltered search for the session list, the 2026 search, six bill pages, and their
    # six roll calls.
    assert result.counts["requests"] == 14
    assert kit.count(co, "select count(*) from core.bills where jurisdiction_id = %s", CO) == 6
    assert kit.count(co, "select count(*) from core.votes") == 6
    assert kit.count(co, "select count(*) from core.votes where counts_match is not true") == 0
    # A backfill queues no text (decision 0008), and nothing to deliver: no events at all.
    assert kit.count(co, "select count(*) from core.bill_events") == 0
    cursor = load_cursor(co, SOURCE, CO).value
    assert cursor["sessions"] == ["2026 Regular Session"]
    assert cursor["through"] == "2026-05-20"
    assert "backfill" not in cursor
    assert kit.count(co, "select count(*) from ingest.raw_objects") == 14


def test_an_unchanged_search_costs_one_request_and_stores_nothing(
    co: Any, store: LocalRawStore
) -> None:
    run(co, ReplayHttp(routes()), store, NOW)
    raw = kit.count(co, "select count(*) from ingest.raw_objects")
    http = ReplayHttp(routes())
    later = run(co, http, store, NOW + timedelta(days=1))
    kit.assert_idempotent(co, later)
    assert http.urls == [SEARCH]
    assert later.counts["search_pages_unchanged"] == 1
    assert kit.count(co, "select count(*) from ingest.raw_objects") == raw
    # Within the idle pace, out of session, the run is not due.
    assert run(co, ReplayHttp({}), store, NOW + timedelta(days=1, minutes=2)) is None


def test_the_same_payloads_twice_write_no_events(co: Any, store: LocalRawStore) -> None:
    """Idempotency: every measure fetched and committed again by a live run, from the same
    pages, records nothing."""
    run(co, ReplayHttp(routes()), store, NOW)
    cur = co.cursor()
    cur.execute(
        "update ingest.cursors set cursor = jsonb_set(cursor, '{seen}', '{}'::jsonb)"
        " where adapter = %s",
        (SOURCE,),
    )
    co.commit()
    again = run(co, ReplayHttp(routes()), store, NOW + timedelta(days=1))
    kit.assert_idempotent(co, again)
    assert again.counts["unchanged"] == 6 and again.counts["changed"] == 0


def test_a_before_and_after_pair_writes_exactly_its_events(co: Any, store: LocalRawStore) -> None:
    first = run(co, ReplayHttp(before_routes()), store, NOW)
    kit.assert_silent_backfill(co, first)
    http = ReplayHttp(routes())
    after = run(co, http, store, NOW + timedelta(days=1))
    # SJM26-002's roll call 28613 was stored by the first run, so it is read back from the raw
    # store, not fetched again (K-262); HM26-1002's roll call 28728 is new.
    assert sorted(set(http.urls) - {SEARCH}) == sorted(
        [
            bill_url("HM26-1002"),
            "https://leg.colorado.gov/bill_votes/28728",
            bill_url("SJM26-002"),
        ]
    )
    assert after is not None and after.counts["votes_reused"] == 1
    kit.assert_changes(
        co,
        after,
        [
            ("HM 1002", "action.added"),
            ("HM 1002", "vote.recorded"),
            ("SJM 2", "action.added"),
            ("SJM 2", "stage.changed"),
        ],
    )
    # The next day nothing is new.
    kit.assert_idempotent(co, run(co, ReplayHttp(routes()), store, NOW + timedelta(days=2)))


def test_a_failed_bill_is_retried_without_losing_its_change(co: Any, store: LocalRawStore) -> None:
    run(co, ReplayHttp(before_routes()), store, NOW)
    broken = routes()
    del broken[bill_url("SJM26-002")]
    partial = run(co, ReplayHttp(broken), store, NOW + timedelta(days=1))
    assert partial is not None and partial.status == "partial"
    assert kit.run_events(co, partial.run_id) == [
        ("HM 1002", "action.added"),
        ("HM 1002", "vote.recorded"),
    ]
    retried = run(co, ReplayHttp(routes()), store, NOW + timedelta(days=2))
    kit.assert_changes(co, retried, [("SJM 2", "action.added"), ("SJM 2", "stage.changed")])
    assert load_cursor(co, SOURCE, CO).value["retry"] == {}


def test_in_session_every_start_is_due(co: Any, store: LocalRawStore) -> None:
    """The runner adds the year's regular session with its constitutional dates, so on the
    first day of the 2027 session every cron start polls."""
    run(co, ReplayHttp(routes()), store, NOW)
    opening = datetime(2027, 1, 13, 17, 0, tzinfo=UTC)
    first = run(co, ReplayHttp(routes()), store, opening)
    assert first is not None
    assert run(co, ReplayHttp(routes()), store, opening + timedelta(minutes=2)) is not None
    cur = co.cursor()
    cur.execute(
        "select start_date, end_date, kind from core.sessions"
        " where jurisdiction_id = %s and identifier = '2027A'",
        (CO,),
    )
    assert [tuple(map(str, r)) for r in cur.fetchall()] == [("2027-01-13", "2027-05-12", "regular")]
    co.commit()


def test_a_disallowed_version_download_fails_its_text_job_for_good(
    co: Any, store: LocalRawStore
) -> None:
    """Versions are listed, never fetched: robots.txt disallows /bill_files/*/download."""
    run(co, ReplayHttp(routes()), store, NOW)
    cur = co.cursor()
    cur.execute("select id::text, url from core.bill_versions limit 1")
    version_id, url = cur.fetchone()
    co.commit()
    assert "/bill_files/" in url

    class Disallowing:
        def allowed(self, url: str) -> bool:
            return "/bill_files/" not in url

        def get(self, url: str) -> Any:
            raise AssertionError("fetched a disallowed URL")

    with pytest.raises(PermanentJobError, match="robots.txt"):
        fetch_text(co, None, Disallowing(), 0, version_id)  # type: ignore[arg-type]


def test_a_changed_page_shape_fails_the_run(co: Any, store: LocalRawStore) -> None:
    r = routes()
    r[search_url([], 1, MEMORIAL)] = Recorded(b"<html>Down for maintenance</html>", "text/html")
    with pytest.raises(parse.ShapeChanged):
        run(co, ReplayHttp(r), store, NOW)
    assert kit.count(co, "select count(*) from ingest.runs where status = 'failed'") == 1
    assert kit.count(co, "select count(*) from core.bills") == 0
