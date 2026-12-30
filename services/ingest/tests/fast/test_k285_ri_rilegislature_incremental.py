"""K-285 Rhode Island live runs fetch only what changed (decision 0363).

Every response is a recorded one (tests/fixtures/ri_rilegislature, served as test_k153_ri_db
serves them). No test calls the source (rule 14).

Checked here: a page parsed twice gives the same roll call; a quiet in-session poll reads the two
day lists, the two text indexes (304) and the sweep's two days, and no report, and sends nothing
to the database for the thousands of documents waiting for their bills; a roll call posted late
to an old day is found by the sweep and written with exactly its events, and a changed text index
sends only its new document to the database; the same payloads again write and store nothing; the
sweep rotates through the days; a roll call waiting for its bill costs no request until core holds
the bill, then its day is read from the raw store; a failed report is fetched again under the
per-run cap, fewest tries first, and given up after MAX_ATTEMPTS; and a backfill stops at its
time limit after a day and resumes, with nothing read twice.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.ri_rilegislature import live
from kestrel_ingest.adapters.ri_rilegislature.live import RI, run_live
from kestrel_ingest.adapters.ri_rilegislature.parse import (
    SOURCE,
    parse_day,
    parse_report,
    parse_text_index,
)
from kestrel_ingest.adapters.ri_rilegislature.urls import day_url, list_url, report_url
from kestrel_ingest.lease import LeasedConnection, OutOfTime
from kestrel_ingest.pipeline.runs import load_cursor
from wa_wslws.conftest import connect

from fast.kit import Recorded, assert_changes, assert_idempotent, count
from fast.test_k153_ri_db import (
    DAYS,
    FEED_VERSIONS,
    FIXTURES,
    MID_SITTING,
    RI_VOTES,
    add_bill,
    body,
    cut_day,
    cut_index,
    report_urls,
    routes,
    seed,
)

MAY1 = datetime(2026, 5, 1, 16, 0, tzinfo=UTC)  # in session; no sitting today or yesterday
RAWS = "select count(*) from ingest.raw_objects"
APR14 = date(2026, 4, 14)


def day_urls(urls: list[str]) -> set[str]:
    return {u for u in urls if "/Session/" in u}


class Commits:
    """Counts what goes to commit_feed_versions."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: list[list[str]] = []
        real = live.commit_feed_versions

        def spy(conn: Any, docs: Any, **kw: Any) -> Any:
            docs = list(docs)
            self.calls.append(sorted(v.source_version_key for _, v in docs))
            return real(conn, docs, **kw)

        monkeypatch.setattr(live, "commit_feed_versions", spy)


def test_a_page_parsed_twice_is_the_same() -> None:
    for house, days in DAYS.items():
        for day in days:
            page = body(f"day-{house}-{day}")
            assert parse_day(page, house) == parse_day(page, house)
    for f in sorted(FIXTURES.glob("report-*.html.gz")):
        _, house, rid = f.name.split(".")[0].split("-")
        page = body(f.name.split(".")[0])
        assert parse_report(page, house, int(rid)) == parse_report(page, house, int(rid))
    for house in ("House", "Senate"):
        page = body(f"text-{house}-2026")
        assert parse_text_index(page, house, 2026) == parse_text_index(page, house, 2026)


