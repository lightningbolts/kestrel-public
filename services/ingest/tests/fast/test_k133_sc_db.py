"""K-133 South Carolina fast adapter against a scratch database (decisions 0149, 0150, 0170).

The payloads were recorded once from scstatehouse.gov (tests/fixtures/sc_statehouse). Six
measures that moved in the last week of the 2026 session are played as the site stood on May 5
(the backfill) and on May 7 (the first live run), cut from the recorded files (`sc_fixtures`).
No test calls the live source (rule 14).

Checked here: the first run is a silent backfill, month by month; a live run commits only the
measures whose report entry changed and writes exactly the expected events; the same payloads
read again write nothing and store nothing; a version printed after its action arrives with the
recheck an hour later; a bill that fails is retried by the next run, and one the backfill failed
is still written silently; and out of session the runner reads once a day.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.sc_statehouse import parse
from kestrel_ingest.adapters.sc_statehouse.live import run_live
from kestrel_ingest.adapters.sc_statehouse.parse import SC, SOURCE
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast import sc_fixtures as sc
from fast.kit import (
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

MAY5 = datetime(2026, 5, 6, 3, 0, tzinfo=UTC)  # 11 PM Eastern on May 5, 2026
MAY7 = datetime(2026, 5, 8, 3, 0, tzinfo=UTC)  # 11 PM Eastern on May 7
LATER = MAY7 + timedelta(hours=1, minutes=5)  # past the one-hour recheck


def backfill(conn: Any, store: LocalRawStore, **kw: Any) -> Any:
    return run_live(conn, sc.Site(date(2026, 5, 5), **kw), store, now=MAY5)


def page(code: str) -> str:
    return parse.page_url(sc.YEAR, parse.bill_ref(code))


# What May 6 and 7 added to the six measures, from their report entries and bill pages.
MAY_EVENTS = [
    # H 4086: recalled from the Senate committee and adopted with concurrence; printed May 6.
    *[("H 4086", "action.added")] * 2,
    ("H 4086", "stage.changed"),
    ("H 4086", "version.added"),
    # H 4813: the Senate's third reading (passed_both), then the House concurred by roll call.
    *[("H 4813", "action.added")] * 3,
    ("H 4813", "stage.changed"),
    # H 5641: second and third reading in the House, then introduced in the Senate; printed
    # May 7.
    *[("H 5641", "action.added")] * 4,
    *[("H 5641", "stage.changed")] * 2,
    ("H 5641", "version.added"),
    # H 5668: a House resolution introduced and adopted on May 7, sponsored by all 124 members.
    ("H 5668", "action.added"),
    ("H 5668", "bill.introduced"),
    *[("H 5668", "sponsor.changed")] * 124,
    ("H 5668", "stage.changed"),
    ("H 5668", "version.added"),
    # S 1043: reported favorably (printed May 6), read a second time by roll call, and given
    # unanimous consent for third reading.
    *[("S 1043", "action.added")] * 4,
    ("S 1043", "stage.changed"),
    ("S 1043", "version.added"),
    # S 26: recommitted. A referral after a committee report moves no stage forward.
    ("S 26", "action.added"),
]


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    site = sc.Site(date(2026, 5, 5))
    result = run_live(conn, site, store, now=MAY5)
    assert_silent_backfill(conn, result)
    # Five of the six measures existed on May 5 (H 5668 was introduced on May 7).
    assert result is not None and result.counts["changed"] == 5
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", SC) == 5
    assert count(conn, "select count(*) from core.bill_events") == 0
    # Two reports a month from November 2024 to May 2026, then one bill page per measure.
    months = 19
    assert sum("statusact.php" in u for u in site.urls) == 2 * months
    assert sum("/bills/" in u for u in site.urls) == 5
    # The reports were stored raw before they were read (rule 3).
    assert (
        count(
            conn,
            "select count(*) from ingest.raw_objects where source = %s and url like %s",
            SOURCE,
            "%statusact.php%",
        )
        == 2 * months
    )
    cursor = load_cursor(conn, SOURCE, SC).value
    assert cursor["year"] == 2025 and cursor["through"] == "2026-05-05"
    assert "backfill" not in cursor and cursor["retry"] == {} and cursor["recheck"] == {}
    assert sorted(cursor["bills"]) == ["H4086", "H4813", "H5641", "S1043", "S26"]
    # The session row the runner needs, from the second Tuesday in January.
    cur = conn.cursor()
    cur.execute(
        "select identifier, start_date from core.sessions where jurisdiction_id = %s", (SC,)
    )
    assert [tuple(r) for r in cur.fetchall()] == [("2025-2026", date(2025, 1, 14))]
    conn.commit()


def test_a_stopped_backfill_resumes(conn: Any, store: LocalRawStore) -> None:
    # The backfill stopped in April 2026, before it committed H 5641 (introduced April 30): the
    # next start is still a backfill, reads only April and May, and fetches only the bill page
    # it has not committed.
    cursor = load_cursor(conn, SOURCE, SC)
    assert cursor.value == {}
    backfill(conn, store)
    done = load_cursor(conn, SOURCE, SC).value
    bills = {k: v for k, v in done["bills"].items() if k != "H5641"}
    save_cursor(
        conn,
        SOURCE,
        SC,
        type(cursor)({**done, "backfill": {"month": "2026-04-01"}, "bills": bills}),
    )
    site = sc.Site(date(2026, 5, 5))
    result = run_live(conn, site, store, now=MAY5)
    assert_idempotent(conn, result)
    assert sum("statusact.php" in u for u in site.urls) == 4  # April and May
    assert [u for u in site.urls if "/bills/" in u] == [page("H5641")]
    assert "backfill" not in load_cursor(conn, SOURCE, SC).value


def test_a_live_run_writes_exactly_the_new_actions(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    site = sc.Site(date(2026, 5, 7))
    result = run_live(conn, site, store, now=MAY7)
    assert_changes(conn, result, MAY_EVENTS)
    # Two reports (May 5 to 7: from the backfill's last day), then the six changed bill pages.
    assert result is not None and result.counts["bills_changed"] == 6
    assert sum("statusact.php" in u for u in site.urls) == 2
    assert parse.report_url(sc.YEAR, "H", date(2026, 5, 5), date(2026, 5, 7)) in site.urls
    assert sum("/bills/" in u for u in site.urls) == 6
    cur = conn.cursor()
    cur.execute(
        "select identifier, stage, last_action_on from core.bills where jurisdiction_id = %s"
        " order by 1",
        (SC,),
    )
    assert [tuple(r) for r in cur.fetchall()] == [
        ("H 4086", "passed_both", date(2026, 5, 7)),
        ("H 4813", "passed_both", date(2026, 5, 7)),
        ("H 5641", "in_second_chamber", date(2026, 5, 7)),
        ("H 5668", "passed_origin", date(2026, 5, 7)),
        ("S 1043", "passed_committee", date(2026, 5, 7)),
        ("S 26", "passed_committee", date(2026, 5, 7)),
    ]
    conn.commit()
    # The roll call totals stay in the action text: no roll call is stored without member
    # positions (votehistory is disallowed), so Open States' copy can fill them (decision 0170).
    assert count(conn, "select count(*) from core.votes") == 0


def test_the_same_payloads_twice_write_no_new_events(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run_live(conn, sc.Site(date(2026, 5, 7)), store, now=MAY7)
    raw_before = count(conn, "select count(*) from ingest.raw_objects")
    # A second start reads from yesterday (the cursor is through today): every entry's digest
    # is known, so no bill page is fetched and nothing is written.
    second = sc.Site(date(2026, 5, 7))
    result = run_live(conn, second, store, now=MAY7)
    assert_idempotent(conn, result)
    assert second.urls == [
        parse.report_url(sc.YEAR, letter, date(2026, 5, 6), date(2026, 5, 7)) for letter in "HS"
    ]
    assert count(conn, "select count(*) from ingest.raw_objects") == raw_before + 2
    # A third start on the same reports: the bytes match, so nothing is stored or read.
    quiet = sc.Site(date(2026, 5, 7))
    result = run_live(conn, quiet, store, now=MAY7)
    assert_idempotent(conn, result)
    assert len(quiet.urls) == 2, quiet.urls  # the two reports only
    assert result is not None and result.counts["reports_unchanged"] == 2
    assert count(conn, "select count(*) from ingest.raw_objects") == raw_before + 2
    # Forget the digests and the report hashes: every measure is fetched again from the same
    # payloads and writes nothing new.
    cursor = load_cursor(conn, SOURCE, SC)
    save_cursor(conn, SOURCE, SC, type(cursor)({**cursor.value, "bills": {}, "reports": {}}))
    again = sc.Site(date(2026, 5, 7))
    result = run_live(conn, again, store, now=MAY7)
    assert_idempotent(conn, result)
    assert result is not None and result.counts["unchanged"] == 6


def test_a_late_version_arrives_with_the_recheck(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    # The May 7 run sees H 5641's third reading before its May 7 version is listed.
    early = sc.Site(date(2026, 5, 7), page_day=date(2026, 5, 6))
    result = run_live(conn, early, store, now=MAY7)
    assert result is not None and result.status == "succeeded"
    assert ("H 5641", "version.added") not in run_events(conn, result.run_id)
    assert len(load_cursor(conn, SOURCE, SC).value["recheck"]) == 6
    # Within the hour: nothing is due, and the unchanged reports are not read again.
    soon = sc.Site(date(2026, 5, 7))
    result = run_live(conn, soon, store, now=MAY7 + timedelta(minutes=30))
    assert_idempotent(conn, result)
    assert len(soon.urls) == 2
    # An hour on: each live-committed bill's page is read once more, and only the versions
    # printed since are new.
    later = sc.Site(date(2026, 5, 7))
    result = run_live(conn, later, store, now=LATER)
    assert result is not None and result.counts["rechecks"] == 6
    assert sum("/bills/" in u for u in later.urls) == 6
    # H 5641 and H 5668 were printed on May 7. H 5668's page listed no version yet, so its
    # own page stood in as its one version, and the printed version now replaces it.
    assert run_events(conn, result.run_id) == [
        ("H 5641", "version.added"),
        ("H 5668", "version.added"),
    ]
    cur = conn.cursor()
    cur.execute(
        "select v.source_version_key, v.removed_at is null from core.bill_versions v"
        " join core.bills b on b.id = v.bill_id where b.identifier = 'H 5668' order by 1"
    )
    assert [tuple(r) for r in cur.fetchall()] == [("5668", False), ("5668_20260507", True)]
    conn.commit()
    assert load_cursor(conn, SOURCE, SC).value["recheck"] == {}


def test_a_failed_bill_is_retried_by_the_next_run(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    failing = sc.Site(date(2026, 5, 7), fail={page("H4813"): 503})
    result = run_live(conn, failing, store, now=MAY7)
    assert result is not None and result.status == "partial"
    assert [e["ref"] for e in result.errors] == ["2025-2026/H4813"]
    assert load_cursor(conn, SOURCE, SC).value["retry"] == {
        "H4813": {"attempts": 1, "on": "2026-05-07"}
    }
    assert not [e for e in run_events(conn, result.run_id) if e[0] == "H 4813"]
    # The next start: the reports are unchanged, but a retry is waiting, so they are read again
    # and the retry writes H 4813's events once.
    result = run_live(conn, sc.Site(date(2026, 5, 7)), store, now=MAY7)
    assert result is not None and result.status == "succeeded"
    assert run_events(conn, result.run_id) == sorted(e for e in MAY_EVENTS if e[0] == "H 4813")
    assert load_cursor(conn, SOURCE, SC).value["retry"] == {}


def test_a_bill_the_backfill_failed_is_written_silently(conn: Any, store: LocalRawStore) -> None:
    result = backfill(conn, store, fail={page("S26"): 503})
    assert result is not None and result.status == "partial"
    retry = load_cursor(conn, SOURCE, SC).value["retry"]
    assert retry["S26"]["backfill"] is True
    # The first live run writes S 26 with its whole history as a backfill: no events for it.
    result = run_live(conn, sc.Site(date(2026, 5, 7)), store, now=MAY7)
    assert result is not None and result.status == "succeeded"
    assert run_events(conn, result.run_id) == sorted(e for e in MAY_EVENTS if e[0] != "S 26")
    assert (
        count(
            conn,
            "select count(*) from core.bills where jurisdiction_id = %s and identifier = %s",
            SC,
            "S 26",
        )
        == 1
    )
    assert load_cursor(conn, SOURCE, SC).value["retry"] == {}


def test_out_of_session_the_runner_reads_at_its_idle_pace(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    conn.cursor().execute(
        "update core.sessions set end_date = %s where jurisdiction_id = %s",
        (date(2026, 5, 6), SC),
    )
    conn.commit()
    first = run_live(conn, sc.Site(date(2026, 5, 7)), store, now=MAY7)
    assert first is not None
    assert run_live(conn, sc.Site(date(2026, 5, 7)), store, now=MAY7 + timedelta(minutes=2)) is None
