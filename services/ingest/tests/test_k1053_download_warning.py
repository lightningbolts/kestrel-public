"""One warning when the jobs' downloads of 24 hours pass the daily limit (K-1053, decision 0921)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

import pytest
from kestrel_ingest.health import check as health_check
from kestrel_ingest.health.check import run_check
from kestrel_ingest.health.downloads import (
    DEFAULT_LIMIT_BYTES,
    DOWNLOADS_SQL,
    download_limit,
    read_downloads,
)
from test_k13_health import NOW, add_run, admin
from test_k13_health import conn as conn
from test_k13_health import db as db
from test_k901_health_alerts import Fake

GB = 1000**3
HOUR = timedelta(hours=1)
DAY = timedelta(hours=24)


def finished(db: str, adapter: str, size: int | None, at: datetime, kind: str = "live") -> None:
    counts = {"fetched": 1} if size is None else {"fetched": 1, "db_bytes_received": size}
    admin(
        db,
        "insert into ingest.runs (adapter, kind, status, started_at, finished_at, counts,"
        " code_version) values (%s, %s, 'succeeded', %s, %s, %s::jsonb, 't')",
        (adapter, kind, at - timedelta(minutes=1), at, json.dumps(counts)),
    )


def check(db: str, conn: Any, channel: Fake, at: datetime, **kw: Any) -> dict[str, int]:
    """One check with the pipeline alive, so no outage alert joins the download warning."""
    add_run(db, "heartbeat", None, "succeeded", at - timedelta(minutes=3))
    return run_check(conn, [channel], at, "https://example.test/health", delivery="first", **kw)


def incidents(conn: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(
        "select opened_at, closed_at from ingest.health_incidents"
        " where adapter = 'daily-downloads' order by opened_at"
    )
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows


def test_at_the_limit_nothing_is_sent(db: str, conn: Any) -> None:
    finished(db, "openstates", 5 * GB, NOW - HOUR)
    email = Fake("email")
    check(db, conn, email, NOW)
    assert not email.messages and not incidents(conn)


def test_over_the_limit_sends_one_warning_with_the_total_and_the_top_five(
    db: str, conn: Any
) -> None:
    # openstates leads only as the sum of its two runs; a backfill counts like a live run.
    finished(db, "openstates", 1_300_000_000, NOW - 2 * HOUR)
    finished(db, "openstates", 1_100_000_000, NOW - HOUR, kind="backfill")
    finished(db, "us-votes", 1_500_000_000, NOW - HOUR)
    finished(db, "lobby-rollups", 1_200_000_000, NOW - HOUR)
    finished(db, "wa-wslws", 640_000_000, NOW - HOUR)
    finished(db, "tx-tlo", 450_000_000, NOW - HOUR)
    finished(db, "ny-senate", 60_000_000, NOW - HOUR)
    finished(db, "silent", None, NOW - HOUR)
    email = Fake("email")
    check(db, conn, email, NOW)
    (message,) = email.messages
    assert message.kind == "alert"
    assert message.subject == "Kestrel downloads: 6.25 GB in 24 hours, over the 5 GB limit"
    # 9 runs: the 8 above and the heartbeat, which records no bytes either.
    assert message.text == (
        "Kestrel's jobs downloaded 6.25 GB from the database in the 24 hours before"
        " 2026-11-20 18:00 UTC. The limit is 5 GB.\n"
        "The jobs that downloaded most:\n"
        "1. openstates: 2.4 GB\n"
        "2. us-votes: 1.5 GB\n"
        "3. lobby-rollups: 1.2 GB\n"
        "4. wa-wslws: 640 MB\n"
        "5. tx-tlo: 450 MB\n"
        "2 of the 9 runs that finished in that time recorded no download size, so the real total"
        " may be higher.\n"
        "This counts only the jobs' own downloads, as recorded in the run log. It does not count"
        " what the website reads, or jobs that keep no run log.\n"
        "You get this once. It is sent again only if the total falls to 4 GB and then passes"
        " 5 GB again."
    )


def test_still_over_sends_nothing_more(db: str, conn: Any) -> None:
    email = Fake("email")
    finished(db, "openstates", 6 * GB, NOW - HOUR)
    check(db, conn, email, NOW)
    finished(db, "openstates", 6 * GB, NOW + HOUR)
    for later in (timedelta(minutes=5), HOUR, 5 * HOUR):
        check(db, conn, email, NOW + later)
    assert len(email.messages) == 1 and len(incidents(conn)) == 1


def test_back_under_clears_without_a_message_and_a_later_rise_warns_again(
    db: str, conn: Any
) -> None:
    email = Fake("email")
    finished(db, "openstates", 6 * GB, NOW - HOUR)
    check(db, conn, email, NOW)
    check(db, conn, email, NOW + DAY)
    assert incidents(conn) == [(NOW, NOW + DAY)]
    assert len(email.messages) == 1
    finished(db, "openstates", 7 * GB, NOW + DAY + HOUR)
    check(db, conn, email, NOW + DAY + 2 * HOUR)
    first, second = email.messages
    assert "7 GB in 24 hours" in second.subject and first.key != second.key


def test_a_total_that_hovers_at_the_limit_warns_once(db: str, conn: Any) -> None:
    email = Fake("email")
    finished(db, "openstates", 9 * GB // 2, NOW - HOUR)
    finished(db, "us-votes", 1 * GB, NOW - 20 * HOUR)
    check(db, conn, email, NOW)  # 5.5 GB
    check(db, conn, email, NOW + 5 * HOUR)  # 4.5 GB: under the limit, not clear of it
    finished(db, "us-votes", 1 * GB, NOW + 6 * HOUR)
    check(db, conn, email, NOW + 7 * HOUR)  # 5.5 GB again
    assert len(email.messages) == 1
    assert incidents(conn) == [(NOW, None)]


def test_only_runs_finished_in_the_last_24_hours_count(db: str, conn: Any) -> None:
    finished(db, "before", 9 * GB, NOW - DAY)
    finished(db, "oldest", 1 * GB, NOW - DAY + timedelta(seconds=1))
    finished(db, "newest", 2 * GB, NOW)
    finished(db, "after", 9 * GB, NOW + timedelta(seconds=1))
    admin(
        db,
        "insert into ingest.runs (adapter, kind, started_at, counts, code_version)"
        """ values ('open', 'live', %s, '{"db_bytes_received": 9000000000}', 't')""",
        (NOW - HOUR,),
    )
    found = read_downloads(conn, NOW)
    assert (found.total, found.runs, found.unrecorded) == (3 * GB, 2, 0)
    assert found.jobs == [("newest", 2 * GB), ("oldest", 1 * GB)]


def test_runs_without_a_size_are_counted_apart(db: str, conn: Any) -> None:
    assert read_downloads(conn, NOW).runs == 0
    finished(db, "mixed", 2 * GB, NOW - HOUR)
    finished(db, "mixed", None, NOW - HOUR)
    finished(db, "zero", 0, NOW - HOUR)
    for i in range(6):
        finished(db, f"silent-{i}", None, NOW - HOUR)
    found = read_downloads(conn, NOW)
    assert (found.total, found.runs, found.unrecorded) == (2 * GB, 9, 7)
    assert found.jobs == [("mixed", 2 * GB), ("zero", 0)]


def test_a_warning_says_nothing_of_unrecorded_runs_when_there_are_none(db: str, conn: Any) -> None:
    finished(db, "openstates", 6 * GB, NOW - HOUR)
    finished(db, "heartbeat", 1000, NOW - timedelta(minutes=2))
    email = Fake("email")
    run_check(conn, [email], NOW)
    (message,) = email.messages
    assert "recorded no download size" not in message.text


def test_a_failed_send_is_tried_again_at_the_next_check(db: str, conn: Any) -> None:
    finished(db, "openstates", 6 * GB, NOW - HOUR)
    email = Fake("email", fail=True)
    assert check(db, conn, email, NOW)["send_failed"] == 1
    email.fail = False
    # Five minutes later nothing is measured, but the same message still goes out.
    assert check(db, conn, email, NOW + timedelta(minutes=5))["sent"] == 1
    assert len(email.messages) == 1


def test_an_outage_and_a_download_warning_are_separate_messages(db: str, conn: Any) -> None:
    finished(db, "openstates", 6 * GB, NOW - HOUR)
    email = Fake("email")
    run_check(conn, [email], NOW)
    assert sorted(m.subject.split(":")[0] for m in email.messages) == [
        "Kestrel downloads",
        "Kestrel major outage",
    ]


def test_it_measures_once_an_hour(db: str, conn: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    measured: list[datetime] = []

    def record(conn: Any, now: datetime) -> Any:
        measured.append(now)
        return read_downloads(conn, now)

    monkeypatch.setattr("kestrel_ingest.health.downloads.read_downloads", record)
    # Cron starts a few seconds early or late: 59 min 50 s after the last one is an hour.
    times = [timedelta(minutes=m) for m in (0, 5, 30, 55)] + [HOUR - timedelta(seconds=10)]
    for t in times:
        check(db, conn, Fake("email"), NOW + t)
    assert measured == [NOW, NOW + times[-1]]


def test_a_failed_measurement_is_reported_and_stops_no_other_alert(
    db: str, conn: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("kestrel_ingest.health.downloads.DOWNLOADS_SQL", "select 1/0, %s, %s")
    email = Fake("email")
    alerting: list[str] = []
    health_check.run_check(conn, [email], NOW, alerting=alerting)
    assert [m.subject for m in email.messages] == ["Kestrel major outage: ingestion stopped"]
    assert "daily-downloads" in capsys.readouterr().err
    assert "daily-downloads: not measured" in alerting


def test_the_limit_setting(capsys: pytest.CaptureFixture[str]) -> None:
    name = "HEALTH_DAILY_DOWNLOAD_LIMIT_GB"
    assert DEFAULT_LIMIT_BYTES == 5 * 1000**3
    assert download_limit({}) == download_limit({name: "  "}) == DEFAULT_LIMIT_BYTES
    assert download_limit({name: "7.5"}) == 7_500_000_000
    assert capsys.readouterr().err == ""
    for bad in ("five", "0", "-1", "nan", "inf", "5GB"):
        assert download_limit({name: bad}) == DEFAULT_LIMIT_BYTES
        assert name in capsys.readouterr().err


def test_a_changed_limit_is_used(db: str, conn: Any) -> None:
    finished(db, "openstates", 6 * GB, NOW - HOUR)
    email = Fake("email")
    check(db, conn, email, NOW, download_limit=8 * GB)
    assert not email.messages


def test_the_query_reads_the_window_through_the_finished_at_index(db: str, conn: Any) -> None:
    # 200,000 runs over 200 days, about 1,000 a day.
    admin(
        db,
        "insert into ingest.runs (adapter, kind, status, started_at, finished_at, counts,"
        " code_version)"
        " select 'source-' || i %% 180, 'live', 'succeeded', t, t,"
        """ '{"db_bytes_received": 1000}', 't'"""
        " from generate_series(1, 200000) i,"
        " lateral (select %s::timestamptz - i * interval '86.4 seconds' as t) x",
        (NOW,),
    )
    admin(db, "vacuum analyze ingest.runs")
    cur = conn.cursor()
    cur.execute("explain (analyze, format json) " + DOWNLOADS_SQL, (NOW, NOW))
    value = cur.fetchone()[0]
    plan = (value if isinstance(value, list) else json.loads(value))[0]["Plan"]
    nodes = [plan]
    for node in nodes:
        nodes.extend(node.get("Plans", []))
    assert any(n.get("Index Name") == "runs_finished" for n in nodes), plan
    assert not any(n["Node Type"] == "Seq Scan" for n in nodes), plan
    # Only the window's rows are read, and at most five come back.
    assert max(n["Actual Rows"] for n in nodes) <= 1001
    assert plan["Actual Rows"] == 5
