# ruff: noqa: F811  (fixtures imported from K-08 and K-16 are used by name)
"""K-997: bill alert links in email and Slack carry the event id, and a grouped message uses
the newest event in its group. Followed-rule and organization links are untouched."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from kestrel_ingest import jobs
from kestrel_ingest.alerts import match, send, slack_send
from kestrel_ingest.notify import slack

from .test_k08_alerts import (  # noqa: F401
    LATER,
    SECRET,
    App,
    _one,
    _status_change,
    admin,
    dispatcher,
    hb1710,
    resend,
)
from .test_k16_slack import (  # noqa: F401
    KEY,
    TEST_HOOK,
    FakeSlack,
    connection,
    slack_rule,
)


@pytest.fixture
def fake_slack(monkeypatch: pytest.MonkeyPatch):
    fake = FakeSlack()
    monkeypatch.setenv("SLACK_DRIVER", "webhook")
    monkeypatch.setenv("SLACK_TEST_WEBHOOK_URLS", TEST_HOOK)
    monkeypatch.setenv("SLACK_WEBHOOK_KEY", KEY)
    monkeypatch.setenv("APP_URL", "https://kestrel.example")
    monkeypatch.setenv("ALERT_UNSUBSCRIBE_SECRET", SECRET)
    monkeypatch.delenv("KESTREL_ENV", raising=False)
    slack.set_transport(fake)
    try:
        yield fake
    finally:
        slack.set_transport(None)


def _slug(admin: Any, ws: str) -> str:
    return str(_one(admin, "select slug from app.workspaces where id = %s", (ws,)))


def _bill_url(slug: str, bill: str, event_id: Any) -> str:
    return f"https://kestrel.example/w/{slug}/bills/{bill}?event={event_id}"


def _newest_event(admin: Any, types: list[str]) -> str:
    return str(
        _one(
            admin,
            "select event_id from core.bill_events where type = any(%s)"
            " order by detected_at desc, event_id desc limit 1",
            (types,),
        )
    )


def test_one_event_email_and_slack_carry_the_event_link(
    conn: Any,
    store: Any,
    admin: Any,
    dispatcher: Any,
    hb1710: str,
    resend: Any,
    fake_slack: FakeSlack,
) -> None:
    app = App(admin)
    user = app.user("k997-one@resend.dev")
    ws = app.workspace(user)
    hook = connection(admin, ws, user)
    app.rule(ws, user, {"bills": [hb1710]}, ["vote.recorded"])
    slack_rule(admin, ws, user, hook, {"bills": [hb1710]}, ["vote.recorded"])
    _status_change(conn, store)
    jobs.run_pending(dispatcher, {"match_event": match.handle(dispatcher)})
    event_id = _newest_event(admin, ["vote.recorded"])
    url = _bill_url(_slug(admin, ws), hb1710, event_id)

    assert send.send_due(dispatcher, now=datetime.now(UTC) + LATER) == {"sent": 1}
    assert url in resend.requests[0][2]["text"]
    assert url in resend.requests[0][2]["html"]
    assert slack_send.send_due(dispatcher, now=datetime.now(UTC) + LATER) == {"sent": 1}
    assert url in fake_slack.posts[0][1]["blocks"][0]["text"]["text"]


def test_grouped_email_and_slack_use_the_newest_event(
    conn: Any,
    store: Any,
    admin: Any,
    dispatcher: Any,
    hb1710: str,
    resend: Any,
    fake_slack: FakeSlack,
) -> None:
    app = App(admin)
    user = app.user("k997-group@resend.dev")
    ws = app.workspace(user)
    hook = connection(admin, ws, user)
    types = ["stage.changed", "vote.recorded"]
    app.rule(ws, user, {"bills": [hb1710]}, types)
    slack_rule(admin, ws, user, hook, {"bills": [hb1710]}, types)
    _status_change(conn, store)
    jobs.run_pending(dispatcher, {"match_event": match.handle(dispatcher)})
    cur = admin.cursor()
    cur.execute(
        "select event_id from core.bill_events where type = any(%s) order by event_id",
        (types,),
    )
    rows = [str(r[0]) for r in cur.fetchall()]
    assert len(rows) >= 2
    newest = _newest_event(admin, types)
    older = next(r for r in rows if r != newest)
    url = _bill_url(_slug(admin, ws), hb1710, newest)

    assert send.send_due(dispatcher, now=datetime.now(UTC) + LATER) == {"sent": 1}
    body = resend.requests[0][2]
    assert url in body["text"]
    assert url in body["html"]
    assert f"event={older}" not in body["text"]
    assert slack_send.send_due(dispatcher, now=datetime.now(UTC) + LATER) == {"sent": 1}
    head = fake_slack.posts[0][1]["blocks"][0]["text"]["text"]
    assert url in head
    assert f"event={older}" not in head
