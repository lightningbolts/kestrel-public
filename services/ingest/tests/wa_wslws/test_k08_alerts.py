"""K-08 alerts (spec section 10, AGENTS.md section 6): delivery uniqueness, backfill silence,
idempotency, unsubscribe, retries, and a recorded Washington status change replayed end to end,
from snapshot through commit, event, match, and delivery, to Resend's API in test mode.

Each test runs in a scratch copy of the migrated database. The normalizer writes core as
kestrel_normalizer; the dispatcher runs as kestrel_ingest; the app rows a user would make in
the web app are written here as the superuser, as test fixtures. No test reaches the network:
the Resend call goes to a fake transport.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest import jobs
from kestrel_ingest.adapters.wa_wslws.parse import TZ
from kestrel_ingest.adapters.wa_wslws.replay import FixtureClient, ReplayAdapter
from kestrel_ingest.alerts import match, purge, send
from kestrel_ingest.alerts.__main__ import run_once
from kestrel_ingest.alerts.unsubscribe import make_token, read_token
from kestrel_ingest.identity import WA
from kestrel_ingest.notify import email
from kestrel_ingest.notify.slack import HttpResult
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.reference import ensure_wa
from kestrel_ingest.pipeline.runner import run_refs
from kestrel_ingest.pipeline.runs import RunKind, finish_run, start_run

from .conftest import FIXTURES, HOST

SECRET = "k08-test-secret-0123456789abcdef0123456789"
INBOX = "delivered@resend.dev"
LATER = timedelta(minutes=3)  # past the 2-minute merge window


def _connect(db: str, role: str) -> pg8000.dbapi.Connection:
    password = "kestrel" if role == "kestrel" else role
    return pg8000.dbapi.connect(host=HOST, database=db, user=role, password=password)


@pytest.fixture
def admin(scratch_db: str) -> Iterator[pg8000.dbapi.Connection]:
    c = _connect(scratch_db, "kestrel")
    c.autocommit = True
    try:
        yield c
    finally:
        c.close()


@pytest.fixture
def dispatcher(scratch_db: str) -> Iterator[pg8000.dbapi.Connection]:
    c = _connect(scratch_db, "kestrel_ingest")
    try:
        yield c
    finally:
        c.close()


class FakeResend:
    """Records each request. `fail` lists the status codes to answer before succeeding."""

    def __init__(self, fail: list[int] | None = None) -> None:
        self.requests: list[tuple[str, dict[str, str], dict[str, Any]]] = []
        self.fail = list(fail or [])

    def __call__(self, url: str, headers: dict[str, str], body: bytes) -> email.HttpResult:
        self.requests.append((url, headers, json.loads(body)))
        if self.fail:
            return email.HttpResult(self.fail.pop(0), b'{"message":"try later"}')
        return email.HttpResult(200, json.dumps({"id": f"re_{len(self.requests)}"}).encode())


@pytest.fixture
def resend(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeResend]:
    fake = FakeResend()
    monkeypatch.setenv("EMAIL_DRIVER", "resend")
    monkeypatch.setenv("RESEND_API_KEY", "re_test_not_a_real_key")
    monkeypatch.setenv("EMAIL_FROM", "Kestrel Alerts <alerts@example.test>")
    monkeypatch.setenv("APP_URL", "https://kestrel.example")
    monkeypatch.setenv("ALERT_UNSUBSCRIBE_SECRET", SECRET)
    monkeypatch.delenv("KESTREL_ENV", raising=False)
    email.set_transport(fake)
    try:
        yield fake
    finally:
        email.set_transport(None)


def _run(conn: Any, store: LocalRawStore, kind: RunKind, as_of: date, numbers: list[int]) -> int:
    client = FixtureClient(FIXTURES)
    client.as_of = as_of
    adapter = ReplayAdapter(client)
    run_id = start_run(conn, adapter.name, WA, kind)
    result = run_refs(
        conn, adapter, store, run_id, kind, [adapter.ref(n) for n in numbers], timezone=TZ
    )
    finish_run(conn, run_id, "succeeded", dict(result.counts), result.errors)
    assert result.errors == []
    return run_id


def _one(conn: Any, sql: str, params: tuple[Any, ...] = ()) -> Any:
    cur = conn.cursor()
    cur.execute(sql, params)
    row = cur.fetchone()
    if not conn.autocommit:
        conn.commit()
    return None if row is None else row[0]


def _all(conn: Any, sql: str, params: tuple[Any, ...] = ()) -> list[Any]:
    cur = conn.cursor()
    cur.execute(sql, params)
    return list(cur.fetchall())


def _bill(admin: Any, number: int) -> str:
    return str(_one(admin, "select id from core.bills where base_number = %s", (number,)))


class App:
    """App rows a user would create in the web app."""

    def __init__(self, admin: Any) -> None:
        self.admin = admin

    def user(self, email_address: str = INBOX) -> str:
        return str(
            _one(
                self.admin,
                "insert into app.users (auth_user_id, email, name)"
                " values (%s, %s, 'Pat Lobbyist')"
                " returning id",
                (f"user_{uuid.uuid4().hex[:8]}", email_address),
            )
        )

    def workspace(self, owner: str, role: str = "owner", client: str | None = None) -> str:
        slug = f"ws-{uuid.uuid4().hex[:8]}"
        ws = str(
            _one(
                self.admin,
                "insert into app.workspaces (slug, name, created_by)"
                " values (%s, 'Cascade Strategies', %s)"
                " returning id",
                (slug, owner),
            )
        )
        self.member(owner, ws, role, client)
        return ws

    def member(self, user: str, ws: str, role: str, client: str | None = None) -> None:
        self.admin.cursor().execute(
            "insert into app.memberships (user_id, workspace_id, role, client_id)"
            " values (%s, %s, %s, %s)",
            (user, ws, role, client),
        )

    def client(self, ws: str, name: str) -> str:
        return str(
            _one(
                self.admin,
                "insert into app.clients (workspace_id, name) values (%s, %s) returning id",
                (ws, name),
            )
        )

    def watchlist(self, ws: str, owner: str) -> str:
        return str(
            _one(
                self.admin,
                "insert into app.watchlists (workspace_id, name, created_by)"
                " values (%s, 'Session bills', %s)"
                " returning id",
                (ws, owner),
            )
        )

    def item(
        self,
        ws: str,
        watchlist: str,
        bill: str,
        owner: str,
        position: str = "support",
        priority: int = 1,
        client: str | None = None,
    ) -> str:
        """An item, and the bill's position held for the item's client (app.positions, K-88)."""
        item = str(
            _one(
                self.admin,
                "insert into app.watchlist_items (workspace_id, watchlist_id, bill_id,"
                " priority, client_id, added_by) values (%s, %s, %s, %s, %s, %s) returning id",
                (ws, watchlist, bill, priority, client, owner),
            )
        )
        self.position(ws, item, position, client, owner)
        return item

    def position(
        self,
        ws: str,
        item: str,
        grade: str,
        client: str | None,
        owner: str,
        reason: str | None = None,
    ) -> None:
        # A position is held per bill and client (decision 0143); `item` names the bill.
        self.admin.cursor().execute(
            "insert into app.positions (workspace_id, bill_id, client_id, grade, reason, tags,"
            " set_by) select %s, i.bill_id, %s, %s, %s, '{}', %s from app.watchlist_items i"
            " where i.id = %s",
            (ws, client, grade, reason, owner, item),
        )

    def rule(
        self,
        ws: str,
        user: str,
        scope: dict[str, Any],
        types: list[str],
        channel: str = "email",
        cadence: str = "instant",
        min_priority: int | None = None,
    ) -> str:
        return str(
            _one(
                self.admin,
                "insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel,"
                " cadence, min_priority) values (%s, %s, %s::jsonb, %s, %s, %s, %s) returning id",
                (ws, user, json.dumps(scope), types, channel, cadence, min_priority),
            )
        )


ALL_TYPES = [
    "action.added",
    "stage.changed",
    "version.added",
    "vote.recorded",
    "bill.introduced",
    "hearing.scheduled",
]


def _deliveries(admin: Any) -> list[tuple[Any, ...]]:
    cur = admin.cursor()
    cur.execute(
        "select d.user_id::text, k.type, d.channel, d.status, d.rule_id::text, d.attempts"
        " from app.deliveries d join core.event_keys k on k.id = d.event_id order by d.id"
    )
    return [tuple(r) for r in cur.fetchall()]


@pytest.fixture
def hb1710(conn: Any, store: LocalRawStore, admin: Any) -> str:
    """HB 1710 loaded by a backfill as of 2026-02-11, with no events yet."""
    ensure_wa(conn, "2025-2026")
    _run(conn, store, "backfill", date(2026, 2, 11), [1710])
    return _bill(admin, 1710)


def _status_change(conn: Any, store: LocalRawStore) -> int:
    """The recorded third reading in the House on 2026-02-12, as a live replay."""
    return _run(conn, store, "replay", date(2026, 2, 12), [1710])


def test_events_queue_match_jobs_in_the_commit(
    conn: Any, store: LocalRawStore, admin: Any, hb1710: str
) -> None:
    assert _one(admin, "select count(*) from ingest.jobs where kind = 'match_event'") == 0
    _status_change(conn, store)
    events = _one(admin, "select count(*) from core.bill_events")
    assert events == 7
    assert _one(admin, "select count(*) from ingest.jobs where kind = 'match_event'") == events
    # Each new event also queues its cache purge (decision 0036).
    assert _one(admin, "select count(*) from ingest.jobs where kind = 'purge_cache'") == events
    assert (
        _one(
            admin,
            "select count(*) from ingest.jobs j join core.bill_events e"
            " on e.event_id = (j.payload->>'event_id')::bigint where j.kind = 'match_event'",
        )
        == events
    )


def test_delivery_uniqueness(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str
) -> None:
    """One event matched by three rules for one user gives one delivery per channel."""
    app = App(admin)
    user = app.user()
    ws = app.workspace(user)
    wl = app.watchlist(ws, user)
    app.item(ws, wl, hb1710, user)
    instant = app.rule(ws, user, {"bills": [hb1710]}, ["stage.changed"])
    daily = app.rule(ws, user, {"watchlists": [wl]}, ["stage.changed"], cadence="daily")
    hourly = app.rule(ws, user, {"jurisdictions": ["wa"]}, ["stage.changed"], cadence="hourly")
    bell = app.rule(ws, user, {"jurisdictions": [WA]}, ["stage.changed"], channel="in_app")
    _status_change(conn, store)
    jobs.run_pending(dispatcher, {"match_event": match.handle(dispatcher)})
    got = _deliveries(admin)
    assert sorted((t, ch, st) for _, t, ch, st, _, _ in got) == [
        ("stage.changed", "email", "pending"),
        ("stage.changed", "in_app", "sent"),
    ]
    # The email delivery names the fastest cadence's rule.
    assert [r for _, _, ch, _, r, _ in got if ch == "email"] == [instant]
    # And app.delivery_rules names every rule that matched each delivery (K-716, decision 0696).
    named = _all(
        admin,
        "select d.channel, dr.rule_id::text from app.delivery_rules dr"
        " join app.deliveries d on d.id = dr.delivery_id"
        " where dr.workspace_id = d.workspace_id and dr.user_id = d.user_id",
    )
    assert sorted((ch, str(r)) for ch, r in named) == sorted(
        [("email", instant), ("email", daily), ("email", hourly), ("in_app", bell)]
    )
    # Matching the event again adds no delivery and no rule rows.
    for (event_id,) in _all(admin, "select event_id from core.bill_events"):
        assert match.match_event(dispatcher, event_id) == 0
    assert _one(admin, "select count(*) from app.delivery_rules") == 4


def test_same_event_twice_gives_no_second_delivery(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str, resend: FakeResend
) -> None:
    app = App(admin)
    user = app.user()
    ws = app.workspace(user)
    app.rule(ws, user, {"bills": [hb1710]}, ALL_TYPES)
    _status_change(conn, store)
    jobs.run_pending(dispatcher, {"match_event": match.handle(dispatcher)})
    first = _deliveries(admin)
    assert len(first) == 7
    event_ids = [r[0] for r in _all(admin, "select event_id from core.bill_events")]
    for event_id in event_ids:
        assert match.match_event(dispatcher, event_id) == 0
    assert _deliveries(admin) == first
    # Sent once, then matched and sent again: still one email.
    send.send_due(dispatcher, now=datetime.now(UTC) + LATER)
    for event_id in event_ids:
        match.match_event(dispatcher, event_id)
    assert send.send_due(dispatcher, now=datetime.now(UTC) + LATER) == {}
    assert len(resend.requests) == 1
    # The same payload again writes no event, so no job and no delivery.
    _status_change(conn, store)
    assert _one(admin, "select count(*) from ingest.jobs where kind = 'match_event'") == 7


def test_backfill_writes_no_deliveries(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, resend: FakeResend
) -> None:
    ensure_wa(conn, "2025-2026")
    app = App(admin)
    user = app.user()
    ws = app.workspace(user)
    app.rule(ws, user, {"jurisdictions": ["wa"]}, ALL_TYPES)
    app.rule(ws, user, {"jurisdictions": ["wa"]}, ALL_TYPES, channel="in_app")
    _run(conn, store, "backfill", date(2026, 2, 12), [1710, 5998])
    assert run_once(dispatcher) == {}
    assert _one(admin, "select count(*) from app.deliveries") == 0
    # Even an event that a backfill run did write (it should not) gets no delivery (rule 5).
    run_id = _one(
        admin,
        "insert into ingest.runs (adapter, kind, code_version) values ('test', 'backfill', 'x')"
        " returning id",
    )
    event_id = _one(
        admin,
        "select core.record_event(%s, 'stage.changed', 'x>y', '2026-02-12', '{}'::jsonb, %s)",
        (_bill(admin, 1710), run_id),
    )
    assert match.match_event(dispatcher, event_id) == 0
    assert _one(admin, "select count(*) from app.deliveries") == 0
    assert resend.requests == []


def test_scope_guest_and_priority(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str
) -> None:
    app = App(admin)
    owner = app.user("owner@resend.dev")
    ws = app.workspace(owner)
    acme = app.client(ws, "Acme")
    other = app.client(ws, "Other Co")
    wl = app.watchlist(ws, owner)
    app.item(ws, wl, hb1710, owner, priority=2, client=other)
    acme_guest = app.user("acme@resend.dev")
    app.member(acme_guest, ws, "guest", acme)
    other_guest = app.user("other@resend.dev")
    app.member(other_guest, ws, "guest", other)
    outsider = app.user("outsider@resend.dev")
    app.workspace(outsider)
    picky = app.user("picky@resend.dev")
    app.member(picky, ws, "viewer")
    for u in (acme_guest, other_guest, owner):
        app.rule(ws, u, {"jurisdictions": ["wa"]}, ["stage.changed"])
    app.rule(ws, picky, {"watchlists": [wl]}, ["stage.changed"], min_priority=1)
    # A rule in a workspace the user has left matches nothing.
    app.rule(ws, outsider, {"bills": [hb1710]}, ["stage.changed"])
    # A saved filter is not defined by the spec yet: it matches nothing.
    app.rule(ws, owner, {"filter": {"subjects": ["labor"]}}, ["stage.changed"], channel="in_app")
    _status_change(conn, store)
    jobs.run_pending(dispatcher, {"match_event": match.handle(dispatcher)})
    users = sorted(u for u, *_ in _deliveries(admin))
    assert users == sorted([other_guest, owner])


def test_topic_filter_matches_by_words_and_state(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str
) -> None:
    """A topic alert (K-634, decision 0653) matches a bill on no list by the words of its title,
    within the states it names, and its query's syntax: quoted phrases, `or`, and `-`."""
    app = App(admin)
    title = str(_one(admin, "select title from core.bills where id = %s", (hb1710,)))
    word = max((w.strip(".,;:()").lower() for w in title.split()), key=len)
    user_of: dict[str, str] = {}
    ws_owner = app.user("topics@resend.dev")
    ws = app.workspace(ws_owner)

    def member(name: str, scope: dict[str, Any]) -> None:
        u = app.user(f"{name}@resend.dev")
        app.member(u, ws, "editor")
        app.rule(ws, u, scope, ["stage.changed"], channel="in_app")
        user_of[u] = name

    member("word", {"filter": {"q": word, "said": f"Bills about {word}"}})
    member("word_in_wa", {"filter": {"q": word, "jurisdictions": ["wa"]}})
    member("either", {"filter": {"q": f"zzqxnothing or {word}"}})
    member("state_only", {"filter": {"jurisdictions": ["WA"]}})
    member("other_state", {"filter": {"q": word, "jurisdictions": ["id"]}})
    member("other_word", {"filter": {"q": "zzqxnothing"}})
    member("excluded", {"filter": {"q": f"{word} -{word}"}})
    member("stop_words", {"filter": {"q": "the and of"}})
    member("empty", {"filter": {"q": "  ", "said": "anything"}})
    # Text is searched only when asked; this bill has no text indexed, so text adds nothing.
    member("text_only_word", {"filter": {"q": "zzqxnothing", "text": True}})
    _status_change(conn, store)
    jobs.run_pending(dispatcher, {"match_event": match.handle(dispatcher)})
    got = sorted({user_of[u] for u, *_ in _deliveries(admin) if u in user_of})
    assert got == ["either", "state_only", "word", "word_in_wa"]


