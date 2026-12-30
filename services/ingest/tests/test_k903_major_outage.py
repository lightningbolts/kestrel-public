from datetime import timedelta
from typing import Any

import pytest
from kestrel_ingest.health.check import run_check
from kestrel_ingest.health.notify import Channel, Notice
from test_k13_health import NOW, add_run, admin, incident_detail
from test_k13_health import conn as conn
from test_k13_health import db as db
from test_k901_health_alerts import STEP, URL, Fake


def success(db: str, step: int) -> None:
    add_run(db, "other", None, "succeeded", NOW + step * STEP - timedelta(minutes=2))


def failures(db: str, count: int) -> None:
    admin(db, "delete from ingest.freshness_targets")
    for i in range(count):
        name = f"source-{i}"
        admin(
            db,
            "insert into ingest.freshness_targets (adapter,target,in_session_only)"
            " values (%s, interval '2 hours', false)",
            (name,),
        )
        for step in (2, 1):
            add_run(db, name, None, "failed", NOW - step * STEP)
    success(db, 0)


@pytest.mark.parametrize("count", [1, 4])
def test_isolated_failures(db: str, conn: Any, count: int) -> None:
    failures(db, count)
    email = Fake("email")
    for step in (0, 12):
        if step:
            success(db, step)
        assert run_check(conn, [email], NOW + step * STEP)["alerting"] == count
    assert not email.messages


@pytest.mark.parametrize("mode", ["first", "all"])
def test_broad_failure(db: str, conn: Any, mode: str) -> None:
    failures(db, 5)
    push, email = Fake("slack"), Fake("email")
    channels: list[Channel] = [push, email]
    for step in (0, 2, 3, 4):
        if step:
            success(db, step)
        counts = run_check(conn, channels, NOW + step * STEP, URL, delivery=mode)
        assert counts["sent"] == ((2 if mode == "all" else 1) if step == 3 else 0)
    (alert,) = push.messages
    assert alert.subject == "Kestrel major outage: 5 sources down"
    assert incident_detail(conn, "major-outage")["kind"] == "broad_failure"
    assert email.messages == ([alert] if mode == "all" else [])


def test_pipeline_and_continuous_clear(db: str, conn: Any) -> None:
    add_run(db, "other", None, "succeeded", NOW - timedelta(minutes=18))
    add_run(db, "worker-deploy", None, "succeeded", NOW - STEP)
    add_run(db, "archive", None, "succeeded", NOW - STEP, kind="backfill")
    push, email = Fake("slack"), Fake("email")

    def check(step: int) -> None:
        run_check(conn, [push, email], NOW + step * STEP, URL, delivery="first")

    check(0)
    assert incident_detail(conn, "major-outage")["kind"] == "pipeline_stopped"
    assert push.messages[0].subject == "Kestrel major outage: ingestion stopped"
    success(db, 1)
    check(1)
    assert incident_detail(conn, "major-outage")["clear_since"]
    check(5)
    assert not incident_detail(conn, "major-outage").get("clear_since")
    success(db, 6)
    check(6)
    check(8)
    assert len(push.messages) == 1
    success(db, 9)
    check(9)
    check(10)
    alert, recovery = push.messages
    assert recovery.subject == "Kestrel outage resolved"
    assert "45 min" in recovery.text and URL in recovery.text
    assert alert.key != recovery.key and not email.messages


def test_legacy_source_recovery(db: str, conn: Any) -> None:
    failures(db, 1)
    email = Fake("email")
    run_check(conn, [email], NOW)
    admin(
        db,
        """update ingest.health_incidents set notices = '{"alert:email":"sent"}'
          where adapter = 'source-0'""",
    )
    add_run(db, "source-0", None, "succeeded", NOW)
    assert run_check(conn, [email], NOW + STEP)["closed"] == 1
    assert not email.messages


def test_both_causes_and_stale_target_limit(db: str, conn: Any) -> None:
    failures(db, 4)
    admin(
        db,
        """insert into ingest.freshness_targets (adapter,target,in_session_only)
        values ('fast', interval '1 hour', false), ('slow', interval '61 minutes', false)""",
    )
    email = Fake("email")
    for step in (0, 1, 4):
        run_check(conn, [email], NOW + step * STEP, URL)
    (alert,) = email.messages
    assert alert.subject == "Kestrel major outage: ingestion stopped; 5 sources down"
    assert "fast" in alert.text and "slow" not in alert.text
    success(db, 5)
    add_run(db, "source-0", None, "succeeded", NOW + 4 * STEP)
    # The pipeline resumes and one source recovers, leaving four down.
    run_check(conn, [email], NOW + 5 * STEP, URL)
    assert incident_detail(conn, "major-outage")["clear_since"]