def test_a_quiet_poll_reads_no_report_and_writes_nothing(
    conn: Any, store: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(conn)
    run_live(conn, routes(), store, now=MAY1)
    raws = count(conn, RAWS)
    commits = Commits(monkeypatch)
    http = routes()
    result = run_live(conn, http, store, now=MAY1 + timedelta(minutes=5))
    assert_idempotent(conn, result)
    assert result is not None
    # Two lists, two indexes (304), and the sweep's two settled days: 6 requests, no report.
    assert result.counts["requests"] == 6
    assert result.counts["text_unchanged"] == 2 and result.counts["days_swept"] == 2
    assert report_urls(http) == set()
    assert len(day_urls(http.urls)) == 2
    # The 3,376 documents whose bills core lacks cost no query of their own.
    assert result.counts["versions_waiting"] > 3000
    assert commits.calls == []
    assert count(conn, RAWS) == raws
    assert "changed" not in result.counts


def test_a_late_roll_call_and_a_new_version_write_only_themselves(
    conn: Any, store: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The April 14 Senate sitting read at 4:20 PM Eastern, then not again until April 16: the day
    is no longer recent, so the sweep finds its three later roll calls. The text index gained
    S2985, the one document that goes to the database."""
    seed(conn)
    before = routes(
        days={("Senate", "20260414"): cut_day("Senate", "20260414", 3)},
        index={"Senate": cut_index("Senate", {"S2985"})},
    )
    run_live(conn, before, store, now=MID_SITTING)
    commits = Commits(monkeypatch)
    later = MID_SITTING + timedelta(days=2)
    http = routes()
    result = run_live(conn, http, store, now=later)
    assert_changes(
        conn,
        result,
        [
            ("SB 2985", "vote.recorded"),
            ("SB 2749", "vote.recorded"),
            ("SB 2994", "vote.recorded"),
            ("SB 2985", "version.added"),
        ],
    )
    assert report_urls(http) == {report_url("Senate", n) for n in (17425, 17426, 17427)}
    assert commits.calls == [["S2985"]]
    assert result is not None and result.counts["raw_reused"] == 1  # the old Senate index
    # The same payloads again: nothing written, nothing stored.
    raws = count(conn, RAWS)
    again = run_live(conn, routes(), store, now=later + timedelta(minutes=5))
    assert_idempotent(conn, again)
    assert again is not None and "changed" not in again.counts
    assert count(conn, RAWS) == raws
    assert report_urls(http) == {report_url("Senate", n) for n in (17425, 17426, 17427)}


def test_the_sweep_rotates(conn: Any, store: Any) -> None:
    seed(conn)
    run_live(conn, routes(), store, now=MAY1)
    seen: list[set[str]] = []
    for i in range(1, 4):
        http = routes()
        run_live(conn, http, store, now=MAY1 + timedelta(minutes=5 * i))
        seen.append(day_urls(http.urls))
    assert all(len(s) == live.SWEEP_MIN for s in seen)
    # The four listed days: two runs read each once, least recently read first, then it wraps.
    assert seen[0] | seen[1] == {
        day_url("House", date(2026, 3, 3)),
        day_url("Senate", date(2026, 3, 3)),
        day_url("Senate", APR14),
        day_url("Senate", date(2026, 11, 5)),
    }
    assert seen[0].isdisjoint(seen[1])
    assert seen[2] == seen[0]


def test_a_waiting_roll_call_costs_nothing_until_its_bill_arrives(conn: Any, store: Any) -> None:
    seed(conn, skip=("SB 2994",))
    first = run_live(conn, routes(), store, now=MAY1)
    assert first is not None and first.counts["waiting_for_bill"] == 1
    http = routes()
    run_live(conn, http, store, now=MAY1 + timedelta(minutes=5))
    assert day_url("Senate", APR14) not in http.urls  # the sweep reads two other days first
    assert report_urls(http) == set()
    add_bill(conn, "SB 2994")
    http = routes()
    result = run_live(conn, http, store, now=MAY1 + timedelta(minutes=10))
    # The day is read from the raw store, not the site; only the report is fetched.
    assert day_url("Senate", APR14) not in http.urls
    assert report_urls(http) == {report_url("Senate", 17427)}
    assert_idempotent(conn, result)  # voted before the backfill started: history (rule 5)
    assert result is not None and result.counts["raw_reused"] == 1
    assert count(conn, RI_VOTES) == 6
    cursor = load_cursor(conn, SOURCE, RI).value
    assert cursor["days"]["Senate/2026-04-14"]["pending"] == {}


def test_a_waiting_document_is_written_once_its_bill_arrives(
    conn: Any, store: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(conn)
    run_live(conn, routes(), store, now=MAY1)
    versions = count(conn, FEED_VERSIONS)
    add_bill(conn, "SB 2001")
    commits = Commits(monkeypatch)
    result = run_live(conn, routes(), store, now=MAY1 + timedelta(minutes=5))
    assert_idempotent(conn, result)  # listed by the backfill: history
    [docs] = commits.calls
    assert docs and all(stem.startswith("S2001") for stem in docs)
    assert count(conn, FEED_VERSIONS) == versions + len(docs)
    pending = load_cursor(conn, SOURCE, RI).value["text"]["Senate/2026"]["pending"]
    assert not any(stem.startswith("S2001") for stem in pending)


def test_a_failed_report_is_retried_under_its_cap(
    conn: Any, store: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "RETRY_PER_RUN", 1)
    seed(conn)
    failing = routes()
    for rid in (17425, 17426):
        failing.routes[report_url("Senate", rid)] = Recorded(b"", "text/html", status=500)
    first = run_live(conn, failing, store, now=MAY1)
    assert first is not None and first.status == "partial"
    assert count(conn, RI_VOTES) == 4

    def poll(http: Any, minutes: int) -> Any:
        failing.urls.clear()
        return run_live(conn, http, store, now=MAY1 + timedelta(minutes=minutes))

    # Still failing: one report a run, fewest tries first; the day is read from the raw store.
    poll(failing, 5)
    assert report_urls(failing) == {report_url("Senate", 17425)}
    assert day_url("Senate", APR14) not in failing.urls
    poll(failing, 10)
    assert report_urls(failing) == {report_url("Senate", 17426)}
    # Fixed on the site: each is written, one a run.
    fixed = routes()
    poll(fixed, 15)
    poll(fixed, 20)
    assert count(conn, RI_VOTES) == 6
    assert load_cursor(conn, SOURCE, RI).value["days"]["Senate/2026-04-14"]["pending"] == {}


def test_a_report_that_keeps_failing_is_given_up(
    conn: Any, store: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "MAX_ATTEMPTS", 2)
    seed(conn)
    failing = routes()
    failing.routes[report_url("Senate", 17425)] = Recorded(b"", "text/html", status=500)
    run_live(conn, failing, store, now=MAY1)
    second = run_live(conn, failing, store, now=MAY1 + timedelta(minutes=5))
    assert second is not None and any("gave up" in e["error"] for e in second.errors)
    http = routes()
    third = run_live(conn, http, store, now=MAY1 + timedelta(minutes=10))
    assert third is not None and third.status == "succeeded"
    assert report_url("Senate", 17425) not in report_urls(http)


def test_a_backfill_stops_after_a_day_and_resumes(
    conn: Any, scratch_db: str, store: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(conn)
    monkeypatch.setenv("KESTREL_BACKFILL_SECONDS", "0.000001")  # every saved cursor is the end
    read: list[set[str]] = []
    while True:
        held = LeasedConnection(lambda: connect(scratch_db))
        http = routes()
        try:
            result = run_live(held, http, store, now=MAY1)
        except OutOfTime as stop:
            result = stop.result
        finally:
            held.close()
        assert result is not None
        if not result.counts["stopped_for_time"]:
            break
        read.append(day_urls(http.urls))
        assert len(read) < 10, "the backfill never finished"
    # One day a start, each read once, then the start that closes the backfill, then live.
    assert [len(r) for r in read] == [1, 1, 1, 1, 0]
    assert len(set().union(*read)) == 4
    assert count(conn, RI_VOTES) == 6
    assert count(conn, "select count(*) from core.bill_events") == 0
    cur = conn.cursor()
    cur.execute("select kind, count(*) from ingest.runs where adapter = %s group by 1", (SOURCE,))
    assert dict(cur.fetchall()) == {"backfill": 5, "live": 1}
    conn.commit()
    assert list_url("House") in http.urls  # the live run polled as usual