def test_topic_filter_searches_the_newest_text_only_when_asked() -> None:
    """The text half of the query: it runs against core.bill_text_search by bill id, only for a
    rule with `text`, and only on the bill's newest version (unit-level, through topic_hits)."""

    def rule(rid: str, f: dict[str, Any]) -> match.Rule:
        return match.Rule(rid, "w1", "u1", {"filter": f}, None, "in_app", "instant", "editor", None)

    with_text = rule("r1", {"q": "salmon", "text": True})
    plain = rule("r2", {"q": "salmon"})
    elsewhere = rule("r3", {"q": "salmon", "jurisdictions": ["id"]})
    calls: list[tuple[Any, ...]] = []

    class Cur:
        def execute(self, sql: str, params: tuple[Any, ...]) -> None:
            calls.append(params)
            assert "s.latest" in sql and "s.bill_id = %s" in sql

        def fetchall(self) -> list[Any]:
            return [("salmon", True)]

    wa = ("ocd-jurisdiction/country:us/state:wa/government", "wa")
    hits = match.topic_hits(Cur(), "b1", wa, [with_text, plain, elsewhere])
    assert hits == frozenset({"r1"})
    assert len(calls) == 1  # one statement for every topic rule
    assert calls[0][0] == ["salmon", "salmon"] and calls[0][1] == [False, True]