@pytest.mark.parametrize("pipeline_first", [False, True])
def test_escalation_once_per_new_cause(db: str, conn: Any, pipeline_first: bool) -> None:
    failures(db, 5)
    email = Fake("email")
    if pipeline_first:
        start, escalation = 4, 7
        earlier, new, subject = "ingestion stopped", "broad_failure", "5 sources down"
    else:
        run_check(conn, [email], NOW)
        start, escalation = 3, 4
        earlier, new, subject = "5 sources down", "pipeline_stopped", "ingestion stopped"
    opened = NOW + start * STEP
    assert run_check(conn, [email], opened)["sent"] == 1
    assert run_check(conn, [email], NOW + escalation * STEP)["sent"] == 1
    assert run_check(conn, [email], NOW + (escalation + 1) * STEP)["sent"] == 0
    initial, alert = email.messages
    assert initial.key != alert.key and alert.key.endswith(f"|alert|{new}")
    assert alert.subject == f"Kestrel major outage: {subject}"
    assert earlier in alert.text and opened.strftime("%Y-%m-%d %H:%M UTC") in alert.text
    detail = incident_detail(conn, "major-outage")
    assert detail["kind"] == "both"
    assert detail["notified_kinds"] == ["broad_failure", "pipeline_stopped"]


def test_slow_stale_source_now_failing_counts(db: str, conn: Any) -> None:
    failures(db, 4)
    admin(
        db,
        """insert into ingest.freshness_targets (adapter,target,in_session_only)
        values ('slow', interval '6 hours', false)""",
    )
    for step in (0, 1):
        run_check(conn, [], NOW + step * STEP)
    assert incident_detail(conn, "slow")["reason"] == "stale"
    for step in (2, 3):
        add_run(db, "slow", None, "failed", NOW + step * STEP)
    success(db, 4)
    email = Fake("email")
    run_check(conn, [email], NOW + 4 * STEP)
    assert email.messages[0].subject == "Kestrel major outage: 5 sources down"
    assert "slow" in email.messages[0].text


def test_threshold_scales_with_eligible_sources(db: str, conn: Any) -> None:
    failures(db, 5)
    admin(
        db,
        """insert into ingest.freshness_targets (adapter,target,in_session_only)
        select 'fast-' || i, interval '1 hour', false from generate_series(1,75) i""",
    )
    email = Fake("email")
    run_check(conn, [email], NOW)
    run_check(conn, [email], NOW + 3 * STEP)
    assert not email.messages
    run_check(conn, [email], NOW + 6 * STEP)
    detail = incident_detail(conn, "major-outage")
    assert detail["threshold"] == 8 and detail["down_count"] == 80


def test_failing_sources_without_targets_do_not_raise_threshold(db: str, conn: Any) -> None:
    failures(db, 5)
    for i in range(60):
        for step in (2, 1):
            add_run(db, f"untargeted-{i}", None, "failed", NOW - step * STEP)
    email = Fake("email")
    for step in (0, 2, 3):
        if step:
            success(db, step)
        run_check(conn, [email], NOW + step * STEP)
    assert email.messages[0].subject == "Kestrel major outage: 5 sources down"
    assert incident_detail(conn, "major-outage")["threshold"] == 5


def test_two_delayed_recoveries_retry_as_one_group(db: str, conn: Any) -> None:
    class Recorder(Fake):
        def send(self, notice: Notice) -> None:
            self.messages.append(notice)
            if self.fail and notice.kind == "recovery":
                raise RuntimeError

    failures(db, 1)
    email = Recorder("email")
    email.fail = True  # every recovery fails until both outages' recoveries are pending
    for step in (4, 12):
        counts = run_check(conn, [email], NOW + step * STEP)
        assert counts["sent"] == 1  # the alert; outage 1's recovery fails at step 12
        success(db, step + 1)
        for offset in (1, 4):
            run_check(conn, [], NOW + (step + offset) * STEP)
    assert run_check(conn, [email], NOW + 16 * STEP, URL)["send_failed"] == 1
    email.fail = False
    success(db, 17)
    assert run_check(conn, [email], NOW + 17 * STEP, URL)["sent"] == 1
    failed, retry = email.messages[-2:]
    assert failed.key == retry.key and retry.kind == "recovery"
    assert retry.text.count("Ended:") == 2 and retry.text.count(URL) == 1
    assert run_check(conn, [email], NOW + 18 * STEP)["sent"] == 0
