# ruff: noqa: F811  (the K-08 fixtures imported below are used as test arguments)
"""K-981 (decision 0876): rule reminders have a short job of their own, a missed day is made up for
three days with words that are still true, and loading old filings records nothing."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest import follow_events
from kestrel_ingest.alerts import rule_match, rule_send

from .test_k08_alerts import (  # noqa: F401 (admin, dispatcher, resend are fixtures)
    FakeResend,
    _all,
    _one,
    admin,
    dispatcher,
    resend,
)
from .test_k944_rule_alerts import TZ, WA, Rules, deliveries, follow, member, rule

ROOT = Path(__file__).resolve().parents[4]
DAY = date(2027, 3, 10)  # a Wednesday


def noon(day: date) -> datetime:
    return datetime.combine(day, time(12), TZ).astimezone(UTC)


def seen(admin: Any, day: date) -> None:
    """The filings were first stored on this day."""
    admin.cursor().execute("update core.rule_filings set first_seen_at = %s", (noon(day),))


def recorded(admin: Any) -> list[tuple[str, date]]:
    rows = _all(
        admin,
        "select type, occurred_on from core.follow_events where jurisdiction_id = %s order by id",
        (WA,),
    )
    return [(str(t), d) for t, d in rows]


def run(conn: Any, *days: date) -> list[int]:
    return [follow_events.record_due(conn, noon(d)) for d in days]


def after(n: int) -> date:
    return DAY + timedelta(days=n)


@pytest.mark.parametrize("late", [0, 1, 2, 3])
def test_a_rule_that_took_effect_on_a_skipped_day_is_recorded_once(
    conn: Any, admin: Any, late: int
) -> None:
    rules = Rules(admin, conn, closes=after(200))
    rules.add("27-05-001", "final", effective_on=DAY)
    seen(admin, after(-5))
    assert run(conn, after(-1), after(late), after(late), after(3)) == [0, 1, 0, 0]
    assert recorded(admin) == [("rule.effective", DAY)]


def test_a_rule_that_took_effect_four_days_ago_is_not_news(conn: Any, admin: Any) -> None:
    rules = Rules(admin, conn, closes=after(200))
    rules.add("27-05-001", "final", effective_on=DAY)
    seen(admin, after(-5))
    assert run(conn, after(4)) == [0]


def test_a_missed_closing_reminder_is_recorded_only_while_comments_are_open(
    conn: Any, admin: Any
) -> None:
    Rules(admin, conn, closes=DAY)
    seen(admin, after(-30))
    assert run(conn, after(-3), after(-2)) == [0, 0]  # too late for "7 days", too early for "1 day"
    assert run(conn, DAY, DAY) == [1, 0]
    assert recorded(admin) == [("rule.closes_1", DAY)]


def test_a_deadline_that_has_passed_records_nothing(conn: Any, admin: Any) -> None:
    Rules(admin, conn, closes=DAY)
    seen(admin, after(-30))
    assert run(conn, after(1), after(2)) == [0, 0]
    late_evening = datetime(2027, 3, 11, 7, 30, tzinfo=UTC)  # March 10, 11:30 PM in Washington
    assert follow_events.record_due(conn, late_evening) == 1


@pytest.mark.parametrize(("left", "new"), [(8, 0), (7, 1), (6, 1), (5, 1), (4, 1), (3, 0)])
def test_the_seven_day_reminder_is_made_up_for_three_days(
    conn: Any, admin: Any, left: int, new: int
) -> None:
    Rules(admin, conn, closes=DAY)
    seen(admin, after(-30))
    assert run(conn, after(-left), after(-left)) == [new, 0]


def test_loading_old_filings_records_nothing(conn: Any, admin: Any) -> None:
    """A backfill stores a rule that took effect yesterday, one that closes today and one that
    closes in five days. Each reminder's day was before the filing was here."""
    rules = Rules(admin, conn, kind="backfill", closes=after(200))
    rules.add("27-05-001", "final", effective_on=after(-1))
    rules.add("27-05-002", "emergency", effective_on=after(-3))
    seen(admin, DAY)
    assert run(conn, DAY) == [0]
    admin.cursor().execute("update core.rule_filings set comments_close_on = %s", (DAY,))
    assert run(conn, DAY) == [0]
    admin.cursor().execute("update core.rule_filings set comments_close_on = %s", (after(5),))
    assert run(conn, DAY) == [0]
    assert recorded(admin) == []


def test_a_withdrawn_or_replaced_filing_records_nothing_late(conn: Any, admin: Any) -> None:
    rules = Rules(admin, conn, closes=DAY)
    rules.add("27-05-001", "final", effective_on=after(-1))
    rules.add("27-06-001", "withdrawal", filed_on=after(-2))
    admin.cursor().execute("update core.rulemakings set stage = 'withdrawn'")
    seen(admin, after(-30))
    assert run(conn, DAY) == [0]


