# ruff: noqa: F811  (the K-08 and K-16 fixtures imported below are used as test arguments)
"""K-975 (decision 0872): a queued bill alert is not emailed or posted to Slack for a person who has
left the workspace, or, for a client guest, about a bill that is not on their own client's open
lists. No test reaches the network: email and Slack go to fake transports.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from kestrel_ingest import jobs
from kestrel_ingest.alerts import match, send, slack_send
from kestrel_ingest.pipeline.raw_store import LocalRawStore

from .test_k08_alerts import (  # noqa: F401  (pytest fixtures used by name)
    LATER,
    App,
    FakeResend,
    _all,
    _one,
    _status_change,
    admin,
    dispatcher,
    hb1710,
    resend,
)
from .test_k16_slack import (  # noqa: F401  (pytest fixtures used by name)
    FakeSlack,
    _slack_rows,
    connection,
    fake_slack,
    slack_rule,
)

TYPES = ["stage.changed"]


def _match(dispatcher: Any) -> None:
    jobs.run_pending(dispatcher, {"match_event": match.handle(dispatcher)})


def _email_rows(admin: Any) -> list[tuple[str, str]]:
    return [
        (r[0], r[1] or "")
        for r in _all(
            admin, "select status, last_error from app.deliveries where channel = 'email'"
        )
    ]


@pytest.mark.parametrize("change", ["none", "other client", "off the list", "archived", "left"])
def test_a_guests_queued_email_follows_their_clients_open_lists(
    conn: Any,
    store: LocalRawStore,
    admin: Any,
    dispatcher: Any,
    hb1710: str,
    resend: FakeResend,
    change: str,
) -> None:
    app = App(admin)
    owner = app.user("owner@resend.dev")
    ws = app.workspace(owner)
    nurses, ports = app.client(ws, "Nurses"), app.client(ws, "Ports")
    guest = app.user()
    app.member(guest, ws, "guest", nurses)
    wl = app.watchlist(ws, owner)
    item = app.item(ws, wl, hb1710, owner, client=nurses)
    app.rule(ws, guest, {"bills": [hb1710]}, TYPES)
    _status_change(conn, store)
    _match(dispatcher)
    assert _email_rows(admin) == [("pending", "")]

    sql = {
        "none": ("select %s::text", (ws,)),
        "other client": (
            "update app.memberships set client_id = %s where user_id = %s",
            (ports, guest),
        ),
        "off the list": ("delete from app.watchlist_items where id = %s", (item,)),
        "archived": ("update app.watchlists set archived_at = now() where id = %s", (wl,)),
        "left": ("delete from app.memberships where user_id = %s", (guest,)),
    }[change]
    admin.cursor().execute(*sql)
    sent = send.send_due(dispatcher, now=datetime.now(UTC) + LATER)
    if change == "none":
        assert sent == {"sent": 1}
        assert len(resend.requests) == 1
        return
    assert sent == {"suppressed": 1}
    assert resend.requests == []
    reason = "not a member" if change == "left" else "not on the client's lists"
    assert _email_rows(admin) == [("suppressed", reason)]


def test_a_member_turned_guest_gets_no_email_about_another_clients_bill(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str, resend: FakeResend
) -> None:
    app = App(admin)
    owner, sam = app.user("owner@resend.dev"), app.user("sam@resend.dev")
    ws = app.workspace(owner)
    app.member(sam, ws, "editor")
    nurses, ports = app.client(ws, "Nurses"), app.client(ws, "Ports")
    app.item(ws, app.watchlist(ws, owner), hb1710, owner, client=ports)
    for u in (owner, sam):
        app.rule(ws, u, {"bills": [hb1710]}, TYPES)
    _status_change(conn, store)
    _match(dispatcher)
    admin.cursor().execute(
        "update app.memberships set role = 'guest', client_id = %s where user_id = %s",
        (nurses, sam),
    )
    # The owner's own alert, for the same event, still goes out.
    assert send.send_due(dispatcher, now=datetime.now(UTC) + LATER) == {"sent": 1, "suppressed": 1}
    assert len(resend.requests) == 1


@pytest.mark.parametrize("change", ["left", "guest"])
def test_queued_slack_posts_stop_when_a_member_leaves_or_becomes_a_guest(
    conn: Any,
    store: LocalRawStore,
    admin: Any,
    dispatcher: Any,
    hb1710: str,
    fake_slack: FakeSlack,
    change: str,
) -> None:
    """Already so before K-975 (decision 0021); this proves it for a post that was queued first."""
    app = App(admin)
    owner, sam = app.user("owner@resend.dev"), app.user("sam@resend.dev")
    ws = app.workspace(owner)
    app.member(sam, ws, "editor")
    client = app.client(ws, "Nurses")
    app.item(ws, app.watchlist(ws, owner), hb1710, owner, client=client)
    slack_rule(admin, ws, sam, connection(admin, ws, owner), {"bills": [hb1710]}, TYPES)
    _status_change(conn, store)
    _match(dispatcher)
    assert [r[1] for r in _slack_rows(admin)] == ["pending"]
    if change == "left":
        admin.cursor().execute("delete from app.memberships where user_id = %s", (sam,))
    else:
        admin.cursor().execute(
            "update app.memberships set role = 'guest', client_id = %s where user_id = %s",
            (client, sam),
        )
    out = slack_send.send_due(dispatcher, now=datetime.now(UTC) + LATER)
    assert out == {"suppressed": 1}
    assert fake_slack.posts == []
    assert _one(admin, "select count(*) from app.deliveries where channel = 'slack'") == 1
