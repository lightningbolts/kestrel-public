from collections.abc import Mapping
from datetime import timedelta
from typing import Any

import pytest
from kestrel_ingest.health import __main__ as cli
from kestrel_ingest.health.check import run_check
from kestrel_ingest.health.notify import Channel, Notice, SlackChannel, alert_settings
from kestrel_ingest.notify import slack
from test_k13_health import HOST, NOW, add_run, admin, health_row
from test_k13_health import conn as conn
from test_k13_health import db as db

URL = "https://example.test/health"
HOOK = "https://hooks.slack.com/services/test/test/test"
STEP = timedelta(minutes=5)


class Fake:
    kind = "push"

    def __init__(self, name: str, fail: bool = False):
        self.name = name
        self.fail = fail
        self.messages: list[Notice] = []

    def send(self, notice: Notice) -> None:
        if self.fail:
            raise RuntimeError("secret")
        self.messages.append(notice)


def prepare(db: str, conn: Any, count: int = 3) -> None:
    admin(db, "delete from ingest.freshness_targets")
    admin(
        db,
        """insert into ingest.freshness_targets
        (adapter,jurisdiction_id,target,in_session_only)
        select 'source-' || lpad(i::text,2,'0'), '', interval '1 hour', false
        from generate_series(1,%s::int) i""",
        (count,),
    )
    add_run(db, "other", None, "succeeded", NOW - 4 * STEP)
    run_check(conn, [], NOW - 3 * STEP)
    run_check(conn, [], NOW - 2 * STEP)