@pytest.mark.parametrize(
    ("closes_in", "words"),
    [
        (5, "Comments close in 5 days, on "),
        (1, "Comments close in 1 day, on "),
        (0, "Comments close today, "),
    ],
)
def test_the_words_count_the_days_that_are_left(
    conn: Any, admin: Any, dispatcher: Any, closes_in: int, words: str
) -> None:
    _, user, ws = member(admin)
    at = datetime.now(TZ).replace(hour=12, minute=0)
    Rules(admin, conn, closes=at.date() + timedelta(days=closes_in))
    follow(admin, ws, user)
    rule(admin, ws, user)
    seen(admin, at.date() - timedelta(days=30))
    assert follow_events.record_due(conn, at) == 1
    assert rule_match.match_pending(dispatcher, now=at) == 1
    [(_, _, detail, status)] = deliveries(admin)
    assert detail.startswith(words) and status == "sent"


def test_a_late_effective_reminder_is_matched_and_mailed(
    conn: Any, admin: Any, dispatcher: Any, resend: FakeResend
) -> None:
    _, user, ws = member(admin)
    at = datetime.now(TZ)
    rules = Rules(admin, conn, closes=at.date() + timedelta(days=200))
    rules.add("27-05-001", "final", effective_on=at.date() - timedelta(days=3))
    follow(admin, ws, user)
    rule(admin, ws, user, channel="email")
    seen(admin, at.date() - timedelta(days=30))
    assert follow_events.record_due(conn, at) == 1
    assert rule_match.match_pending(dispatcher, now=at) == 1
    assert rule_send.send_due(dispatcher, now=at + timedelta(minutes=1)) == {"sent": 1}
    [(_, _, body)] = resend.requests
    assert "Takes effect" in body["text"]


@pytest.mark.parametrize(("closes_in", "at_once"), [(1, False), (0, True)])
def test_a_daily_digest_counts_from_its_own_day(
    conn: Any, admin: Any, dispatcher: Any, resend: FakeResend, closes_in: int, at_once: bool
) -> None:
    """At noon the next digest is tomorrow: a deadline tomorrow is "today" by then, and one that is
    today cannot wait for it."""
    _, user, ws = member(admin)
    at = datetime.now(TZ).replace(hour=12, minute=0) + timedelta(days=1)
    Rules(admin, conn, closes=at.date() + timedelta(days=closes_in))
    follow(admin, ws, user)
    rule(admin, ws, user, channel="email", cadence="daily")
    seen(admin, at.date() - timedelta(days=30))
    assert follow_events.record_due(conn, at) == 1
    assert rule_match.match_pending(dispatcher, now=at) == 1
    soon = rule_send.send_due(dispatcher, now=at + timedelta(minutes=1))
    assert soon == ({"sent": 1} if at_once else {})
    digest = rule_match.next_digest(at) + timedelta(minutes=1)
    assert rule_send.send_due(dispatcher, now=digest) == ({} if at_once else {"sent": 1})
    [(_, _, body)] = resend.requests
    assert "Comments close today, " in body["text"]


def waiting(
    conn: Any, admin: Any, dispatcher: Any, at: datetime, closes: date, tz: str | None = None
) -> Rules:
    """One closing reminder by email, matched and not sent."""
    _, user, ws = member(admin)
    rules = Rules(admin, conn, closes=closes)
    if tz:
        zone = "update core.jurisdictions set timezone = %s where id = %s"
        admin.cursor().execute(zone, (tz, WA))
    follow(admin, ws, user)
    rule(admin, ws, user, channel="email")
    seen(admin, closes - timedelta(days=60))
    assert follow_events.record_due(conn, at) == 1
    assert rule_match.match_pending(dispatcher, now=at) == 1
    return rules


def test_a_closing_reminder_stops_at_midnight_where_the_rule_is(
    conn: Any, admin: Any, dispatcher: Any, resend: FakeResend
) -> None:
    at = datetime.now(TZ).replace(hour=20, minute=0) + timedelta(days=1)
    waiting(conn, admin, dispatcher, at, at.date(), "America/New_York")
    # 10 PM Pacific on the closing day is 1 AM the next day in the East.
    assert rule_send.send_due(dispatcher, now=at.replace(hour=22)) == {"suppressed": 1}
    assert resend.requests == []


def test_a_message_that_waits_past_midnight_says_what_is_true_when_it_leaves(
    conn: Any, admin: Any, dispatcher: Any, resend: FakeResend
) -> None:
    at = datetime.now(TZ).replace(hour=20, minute=0) + timedelta(days=1)
    waiting(conn, admin, dispatcher, at, at.date() + timedelta(days=1))
    assert deliveries(admin)[0][2].startswith("Comments close in 1 day, ")
    assert rule_send.send_due(dispatcher, now=at + timedelta(hours=5)) == {"sent": 1}
    [(_, _, body)] = resend.requests
    assert "Comments close today, " in body["text"]