def test_replayed_status_change_reaches_resend_test_mode(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str, resend: FakeResend
) -> None:
    """The K-08 Done-when path, with a fake HTTP transport in place of Resend."""
    app = App(admin)
    user = app.user()
    ws = app.workspace(user)
    client = app.client(ws, "Washington Nurses")
    wl = app.watchlist(ws, user)
    app.item(ws, wl, hb1710, user, position="support", client=client)
    rule = app.rule(ws, user, {"watchlists": [wl]}, ["stage.changed", "vote.recorded"])
    _status_change(conn, store)

    # Within the merge window the deliveries wait; after it, one message goes out.
    assert run_once(dispatcher) == {"match_done": 7}
    assert resend.requests == []
    assert send.send_due(dispatcher, now=datetime.now(UTC) + LATER) == {"sent": 1}

    (url, headers, body) = resend.requests[0]
    assert url == "https://api.resend.com/emails"
    assert headers["Authorization"] == "Bearer re_test_not_a_real_key"
    assert headers["Idempotency-Key"].startswith("kestrel-alert-")
    assert body["to"] == [INBOX]
    assert (
        body["subject"] == "HB 1710: Passed origin chamber (was passed committee) and 1 more update"
    )
    text = body["text"]
    assert "HB 1710: " in text and "Washington State Legislature" in text
    assert "3rd Reading & Final Passage, 57 Aye to 39 Nay" in text  # Aye and Nay, rule 9
    assert "House of Representatives · acted Feb 12, 2026 · detected " in text
    assert "Your position: Support for Washington Nurses" in text
    assert "https://kestrel.example/w/" in text and f"/bills/{hb1710}" in text
    # The footer links the reader's alert history in that workspace (K-716).
    assert "All your alerts and the settings that sent them: https://kestrel.example/w/" in text
    assert "/alerts\n" in text and "All your alerts</a>" in body["html"]
    token = text.split("https://kestrel.example/unsubscribe/")[1].split()[0]
    assert read_token(token, SECRET.encode()) == (rule, user)
    assert body["headers"] == {
        "List-Unsubscribe": f"<https://kestrel.example/api/unsubscribe/{token}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }
    assert "<a href=" in body["html"] and "&lt;" not in body["subject"]
    assert [s for _, _, _, s, _, _ in _deliveries(admin)] == ["sent", "sent"]
    assert _one(admin, "select count(distinct message_id) from app.deliveries") == 1


def test_graded_positions_in_alert_text(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str, resend: FakeResend
) -> None:
    """K-88 (decision 0141): the alert names each graded position with its client, and a client
    guest's alert names only their own client's position, never the workspace's own or another
    client's."""
    app = App(admin)
    owner = app.user("owner@resend.dev")
    ws = app.workspace(owner)
    nurses = app.client(ws, "Washington Nurses")
    hospitals = app.client(ws, "Hospital Association")
    wl = app.watchlist(ws, owner)
    item = app.item(ws, wl, hb1710, owner, position="oppose_unless_amended", client=nurses)
    app.position(ws, item, "support", hospitals, owner)
    app.position(ws, item, "neutral", None, owner)
    guest = app.user("nurses@resend.dev")
    app.member(guest, ws, "guest", nurses)
    for u in (owner, guest):
        app.rule(ws, u, {"watchlists": [wl]}, ["stage.changed"])
    _status_change(conn, store)
    jobs.run_pending(dispatcher, {"match_event": match.handle(dispatcher)})
    assert send.send_due(dispatcher, now=datetime.now(UTC) + LATER) == {"sent": 2}

    texts = {body["to"][0]: body["text"] for _, _, body in resend.requests}
    assert (
        "Your position: Neutral; Support for Hospital Association;"
        " Oppose unless amended for Washington Nurses\n"
    ) in texts["owner@resend.dev"]
    guest_text = texts["nurses@resend.dev"]
    assert "Your position: Oppose unless amended for Washington Nurses\n" in guest_text
    assert "Hospital Association" not in guest_text and "Neutral" not in guest_text


def test_unsubscribe_token_and_paused_rule(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str, resend: FakeResend
) -> None:
    key = SECRET.encode()
    token = make_token("rule-1", "user-1", key)
    assert read_token(token, key) == ("rule-1", "user-1")
    assert read_token(token, b"another-secret-0123456789abcdef0123") is None
    body, sig = token.split(".")
    assert read_token(make_token("rule-2", "user-1", key).split(".")[0] + "." + sig, key) is None
    assert read_token("garbage", key) is None

    app = App(admin)
    user = app.user()
    ws = app.workspace(user)
    off = app.rule(ws, user, {"bills": [hb1710]}, ["stage.changed"])
    on = app.rule(ws, user, {"bills": [hb1710]}, ["vote.recorded"])
    _status_change(conn, store)
    jobs.run_pending(dispatcher, {"match_event": match.handle(dispatcher)})
    # The reader follows the link for the first rule (the web app pauses it as that user).
    admin.cursor().execute("update app.alert_rules set paused_at = now() where id = %s", (off,))
    assert send.send_due(dispatcher, now=datetime.now(UTC) + LATER) == {
        "suppressed": 1,
        "sent": 1,
    }
    statuses = {r: s for _, _, _, s, r, _ in _deliveries(admin)}
    assert statuses == {off: "suppressed", on: "sent"}
    # Later events for the paused rule are not matched at all.
    cur = admin.cursor()
    cur.execute("select event_id from core.bill_events where type = 'stage.changed'")
    assert match.match_event(dispatcher, cur.fetchone()[0]) == 0


def test_retry_with_backoff_then_failed(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str, resend: FakeResend
) -> None:
    app = App(admin)
    user = app.user()
    ws = app.workspace(user)
    app.rule(ws, user, {"bills": [hb1710]}, ["stage.changed"])
    _status_change(conn, store)
    jobs.run_pending(dispatcher, {"match_event": match.handle(dispatcher)})

    # Two failures, then success: three requests with one idempotency key.
    resend.fail = [500, 429]
    assert send.send_due(dispatcher, now=datetime.now(UTC) + LATER) == {"retry": 1}
    wait = _one(admin, "select extract(epoch from next_attempt_at - now()) from app.deliveries")
    assert 50 < float(wait) <= 60  # 1 minute after the first failure
    assert send.send_due(dispatcher, now=datetime.now(UTC) + timedelta(seconds=30)) == {}
    assert send.send_due(dispatcher, now=datetime.now(UTC) + timedelta(seconds=65)) == {"retry": 1}
    wait = _one(admin, "select extract(epoch from next_attempt_at - now()) from app.deliveries")
    assert 110 < float(wait) <= 120  # then 2 minutes
    assert send.send_due(dispatcher, now=datetime.now(UTC) + timedelta(seconds=90)) == {}
    assert send.send_due(dispatcher, now=datetime.now(UTC) + timedelta(seconds=125)) == {"sent": 1}
    assert len(resend.requests) == 3
    assert len({h["Idempotency-Key"] for _, h, _ in resend.requests}) == 1
    status, attempts = _all(admin, "select status, attempts from app.deliveries")[0]
    assert (status, attempts) == ("sent", 3)
    now = datetime.now(UTC)

    # Six failures mark the delivery failed, with the last error kept for the settings page.
    other = app.user("second@resend.dev")
    app.member(other, ws, "viewer")
    app.rule(ws, other, {"bills": [hb1710]}, ["vote.recorded"])
    cur = admin.cursor()
    cur.execute("select event_id from core.bill_events where type = 'vote.recorded'")
    match.match_event(dispatcher, cur.fetchone()[0])
    resend.fail = [503] * 6
    outcomes = []
    for _ in range(7):
        now += timedelta(minutes=40)
        outcomes.append(send.send_due(dispatcher, now=now))
    assert outcomes == [{"retry": 1}] * 5 + [{"failed": 1}, {}]
    status, attempts, error = _all(
        admin,
        "select status, attempts, last_error from app.deliveries where user_id = %s",
        (other,),
    )[0]
    assert (status, attempts) == ("failed", 6) and "503" in error


def test_test_mode_refuses_real_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeResend()
    monkeypatch.setenv("EMAIL_DRIVER", "resend")
    monkeypatch.setenv("RESEND_API_KEY", "re_test_not_a_real_key")
    monkeypatch.setenv("EMAIL_FROM", "alerts@example.test")
    monkeypatch.delenv("KESTREL_ENV", raising=False)
    email.set_transport(fake)
    try:
        with pytest.raises(email.EmailError) as err:
            email.send_email("someone@example.com", "s", "t", idempotency_key="k")
        assert err.value.permanent and fake.requests == []
        assert email.send_email(INBOX, "s", "t", idempotency_key="k") == "re_1"
    finally:
        email.set_transport(None)
    # The default driver sends nothing at all.
    monkeypatch.setenv("EMAIL_DRIVER", "outbox")
    email.OUTBOX.clear()
    assert email.send_email("someone@example.com", "s", "t", idempotency_key="k2").startswith(
        "outbox-"
    )
    assert [m.to for m in email.OUTBOX] == ["someone@example.com"]


def test_a_vote_whose_counts_do_not_add_up_holds_its_alerts(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str, resend: FakeResend
) -> None:
    """Spec section 15: a flagged vote holds its alerts until a person checks it. The other
    events on the bill still go out."""
    from kestrel_ingest.alerts import holds

    app = App(admin)
    user = app.user()
    ws = app.workspace(user)
    wl = app.watchlist(ws, user)
    app.item(ws, wl, hb1710, user)
    app.rule(ws, user, {"watchlists": [wl]}, ["stage.changed", "vote.recorded"])
    app.rule(ws, user, {"watchlists": [wl]}, ["vote.recorded"], channel="in_app")
    _status_change(conn, store)
    # Flag the replayed roll call as the normalizer would for casts that miss the counts.
    vote = str(_one(admin, "select id from core.votes where bill_id = %s", (hb1710,)))
    admin.cursor().execute("update core.votes set counts_match = false where id = %s", (vote,))
    assert holds.held_votes(conn)[0][0] == uuid.UUID(vote)

    run_once(dispatcher)
    later = datetime.now(UTC) + LATER
    assert send.send_due(dispatcher, now=later) == {"sent": 1}
    assert "vote" not in resend.requests[0][2]["subject"].lower()
    assert sorted((t, ch, st) for _, t, ch, st, _, _ in _deliveries(admin)) == [
        ("stage.changed", "email", "sent"),
        ("vote.recorded", "email", "pending"),
        ("vote.recorded", "in_app", "pending"),
    ]
    # Still held on the next passes.
    assert holds.release_in_app(dispatcher) == 0
    assert send.send_due(dispatcher, now=later + LATER) == {}

    # A person checks the counts: the vote's alerts go out.
    assert holds.check(conn, vote, "Pat Reviewer")
    assert not holds.check(conn, vote, "Pat Reviewer")  # a second check changes nothing
    assert holds.held_votes(conn) == []
    assert run_once(dispatcher) == {"in_app_released": 1}
    assert send.send_due(dispatcher, now=later + LATER) == {"sent": 1}
    assert [st for _, _, _, st, _, _ in _deliveries(admin)] == ["sent", "sent", "sent"]
    assert _one(admin, "select checked_by from core.votes where id = %s", (vote,)) == (
        "Pat Reviewer"
    )


def test_a_corrected_total_releases_the_hold_with_the_corrected_counts(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str, resend: FakeResend
) -> None:
    """A source corrects the reported totals of a held vote. The alert goes out with the totals
    as stored now, not the ones in the event first announced."""
    app = App(admin)
    user = app.user()
    ws = app.workspace(user)
    wl = app.watchlist(ws, user)
    app.item(ws, wl, hb1710, user)
    app.rule(ws, user, {"watchlists": [wl]}, ["vote.recorded"])
    _status_change(conn, store)
    vote = str(_one(admin, "select id from core.votes where bill_id = %s", (hb1710,)))
    admin.cursor().execute("update core.votes set counts_match = false where id = %s", (vote,))
    run_once(dispatcher)
    later = datetime.now(UTC) + LATER
    assert send.send_due(dispatcher, now=later) == {}

    # The normalizer stores the corrected totals, and the casts now add up.
    admin.cursor().execute(
        'update core.votes set reported_counts = \'{"aye": 71, "nay": 27}\','
        " counts_match = true where id = %s",
        (vote,),
    )
    assert send.send_due(dispatcher, now=later + LATER) == {"sent": 1}
    body = json.dumps(resend.requests[-1][2])
    assert "71 Aye to 27 Nay" in body


def test_counts_that_add_up_never_hold() -> None:
    from kestrel_ingest.alerts import holds

    sql = holds.held("k")
    assert "counts_match is false" in sql and "checked_at is null" in sql
    assert "k.type = 'vote.recorded'" in sql


def test_a_member_removed_while_an_alert_is_held_gets_no_email(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str, resend: FakeResend
) -> None:
    """A held alert can wait days. Membership is checked again when it is sent, so a member
    removed meanwhile does not get the workspace's positions or client names."""
    from kestrel_ingest.alerts import holds

    app = App(admin)
    user = app.user()
    ws = app.workspace(user)
    wl = app.watchlist(ws, user)
    app.item(ws, wl, hb1710, user)
    app.rule(ws, user, {"watchlists": [wl]}, ["vote.recorded"])
    _status_change(conn, store)
    vote = str(_one(admin, "select id from core.votes where bill_id = %s", (hb1710,)))
    admin.cursor().execute("update core.votes set counts_match = false where id = %s", (vote,))
    run_once(dispatcher)
    later = datetime.now(UTC) + LATER
    assert send.send_due(dispatcher, now=later) == {}

    admin.cursor().execute(
        "delete from app.memberships where user_id = %s and workspace_id = %s", (user, ws)
    )
    admin.commit()
    assert holds.check(conn, vote, "Pat Reviewer")
    assert send.send_due(dispatcher, now=later + LATER) == {"suppressed": 1}
    assert resend.requests == []
    assert _one(admin, "select last_error from app.deliveries where channel = 'email'") == (
        "not a member"
    )


def test_a_later_copy_without_casts_keeps_the_hold(
    conn: Any, store: LocalRawStore, admin: Any, hb1710: str
) -> None:
    """A fetch whose roll call has totals but no casts has nothing to compare. It keeps the
    vote's last check instead of releasing its held alerts (decision 0025)."""
    from kestrel_ingest.alerts import holds
    from kestrel_ingest.pipeline.commit import write_vote
    from kestrel_ingest.snapshot import VoteSnap

    _status_change(conn, store)
    cur = admin.cursor()
    cur.execute(
        "select id, source_key, chamber_id, voted_on, motion, motion_kind, threshold,"
        " reported_counts, session_id, last_run_id from core.votes where bill_id = %s",
        (hb1710,),
    )
    vote, key, chamber, on, motion, kind, threshold, counts, session, run = cur.fetchone()
    cur.execute("update core.votes set counts_match = false where id = %s", (vote,))
    admin.commit()
    bare = VoteSnap(
        source_key=key,
        chamber_id=chamber,
        voted_on=on,
        motion=motion,
        motion_kind=kind,
        threshold=threshold,
        reported_counts=counts if isinstance(counts, dict) else json.loads(counts),
    )
    write_vote(conn.cursor(), bare, hb1710, session, {}, None, run)
    conn.commit()
    assert _one(admin, "select counts_match from core.votes where id = %s", (vote,)) is False
    assert [str(v[0]) for v in holds.held_votes(conn)] == [str(vote)]


# Cache purge (technical spec section 17, Caching; decision 0036).


def _rows(conn: Any, sql: str) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql)
    return [tuple(r) for r in cur.fetchall()]


