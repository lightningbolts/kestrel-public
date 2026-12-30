# ruff: noqa: F811  (the K-08 fixtures imported below are used as test arguments)
"""K-16 Slack alerts (spec section 10; decision 0021): delivery uniqueness for the Slack channel,
one post per channel and bill, the test-mode guard, retries, and the workspace boundary.

Each test runs in a scratch copy of the migrated database, with the recorded HB 1710 status
change from K-08. No test reaches Slack: the webhook driver's HTTP call goes to a fake
transport, and the default driver posts nothing at all.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from kestrel_ingest import jobs
from kestrel_ingest.alerts import match, slack_send
from kestrel_ingest.alerts.__main__ import run_once
from kestrel_ingest.notify import slack
from kestrel_ingest.pipeline.raw_store import LocalRawStore

from .test_k08_alerts import (  # noqa: F401  (pytest fixtures used by name)
    ALL_TYPES,
    LATER,
    SECRET,
    App,
    _all,
    _one,
    _status_change,
    admin,
    dispatcher,
    hb1710,
)

KEY = "k16-test-webhook-key-0123456789abcdef"
TEST_HOOK = "https://hooks.slack.com/services/T000TEST/B000TEST/testtesttesttesttest"
REAL_HOOK = "https://hooks.slack.com/services/T111REAL/B111REAL/realrealrealrealreal"


class FakeSlack:
    """Records each post. `fail` lists the status codes to answer before succeeding."""

    def __init__(self) -> None:
        self.posts: list[tuple[str, dict[str, Any]]] = []
        self.fail: list[int] = []

    def __call__(self, url: str, headers: dict[str, str], body: bytes) -> slack.HttpResult:
        self.posts.append((url, json.loads(body)))
        if self.fail:
            return slack.HttpResult(self.fail.pop(0), b"internal_error")
        return slack.HttpResult(200, b"ok")


@pytest.fixture
def fake_slack(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeSlack]:
    fake = FakeSlack()
    monkeypatch.setenv("SLACK_DRIVER", "webhook")
    monkeypatch.setenv("SLACK_TEST_WEBHOOK_URLS", TEST_HOOK)
    monkeypatch.setenv("SLACK_WEBHOOK_KEY", KEY)
    monkeypatch.setenv("APP_URL", "https://kestrel.example")
    monkeypatch.setenv("ALERT_UNSUBSCRIBE_SECRET", SECRET)
    monkeypatch.setenv("EMAIL_DRIVER", "outbox")
    monkeypatch.delenv("KESTREL_ENV", raising=False)
    slack.set_transport(fake)
    try:
        yield fake
    finally:
        slack.set_transport(None)


def person(app: App) -> str:
    return app.user(f"{uuid.uuid4().hex[:10]}@example.test")


def connection(admin: Any, ws: str, user: str, url: str = TEST_HOOK) -> str:
    return str(
        _one(
            admin,
            "insert into app.slack_connections (workspace_id, channel_name,"
            " webhook_url_encrypted, added_by) values (%s, '#leg-alerts',"
            " pgp_sym_encrypt(%s, %s), %s) returning id",
            (ws, url, KEY, user),
        )
    )


def slack_rule(
    admin: Any, ws: str, user: str, conn_id: str, scope: dict[str, Any], types: list[str]
) -> str:
    return str(
        _one(
            admin,
            "insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel,"
            " slack_connection_id, cadence) values (%s, %s, %s::jsonb, %s, 'slack', %s,"
            " 'instant') returning id",
            (ws, user, json.dumps(scope), types, conn_id),
        )
    )


def _slack_rows(admin: Any) -> list[tuple[str, str, str]]:
    return [
        (str(r[0]), r[1], r[2] or "")
        for r in _all(
            admin,
            "select user_id, status, last_error from app.deliveries where channel = 'slack'"
            " order by id",
        )
    ]


def _match(dispatcher: Any) -> None:
    jobs.run_pending(dispatcher, {"match_event": match.handle(dispatcher)})


def test_slack_delivery_uniqueness_and_one_post_per_bill(
    conn: Any,
    store: LocalRawStore,
    admin: Any,
    dispatcher: Any,
    hb1710: str,
    fake_slack: FakeSlack,
) -> None:
    app = App(admin)
    pat, sam = person(app), person(app)
    ws = app.workspace(pat)
    app.member(sam, ws, "editor")
    wl = app.watchlist(ws, pat)
    app.item(ws, wl, hb1710, pat, position="oppose")
    hook = connection(admin, ws, pat)
    # Three rules for Pat on one channel, one for Sam: one delivery per user per event.
    slack_rule(admin, ws, pat, hook, {"bills": [hb1710]}, ALL_TYPES)
    slack_rule(admin, ws, pat, hook, {"watchlists": [wl]}, ALL_TYPES)
    slack_rule(admin, ws, pat, hook, {"jurisdictions": ["wa"]}, ["stage.changed"])
    slack_rule(admin, ws, sam, hook, {"bills": [hb1710]}, ["stage.changed"])
    _status_change(conn, store)
    _match(dispatcher)
    rows = _slack_rows(admin)
    events = _one(admin, "select count(*) from core.bill_events")
    assert sum(1 for u, _, _ in rows if u == pat) == events
    assert sum(1 for u, _, _ in rows if u == sam) == 1
    # Inside the merge window nothing leaves.
    assert slack_send.send_due(dispatcher) == {}
    assert fake_slack.posts == []
    # After it, every delivery for the channel and bill goes out in one post.
    counts = slack_send.send_due(dispatcher, now=datetime.now(UTC) + LATER)
    assert counts == {"sent": 1}
    assert len(fake_slack.posts) == 1
    url, payload = fake_slack.posts[0]
    assert url == TEST_HOOK
    text = json.dumps(payload)
    assert "HB 1710" in text
    assert "Oppose" in text
    assert "Washington" in text
    assert {s for _, s, _ in _slack_rows(admin)} == {"sent"}
    # The stage change appears once though two users' deliveries carry it.
    body = payload["blocks"][1]["text"]["text"]
    assert len(body.splitlines()) == events
    # Matched again and sent again: nothing new.
    for (event_id,) in _all(admin, "select event_id from core.bill_events"):
        assert match.match_event(dispatcher, event_id) == 0
    assert slack_send.send_due(dispatcher, now=datetime.now(UTC) + LATER) == {}
    assert len(fake_slack.posts) == 1


def test_run_once_posts_through_the_dispatcher(
    conn: Any,
    store: LocalRawStore,
    admin: Any,
    dispatcher: Any,
    hb1710: str,
    fake_slack: FakeSlack,
) -> None:
    app = App(admin)
    pat = person(app)
    ws = app.workspace(pat)
    slack_rule(admin, ws, pat, connection(admin, ws, pat), {"bills": [hb1710]}, ["stage.changed"])
    _status_change(conn, store)
    counts = run_once(dispatcher)
    assert counts.get("match_done", 0) >= 1
    assert "slack_sent" not in counts  # still inside the merge window
    assert _slack_rows(admin) == [(pat, "pending", "")]


def test_test_mode_refuses_a_real_channel(
    conn: Any,
    store: LocalRawStore,
    admin: Any,
    dispatcher: Any,
    hb1710: str,
    fake_slack: FakeSlack,
) -> None:
    app = App(admin)
    pat = person(app)
    ws = app.workspace(pat)
    hook = connection(admin, ws, pat, REAL_HOOK)
    slack_rule(admin, ws, pat, hook, {"bills": [hb1710]}, ["stage.changed"])
    _status_change(conn, store)
    _match(dispatcher)
    assert slack_send.send_due(dispatcher, now=datetime.now(UTC) + LATER) == {"failed": 1}
    assert fake_slack.posts == []
    [(_, status, error)] = _slack_rows(admin)
    assert status == "failed"
    assert "SLACK_TEST_WEBHOOK_URLS" in error


def test_default_driver_posts_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeSlack()
    slack.set_transport(fake)
    monkeypatch.delenv("SLACK_DRIVER", raising=False)
    monkeypatch.setenv("KESTREL_ENV", "production")
    try:
        before = len(slack.OUTBOX)
        slack.post_message(REAL_HOOK, {"text": "HB 1710"})
        assert fake.posts == []
        assert len(slack.OUTBOX) == before + 1
    finally:
        slack.set_transport(None)


def test_only_slack_webhook_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SLACK_DRIVER", "webhook")
    monkeypatch.setenv("KESTREL_ENV", "production")
    fake = FakeSlack()
    slack.set_transport(fake)
    try:
        for url in [
            "http://hooks.slack.com/services/T/B/x",
            "https://hooks.slack.com.evil.example/services/T/B/x",
            "https://user:pw@hooks.slack.com/services/T/B/x",
            "https://hooks.slack.com:8443/services/T/B/x",
            "https://hooks.slack.com/workflows/T/B/x",
            "https://example.com/services/T/B/x",
        ]:
            assert not slack.is_webhook_url(url)
            with pytest.raises(slack.SlackError) as err:
                slack.post_message(url, {"text": "x"})
            assert err.value.permanent
        assert fake.posts == []
        assert slack.is_webhook_url(REAL_HOOK)
    finally:
        slack.set_transport(None)


def test_retry_then_sent(
    conn: Any,
    store: LocalRawStore,
    admin: Any,
    dispatcher: Any,
    hb1710: str,
    fake_slack: FakeSlack,
) -> None:
    app = App(admin)
    pat = person(app)
    ws = app.workspace(pat)
    slack_rule(admin, ws, pat, connection(admin, ws, pat), {"bills": [hb1710]}, ["stage.changed"])
    _status_change(conn, store)
    _match(dispatcher)
    fake_slack.fail = [500, 429]
    now = datetime.now(UTC) + LATER
    assert slack_send.send_due(dispatcher, now=now) == {"retry": 1}
    assert _one(admin, "select attempts from app.deliveries where channel = 'slack'") == 1
    # Not due again until the 1-minute backoff passes.
    assert slack_send.send_due(dispatcher) == {}
    later = datetime.now(UTC) + LATER + LATER
    assert slack_send.send_due(dispatcher, now=later) == {"retry": 1}
    assert slack_send.send_due(dispatcher, now=later + LATER) == {"sent": 1}
    assert len(fake_slack.posts) == 3
    assert _slack_rows(admin) == [(pat, "sent", "")]
    # A 404 (the webhook was removed) is permanent.
    assert slack.SlackError("x", permanent=True).permanent


def test_workspace_boundary_guest_disabled_and_foreign_connection(
    conn: Any,
    store: LocalRawStore,
    admin: Any,
    dispatcher: Any,
    hb1710: str,
    fake_slack: FakeSlack,
) -> None:
    app = App(admin)
    pat, guest, other = person(app), person(app), person(app)
    ws = app.workspace(pat)
    acme = app.client(ws, "Acme Timber")
    app.member(guest, ws, "guest", acme)
    wl = app.watchlist(ws, pat)
    app.item(ws, wl, hb1710, pat, client=acme)
    hook = connection(admin, ws, pat)
    # A client guest's Slack rule matches nothing.
    slack_rule(admin, ws, guest, hook, {"bills": [hb1710]}, ["stage.changed"])
    # A rule in another workspace that names this workspace's connection is suppressed.
    other_ws = app.workspace(other)
    slack_rule(admin, other_ws, other, hook, {"jurisdictions": ["wa"]}, ["stage.changed"])
    # A disabled connection is suppressed.
    off = connection(admin, ws, pat)
    admin.cursor().execute(
        "update app.slack_connections set disabled_at = now() where id = %s", (off,)
    )
    pat_rule = slack_rule(admin, ws, pat, off, {"bills": [hb1710]}, ["stage.changed"])
    _status_change(conn, store)
    _match(dispatcher)
    rows = _slack_rows(admin)
    assert guest not in {u for u, _, _ in rows}
    assert slack_send.send_due(dispatcher, now=datetime.now(UTC) + LATER) == {"suppressed": 2}
    assert fake_slack.posts == []
    got = {u: (s, e) for u, s, e in _slack_rows(admin)}
    assert got[other] == ("suppressed", "Slack connection in another workspace")
    assert got[pat] == ("suppressed", "Slack connection disabled")
    assert pat_rule


def test_message_escapes_slack_control_characters() -> None:
    assert slack_send.mrkdwn_escape("<!channel> & <b>") == "&lt;!channel&gt; &amp; &lt;b&gt;"
    payload = slack_send.build_payload(
        identifier="HB 1710",
        title="Concerning <tags> & things",
        legislature="Washington State Legislature",
        abbr="wa",
        timezone="America/Los_Angeles",
        events=[],
        positions=[("support", None)],
        workspace_name="Cascade",
        bill_url=f"https://kestrel.example/w/x/bills/{uuid.uuid4()}",
    )
    head = payload["blocks"][0]["text"]["text"]
    assert "&lt;tags&gt; &amp; things" in head
    assert "<tags>" not in json.dumps(payload["blocks"])