def test_a_reminder_too_late_for_its_kind_is_not_mailed(
    conn: Any, admin: Any, dispatcher: Any, resend: FakeResend
) -> None:
    at = datetime.now(TZ).replace(hour=12, minute=0) + timedelta(days=1)
    waiting(conn, admin, dispatcher, at, at.date() + timedelta(days=7))
    assert rule_send.send_due(dispatcher, now=at + timedelta(days=4)) == {"suppressed": 1}


@pytest.mark.parametrize("matched", [False, True])
def test_a_deadline_moved_after_the_reminder_was_recorded_stops_it(
    conn: Any, admin: Any, dispatcher: Any, resend: FakeResend, matched: bool
) -> None:
    at = datetime.now(TZ).replace(hour=12, minute=0) + timedelta(days=1)
    move = "update core.rule_filings set comments_close_on = comments_close_on + 7"
    if matched:
        waiting(conn, admin, dispatcher, at, at.date() + timedelta(days=7))
        admin.cursor().execute(move)
        assert rule_send.send_due(dispatcher, now=at + timedelta(minutes=1)) == {"suppressed": 1}
        return
    _, user, ws = member(admin)
    Rules(admin, conn, closes=at.date() + timedelta(days=7))
    follow(admin, ws, user)
    rule(admin, ws, user, channel="email")
    assert follow_events.record_due(conn, at) == 1
    admin.cursor().execute(move)
    assert rule_match.match_pending(dispatcher, now=at) == 0
    assert follow_events.record_due(conn, at + timedelta(days=7)) == 1  # on the new date


def test_the_job_runs_as_cron_does_and_logs_its_run(conn: Any, admin: Any) -> None:
    today = datetime.now(TZ).date()
    rules = Rules(admin, conn, closes=today + timedelta(days=200))
    rules.add("27-05-001", "final", effective_on=today)
    name = _one(admin, "select current_database()")
    url = f"postgres://kestrel_normalizer:kestrel_normalizer@localhost:5432/{name}"
    for _ in range(2):
        done = subprocess.run(
            [sys.executable, "-m", "kestrel_ingest.follow_events"],
            env={**os.environ, "KESTREL_NORMALIZER_DATABASE_URL": url},
            capture_output=True, text=True, timeout=60, check=False,
        )  # fmt: skip
        assert done.returncode == 0, done.stderr
    rows = _all(
        admin,
        "select status, counts from ingest.runs where adapter = 'rule-reminders'"
        " order by id desc limit 2",
    )
    assert [(s, c["rule_reminders"]) for s, c in rows] == [("succeeded", 0), ("succeeded", 1)]


def test_no_catch_up_job_can_hold_the_reminders_up() -> None:
    lines = [
        line
        for line in (ROOT / "infra/cron/crontab").read_text().splitlines()
        if line.endswith("rule-reminders.log 2>&1") and not line.startswith("#")
    ]
    [line] = lines
    assert line.startswith("*/15 * * * * flock -n /tmp/kestrel-rule-reminders.lock ")
    assert "/infra/worker/slot.sh " in line
    slot = (ROOT / "infra/worker/slot.sh").read_text()
    found = re.search(r'catchup_re="\$\{KC_CATCHUP_RE:-(.*)\}"', slot)
    assert found is not None
    assert re.search(found[1], "kestrel_ingest.text.worker")  # the lane they used to wait in
    assert not re.search(found[1], "kestrel_ingest.follow_events")
    worker = ROOT / "services/ingest/src/kestrel_ingest/text/worker.py"
    assert "follow_events" not in worker.read_text()


def test_a_run_reads_two_small_index_ranges(conn: Any, admin: Any) -> None:
    rules = Rules(admin, conn, closes=after(200))
    admin.cursor().execute(
        "insert into core.rule_filings (jurisdiction_id, document_number, kind, source_kind,"
        " agency_id, title, comments_close_on, effective_on, first_seen_at, source_url,"
        " source_key, content_hash)"
        " select %s, 'k981-' || g, case when g %% 2 = 0 then 'final' else 'proposed' end, 'x', %s,"
        " 'Water', case when g %% 2 = 1 then date '2020-01-01' + g %% 4000 end,"
        " case when g %% 2 = 0 then date '2020-01-01' + g %% 4000 end, now() - interval '9 years',"
        " 'https://example.test/f', 'k981:' || g, 'h' from generate_series(1, 40000) g",
        (WA, rules.agency),
    )
    admin.cursor().execute("analyze core.rule_filings")
    follow_events.record_due(conn, noon(DAY))
    rows = _all(
        admin,
        "explain (analyze, buffers) " + follow_events._DUE,
        follow_events.due_params(noon(DAY)),
    )
    plan = "\n".join(r[0] for r in rows)
    assert "rule_filings_effective" in plan and "rule_filings_open_comments" in plan, plan
    assert "Seq Scan on rule_filings" not in plan, plan
    hit = sum(int(n) for n in re.findall(r"(?:hit|read)=(\d+)", plan.split("\n")[1]))
    assert hit < 1500, plan