PURGE_SECRET = "p" * 40


class FakeWeb:
    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.calls: list[tuple[str, dict[str, str], bytes]] = []

    def __call__(self, url: str, headers: dict[str, str], body: bytes) -> HttpResult:
        self.calls.append((url, headers, body))
        return HttpResult(self.status, b'{"ok":true}')


@pytest.fixture
def web(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeWeb]:
    fake = FakeWeb()
    monkeypatch.setenv("APP_URL", "https://kestrel.test/")
    monkeypatch.setenv("CACHE_PURGE_SECRET", PURGE_SECRET)
    purge.set_transport(fake)
    try:
        yield fake
    finally:
        purge.set_transport(None)


def test_purge_sends_new_events_in_one_signed_request(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str, web: FakeWeb
) -> None:
    _status_change(conn, store)
    ids = sorted(int(r[0]) for r in _rows(admin, "select event_id from core.bill_events"))
    counts = purge.run(dispatcher)
    assert counts == {"done": len(ids), "sent": len(ids)}
    [(url, headers, body)] = web.calls
    assert url == "https://kestrel.test/api/cache/purge"
    assert json.loads(body) == {"events": ids}
    t = headers["Kestrel-Signature"].split(",")[0].removeprefix("t=")
    assert headers["Kestrel-Signature"] == purge.signature(body, PURGE_SECRET.encode(), int(t))
    assert (
        _one(
            admin,
            "select count(*) from ingest.jobs where kind = 'purge_cache' and status <> 'done'",
        )
        == 0
    )
    # Nothing left: the next pass sends nothing.
    assert purge.run(dispatcher) == {}
    assert len(web.calls) == 1