@pytest.mark.parametrize(
    ("mode", "fail"), [("all", False), ("all", True), ("first", False), ("first", True)]
)
def test_delivery(
    db: str, conn: Any, mode: str, fail: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    prepare(db, conn)
    push, email = Fake("slack", fail), Fake("email")
    channels: list[Channel] = [push, email]
    recipients = [push, email] if mode == "all" else [email if fail else push]
    first_round = [c for c in recipients if not c.fail]
    counts = run_check(conn, channels, NOW + STEP, URL, delivery=mode)
    assert counts["sent"] == len(first_round)
    assert counts["send_failed"] == int(fail)
    assert "secret" not in capsys.readouterr().err
    cur = conn.cursor()
    cur.execute("select notices from ingest.health_incidents where reason = 'outage'")
    assert [set(r[0]) for r in cur.fetchall()] == [
        {f"alert+pipeline_stopped:{c.name}" for c in first_round}
    ]
    conn.commit()
    push.fail = False
    # "all": the channel that failed is retried alone; the other gets no duplicate.
    retried = run_check(conn, channels, NOW + 2 * STEP, URL, delivery=mode)["sent"]
    assert retried == (1 if mode == "all" and fail else 0)
    assert len(email.messages) == (1 if email in recipients else 0)
    for i in range(1, 4):
        add_run(db, f"source-{i:02}", None, "succeeded", NOW + 2 * STEP)
    run_check(conn, channels, NOW + 3 * STEP, URL, delivery=mode)
    add_run(db, "other", None, "succeeded", NOW + 5 * STEP)
    run_check(conn, channels, NOW + 6 * STEP, URL, delivery=mode)
    for channel in (push, email):
        if channel in recipients:
            assert [m.kind for m in channel.messages] == ["alert", "recovery"]
            for message in channel.messages:
                assert all(f"source-{i:02}" in message.text for i in range(1, 4))
                assert message.text.count(URL) == 1
        else:
            assert not channel.messages


def test_retry_and_cap(db: str, conn: Any) -> None:
    prepare(db, conn, 30)
    push, email = Fake("slack", True), Fake("email", True)
    channels: list[Channel] = [push, email]
    assert run_check(conn, channels, NOW + STEP, delivery="first")["send_failed"] == 2
    push.fail = email.fail = False
    run_check(conn, channels, NOW + 2 * STEP, URL, delivery="first")
    (message,) = push.messages
    assert message.text.count("source-") == 25
    assert "source-25" in message.text and "source-26" not in message.text
    assert "and 5 more" in message.text and URL in message.text
    assert not email.messages


def test_settings() -> None:
    env = {"HEALTH_ALERT_EMAIL_TO": "test@example.test"}
    channels, mode = alert_settings(env)
    assert [c.name for c in channels] == ["email"] and mode == "first"
    env["HEALTH_SLACK_WEBHOOK_URL"] = HOOK
    assert [c.name for c in alert_settings(env)[0]] == ["slack", "email"]
    env.update(HEALTH_ALERT_CHANNELS="email, slack", HEALTH_ALERT_DELIVERY="all")
    channels, mode = alert_settings(env)
    assert [c.name for c in channels] == ["email", "slack"] and mode == "all"


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"HEALTH_ALERT_CHANNELS": "bad"},
        # Blank counts as unset (K-901 review): a blank webhook is no channel at all.
        {"HEALTH_ALERT_CHANNELS": " ", "HEALTH_SLACK_WEBHOOK_URL": "  "},
        {"HEALTH_ALERT_CHANNELS": "slack", "HEALTH_SLACK_WEBHOOK_URL": " "},
        # An outbox driver in production would count a send that never leaves the host.
        {"HEALTH_SLACK_WEBHOOK_URL": HOOK, "KESTREL_ENV": "production"},
        {
            "HEALTH_ALERT_EMAIL_TO": "test@example.test",
            "KESTREL_ENV": "production",
            "EMAIL_DRIVER": "outbox",
        },
        {"HEALTH_ALERT_DELIVERY": "bad", "HEALTH_SLACK_WEBHOOK_URL": HOOK},
    ],
)
def test_invalid(env: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        alert_settings(env)


def test_invalid_cli(
    db: str, conn: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    prepare(db, conn)
    monkeypatch.setenv("HEALTH_ALERT_CHANNELS", "slack")
    monkeypatch.delenv("HEALTH_SLACK_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("HEALTH_ALERT_DELIVERY", raising=False)
    monkeypatch.setenv(
        "KESTREL_INGEST_DATABASE_URL",
        f"postgres://kestrel_ingest:kestrel_ingest@{HOST}:5432/{db}",
    )
    assert cli.main() == 1
    first, *rest = capsys.readouterr().err.splitlines()
    assert "HEALTH_SLACK_WEBHOOK_URL" in first
    # The sources still behind are listed, so health.log shows what nobody was told.
    assert any("behind target or failing" in line for line in rest)
    assert health_row(conn, "source-01")[:2] == ("stale", 3)
    cur = conn.cursor()
    cur.execute("select notices from ingest.health_incidents")
    assert [r[0] for r in cur.fetchall()] == [{}] * 4


def test_slack(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SLACK_DRIVER", "outbox")
    monkeypatch.setattr(slack, "OUTBOX", [])
    SlackChannel(HOOK).send(Notice("alert", "Subject", "<!channel> <@U123>" + "x" * 5000, "key"))
    (message,) = slack.OUTBOX
    assert message.url == HOOK
    assert message.payload["mrkdwn"] is False and not message.payload["link_names"]
    assert "<@" not in message.payload["text"] and len(message.payload["text"]) <= 4000


def test_a_new_incident_after_a_grouped_alert_gets_one_message(db: str, conn: Any) -> None:
    prepare(db, conn)
    push, email = Fake("slack"), Fake("email")
    channels: list[Channel] = [push, email]
    run_check(conn, channels, NOW + STEP, URL, delivery="first")
    for i in range(1, 4):
        add_run(db, f"source-{i:02}", None, "succeeded", NOW + STEP)
    run_check(conn, channels, NOW + 2 * STEP, URL, delivery="first")
    add_run(db, "other", None, "succeeded", NOW + 4 * STEP)
    run_check(conn, channels, NOW + 5 * STEP, URL, delivery="first")
    for step in (8, 9):
        run_check(conn, channels, NOW + step * STEP, URL, delivery="first")
    assert [m.kind for m in push.messages] == ["alert", "recovery", "alert"]
    assert not email.messages
    assert push.messages[-1].subject == "Kestrel major outage: ingestion stopped"
    assert "source-01" not in push.messages[-1].subject + push.messages[-1].text
    assert push.messages[0].key != push.messages[-1].key


def test_a_retried_group_email_keeps_its_idempotency_key(db: str, conn: Any) -> None:
    prepare(db, conn)
    email = Fake("email", fail=True)
    keys: list[str] = []
    real_send = Fake.send

    def record(self: Fake, notice: Notice) -> None:
        keys.append(notice.key)
        real_send(self, notice)

    email.send = record.__get__(email)  # type: ignore[method-assign]
    run_check(conn, [email], NOW + STEP, URL, delivery="first")
    email.fail = False
    run_check(conn, [email], NOW + 2 * STEP, URL, delivery="first")
    assert len(keys) == 2 and keys[0] == keys[1]


def test_blank_settings_count_as_unset() -> None:
    env = {"HEALTH_SLACK_WEBHOOK_URL": "  ", "HEALTH_ALERT_EMAIL_TO": "test@example.test"}
    assert [c.name for c in alert_settings(env)[0]] == ["email"]
    env["HEALTH_ALERT_CHANNELS"] = " "
    assert [c.name for c in alert_settings(env)[0]] == ["email"]


def test_the_coverage_digest_never_gets_the_health_slack_webhook() -> None:
    from kestrel_ingest.health.notify import channels_from_env

    env = {"HEALTH_SLACK_WEBHOOK_URL": HOOK, "HEALTH_ALERT_EMAIL_TO": "test@example.test"}
    assert [c.name for c in channels_from_env(env)] == ["email"]


def test_production_needs_real_drivers() -> None:
    env = {
        "HEALTH_SLACK_WEBHOOK_URL": HOOK,
        "HEALTH_ALERT_EMAIL_TO": "test@example.test",
        "KESTREL_ENV": "production",
        "SLACK_DRIVER": "webhook",
        "EMAIL_DRIVER": "resend",
    }
    assert [c.name for c in alert_settings(env)[0]] == ["slack", "email"]


def test_a_long_discord_message_keeps_its_count_and_link() -> None:
    from kestrel_ingest.health.notify import DiscordChannel

    bodies: list[bytes] = []

    def post(url: str, headers: Mapping[str, str], body: bytes) -> tuple[int, bytes]:
        bodies.append(body)
        return 204, b""

    channel = DiscordChannel(HOOK, post=post)
    lines = [f"source-{i:02}: " + "x" * 120 for i in range(25)] + [
        "and 5 more",
        f"Health page: {URL}",
    ]
    channel.send(
        Notice("alert", "Kestrel ingestion: 30 sources need attention", "\n".join(lines), "k")
    )
    import json

    content = json.loads(bodies[0])["content"]
    assert len(content) <= 2000
    assert content.endswith(f"and 5 more\nHealth page: {URL}")