def test_purge_retries_when_the_web_app_fails(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str, web: FakeWeb
) -> None:
    _status_change(conn, store)
    web.status = 503
    counts = purge.run(dispatcher)
    assert counts == {"pending": 7}
    assert _rows(
        admin,
        "select distinct status, attempts, last_error like 'HTTP 503%' from ingest.jobs"
        " where kind = 'purge_cache'",
    ) == [("pending", 1, True)]


def test_purge_without_settings_sends_nothing_and_expires_old_jobs(
    conn: Any,
    store: LocalRawStore,
    admin: Any,
    dispatcher: Any,
    hb1710: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("CACHE_PURGE_SECRET", raising=False)
    _status_change(conn, store)
    assert purge.run(dispatcher) == {}
    assert (
        _one(
            admin,
            "select count(*) from ingest.jobs where kind = 'purge_cache' and status = 'pending'",
        )
        == 7
    )
    admin.cursor().execute(
        "update ingest.jobs set created_at = now() - interval '11 minutes'"
        " where kind = 'purge_cache'"
    )
    assert purge.run(dispatcher) == {"expired": 7}
    assert (
        _one(
            admin,
            "select count(*) from ingest.jobs where kind = 'purge_cache' and status = 'pending'",
        )
        == 0
    )


def test_matcher_claims_new_jobs_during_first_idle_second(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str
) -> None:
    elapsed = 0.0
    picked_up = []

    def match_pass() -> dict[str, int]:
        counts = run_once(dispatcher, "match")
        if counts:
            picked_up.append(elapsed)
        return counts

    def sleep(seconds: float) -> None:
        nonlocal elapsed
        if not elapsed:
            _status_change(conn, store)
        elapsed += seconds

    jobs.poll(match_pass, duration=3, clock=lambda: elapsed, sleep=sleep)
    assert len(picked_up) == 1 and 0 < picked_up[0] <= 2
    assert (
        _one(admin, "select count(*) from ingest.jobs where kind='match_event' and status='done'")
        == 7
    )
