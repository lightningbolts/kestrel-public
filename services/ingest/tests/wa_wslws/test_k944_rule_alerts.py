# ruff: noqa: F811  (the K-08 fixtures imported below are used as test arguments)
"""K-944 alerts on followed rules and organizations (decision 0845): each event once, one
delivery per user and channel, nothing from a backfill, the workspace and client guest
boundaries, the date boundary of "closes in 1 day", and the instant and daily senders against
the fake email provider. No live source and no real message."""

from __future__ import annotations

import json
import urllib.error
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from kestrel_ingest import follow_events
from kestrel_ingest.alerts import rule_match, rule_send
from kestrel_ingest.lobbying import store as pdc_store
from kestrel_ingest.notify import email, slack
from kestrel_ingest.pipeline.reference import ensure_wa
from kestrel_ingest.pipeline.runs import start_run

from .test_k08_alerts import (  # noqa: F401 (admin, dispatcher, resend are fixtures)
    App,
    FakeResend,
    _all,
    _one,
    admin,
    dispatcher,
    resend,
)
from .test_k16_slack import TEST_HOOK, FakeSlack, connection, fake_slack  # noqa: F401

WA = "ocd-jurisdiction/country:us/state:wa/government"
TZ = ZoneInfo("America/Los_Angeles")
ALL = [
    "rule.filed",
    "rule.comment_open",
    "rule.closes_7",
    "rule.closes_1",
    "rule.hearing",
    "rule.adopted",
    "rule.effective",
    "rule.withdrawn",
]
DOC = "27-01-010"
KEY = f"{WA}|{DOC}"


def today() -> date:
    return datetime.now(TZ).date()


class Rules:
    """A rulemaking with one proposed filing, written as the rules loader would."""

    def __init__(self, admin: Any, conn: Any, kind: str = "live", closes: date | None = None):
        ensure_wa(conn, "2027-2028")
        conn.commit()
        self.admin, self.conn = admin, conn
        self.run = start_run(conn, "wa-wsr", WA, kind)
        self.agency = str(
            _one(
                admin,
                "insert into core.agencies (jurisdiction_id, name, normalized_name)"
                " values (%s, 'Ecology, Department of', 'department of ecology') returning id",
                (WA,),
            )
        )
        self.rulemaking = str(
            _one(
                admin,
                "insert into core.rulemakings (jurisdiction_id, key, agency_id, title, stage)"
                " values (%s, %s, %s, 'Water rights', 'proposed') returning id",
                (WA, DOC, self.agency),
            )
        )
        self.closes = closes or today() + timedelta(days=30)
        self.filing = self.add(DOC, "proposed", comments_close_on=self.closes)

    def add(self, number: str, kind: str, **dates: date) -> str:
        columns = "".join(f", {name}" for name in dates)
        values = "".join(", %s" for _ in dates)
        return str(
            _one(
                self.admin,
                "insert into core.rule_filings (jurisdiction_id, document_number, kind,"
                " source_kind, agency_id, rulemaking_id, title, source_url, source_key,"
                f" content_hash{columns}) values (%s, %s, %s, 'x', %s, %s, 'Water rights',"
                f" 'https://example.test/f', %s, 'h'{values}) returning id",
                (WA, number, kind, self.agency, self.rulemaking, f"wa-wsr:{number}",
                 *dates.values()),
            )
        )  # fmt: skip

    def event(
        self,
        type_: str = "filing.published",
        filing: str | None = None,
        number: str = DOC,
        key: str = "published",
        **payload: Any,
    ) -> Any:
        return _one(
            self.conn,
            "select core.record_rule_event(%s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s)",
            (WA, type_, number, key, today(), json.dumps({"number": number, **payload}),
             self.run, filing or self.filing, self.rulemaking),
        )  # fmt: skip


def follow(admin: Any, ws: str, by: str, kind: str = "rulemaking", target: str = KEY) -> None:
    admin.cursor().execute(
        "insert into app.rule_follows (workspace_id, kind, target, added_by, added_at)"
        " values (%s, %s, %s, %s, now() - interval '1 day') on conflict do nothing",
        (ws, kind, target, by),
    )


def rule(
    admin: Any,
    ws: str,
    user: str,
    kind: str = "rulemaking",
    target: str = KEY,
    channel: str = "in_app",
    cadence: str = "instant",
    types: list[str] | None = None,
    connection: str | None = None,
) -> str:
    return str(
        _one(
            admin,
            "insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel,"
            " cadence, slack_connection_id) values (%s, %s, %s::jsonb, %s, %s, %s, %s)"
            " returning id",
            (ws, user, json.dumps({"rule_kind": kind, "rule_target": target}), types or ALL,
             channel, cadence, connection),
        )
    )  # fmt: skip


def paid(admin: Any, ws: str, plan: str = "firm") -> str:
    admin.cursor().execute("update app.workspaces set plan = %s where id = %s", (plan, ws))
    return ws


def member(admin: Any, plan: str = "firm") -> tuple[App, str, str]:
    app = App(admin)
    user = app.user()
    return app, user, paid(admin, app.workspace(user), plan)


def deliveries(admin: Any) -> list[tuple[str, str, str, str]]:
    return [
        (str(u), ch, detail, status)
        for u, ch, detail, status in _all(
            admin,
            "select user_id, channel, detail, status from app.rule_deliveries order by id",
        )
    ]


def test_a_filing_alerts_once_per_event_and_a_repeat_writes_nothing(
    conn: Any, admin: Any, dispatcher: Any
) -> None:
    app, user, ws = member(admin)
    rules = Rules(admin, conn)
    follow(admin, ws, user)
    rule(admin, ws, user)
    assert rules.event() is not None
    assert rules.event() is None  # the loader's repeat
    assert rule_match.match_pending(dispatcher) == 1
    assert rule_match.match_pending(dispatcher) == 0
    [(_, channel, detail, status)] = deliveries(admin)
    assert (channel, status) == ("in_app", "sent")
    assert detail.startswith("Filed: proposed rule, Ecology, Department of. Comment period open")
    rules.event(
        "hearing.scheduled", key="2027", held_on="2037-02-01", starts_at="09:30:00", place="Lacey"
    )
    assert rule_match.match_pending(dispatcher) == 1
    assert deliveries(admin)[-1][2] == "Rule hearing Feb 1, 2037 at 9:30 AM, Lacey"


def test_adopted_effective_and_withdrawn(conn: Any, admin: Any, dispatcher: Any) -> None:
    app, user, ws = member(admin)
    rules = Rules(admin, conn)
    follow(admin, ws, user)
    rule(admin, ws, user)
    final = rules.add("27-05-001", "final", effective_on=today())
    rules.event(filing=final, number="27-05-001")
    assert rule_match.match_pending(dispatcher) == 1
    assert "Adopted, takes effect" in deliveries(admin)[-1][2]
    assert follow_events.record_due(conn) == 1
    assert follow_events.record_due(conn) == 0
    assert rule_match.match_pending(dispatcher) == 1
    assert deliveries(admin)[-1][2].startswith("Takes effect ")
    gone = rules.add("27-06-001", "withdrawal")
    rules.event(filing=gone, number="27-06-001")
    assert rule_match.match_pending(dispatcher) == 1
    assert deliveries(admin)[-1][2].endswith("Withdrawn")


def test_closes_reminders_turn_at_midnight_in_washington(conn: Any, admin: Any) -> None:
    Rules(admin, conn, closes=date(2027, 1, 10))

    def at(*when: int) -> list[str]:
        follow_events.record_due(conn, datetime(*when, tzinfo=UTC))
        return [r[0] for r in _all(admin, "select type from core.follow_events order by id")]

    assert at(2027, 1, 3, 7, 30) == []  # Jan 2, 11:30 PM Pacific: eight days out
    assert at(2027, 1, 3, 8, 30) == ["rule.closes_7"]
    assert at(2027, 1, 9, 7, 30) == ["rule.closes_7"]  # still Jan 8 in Washington
    assert at(2027, 1, 9, 8, 30) == ["rule.closes_7", "rule.closes_1"]
    assert at(2027, 1, 9, 20, 0) == ["rule.closes_7", "rule.closes_1"]  # once


def test_two_matching_rules_give_one_delivery_per_channel(
    conn: Any, admin: Any, dispatcher: Any
) -> None:
    app, user, ws = member(admin)
    rules = Rules(admin, conn)
    for kind, target in (("rulemaking", KEY), ("agency", rules.agency)):
        follow(admin, ws, user, kind, target)
        rule(admin, ws, user, kind, target)
        rule(admin, ws, user, kind, target, channel="email")
    rules.event()
    assert rule_match.match_pending(dispatcher) == 2
    assert sorted(ch for _, ch, _, _ in deliveries(admin)) == ["email", "in_app"]


def test_a_chapter_follow_matches_a_section_in_it(conn: Any, admin: Any, dispatcher: Any) -> None:
    app, user, ws = member(admin)
    rules = Rules(admin, conn)
    admin.cursor().execute(
        "insert into core.rule_codes (code, jurisdiction_id, name, short, source, time_zone,"
        " home_url) values ('wac', %s, 'Washington Administrative Code', 'WAC', 'wa-wac',"
        " 'America/Los_Angeles', 'https://example.test')",
        (WA,),
    )
    admin.cursor().execute(
        "insert into core.rule_filing_sections (filing_id, code, cite, action)"
        " values (%s, 'wac', 'WAC 173-167-040', 'amends')",
        (rules.filing,),
    )
    follow(admin, ws, user, "chapter", "wac|WAC 173-167")
    rule(admin, ws, user, "chapter", "wac|WAC 173-167")
    rules.event()
    assert rule_match.match_pending(dispatcher) == 1
    assert rule_match.chapter_of("40 CFR 60.1") == "40 CFR part 60"


def test_backfill_runs_write_no_event_and_no_delivery(
    conn: Any, admin: Any, dispatcher: Any
) -> None:
    app, user, ws = member(admin)
    rules = Rules(admin, conn, kind="backfill")
    follow(admin, ws, user)
    rule(admin, ws, user)
    rules.event()  # even if a loader wrote one, its run is a backfill
    assert rule_match.match_pending(dispatcher) == 0
    cur = conn.cursor()
    follow_events.record_org_filing(
        cur, WA, org_id=None, filer_keys=["pdc-1"], dedupe_key="k", filer="F", client="C",
        period_start=date(2027, 1, 1), url=None, run_id=rules.run,
    )  # fmt: skip
    conn.commit()
    assert _one(admin, "select count(*) from core.follow_events") == 0


def test_only_the_following_workspace_and_only_after_the_follow(
    conn: Any, admin: Any, dispatcher: Any
) -> None:
    app, user, ws = member(admin)
    other = app.user("other@resend.dev")
    theirs = paid(admin, app.workspace(other))
    late = app.user("late@resend.dev")
    late_ws = paid(admin, app.workspace(late))
    rules = Rules(admin, conn)
    follow(admin, ws, user)
    rule(admin, ws, user)
    rule(admin, theirs, other)  # a rule, but this workspace follows nothing
    rules.event()
    admin.cursor().execute(
        "insert into app.rule_follows (workspace_id, kind, target, added_by, added_at)"
        " values (%s, 'rulemaking', %s, %s, now() + interval '1 minute')",
        (late_ws, KEY, late),
    )
    rule(admin, late_ws, late)
    assert rule_match.match_pending(dispatcher) == 1
    assert [d[0] for d in deliveries(admin)] == [user]


def test_a_client_guest_hears_only_of_their_own_clients_rulemakings(
    conn: Any, admin: Any, dispatcher: Any
) -> None:
    app, owner, ws = member(admin)
    mine, theirs = app.client(ws, "Mine"), app.client(ws, "Theirs")
    guest = app.user("guest@resend.dev")
    app.member(guest, ws, "guest", mine)
    rules = Rules(admin, conn)
    follow(admin, ws, owner)
    rule(admin, ws, guest)
    listed = app.watchlist(ws, owner)

    def list_it(client: str) -> None:
        admin.cursor().execute(
            "insert into app.watchlist_rules (workspace_id, watchlist_id, target, client_id,"
            " added_by, added_at) values (%s, %s, %s, %s, %s, now() - interval '1 day')"
            " on conflict (watchlist_id, target) do update set client_id = excluded.client_id",
            (ws, listed, KEY, client, owner),
        )

    list_it(theirs)
    rules.event()
    assert rule_match.match_pending(dispatcher) == 0
    list_it(mine)
    rules.event("hearing.scheduled", key="h", held_on="2037-02-01")
    assert rule_match.match_pending(dispatcher) == 1
    assert [d[0] for d in deliveries(admin)] == [guest]


def test_instant_email_and_slack_go_once_and_the_free_plan_gets_neither(
    conn: Any, admin: Any, dispatcher: Any, resend: FakeResend, monkeypatch: Any
) -> None:
    app, user, ws = member(admin)
    free = app.user("free@resend.dev")
    free_ws = app.workspace(free)
    rules = Rules(admin, conn)
    for who, space in ((user, ws), (free, free_ws)):
        follow(admin, space, who)
        rule(admin, space, who, channel="email")
    rules.event()
    assert rule_match.match_pending(dispatcher) == 1
    later = datetime.now(UTC) + timedelta(minutes=1)
    assert rule_send.send_due(dispatcher, now=later) == {"sent": 1}
    assert rule_send.send_due(dispatcher, now=later) == {}
    [(_, _, body)] = resend.requests
    assert body["subject"].startswith(f"WSR {DOC}: Water rights")
    assert "/rules/filings/" in body["text"] and "/unsubscribe/" in body["text"]


def test_an_unfollow_stops_a_queued_email(
    conn: Any, admin: Any, dispatcher: Any, resend: FakeResend
) -> None:
    app, user, ws = member(admin)
    rules = Rules(admin, conn)
    follow(admin, ws, user)
    rule(admin, ws, user, channel="email")
    rules.event()
    rule_match.match_pending(dispatcher)
    admin.cursor().execute("delete from app.rule_follows")
    later = datetime.now(UTC) + timedelta(minutes=1)
    assert rule_send.send_due(dispatcher, now=later) == {"suppressed": 1}
    assert resend.requests == []


def test_the_daily_digest_waits_for_seven_and_sends_one_message(
    conn: Any, admin: Any, dispatcher: Any, resend: FakeResend
) -> None:
    app, user, ws = member(admin)
    rules = Rules(admin, conn)
    follow(admin, ws, user)
    rule(admin, ws, user, channel="email", cadence="daily")
    rules.event()
    rules.event("hearing.scheduled", key="h", held_on="2037-02-01")
    assert rule_match.match_pending(dispatcher) == 2
    assert rule_send.send_due(dispatcher, now=datetime.now(UTC)) == {}
    after = rule_match.next_digest(datetime.now(UTC)) + timedelta(minutes=1)
    assert rule_send.send_due(dispatcher, now=after) == {"sent": 1}
    [(_, _, body)] = resend.requests
    assert "Filed: proposed rule" in body["text"] and "Rule hearing" in body["text"]


def test_an_organizations_new_filing_and_newly_named_bill_alert_once(
    conn: Any, admin: Any, dispatcher: Any
) -> None:
    app, user, ws = member(admin)
    ensure_wa(conn, "2027-2028")
    conn.commit()
    org = str(
        _one(
            admin,
            "insert into core.orgs (name, normalized_name)"
            " values ('Acme Power', 'acme power') returning id",
        )
    )
    follow(admin, ws, user, "org", org)
    rule(admin, ws, user, "org", org, types=["org.filing", "org.bill"])
    run = start_run(conn, "wa-pdc", WA, "live")
    cur = conn.cursor()
    for _ in range(2):
        follow_events.record_org_filing(
            cur, WA, org_id=org, filer_keys=["pdc-9"], dedupe_key="pdc:9:2027-01-01",
            filer="Jane Firm", client="Acme Power", period_start=date(2027, 1, 1), url=None,
            run_id=run,
        )  # fmt: skip
    bill = "00000000-0000-0000-0000-000000000001"
    for period in (date(2027, 1, 1), date(2027, 2, 1)):
        follow_events.record_org_bill(cur, WA, org, bill, period, run)
    conn.commit()
    assert rule_match.match_pending(dispatcher) == 2
    details = sorted(d[2] for d in deliveries(admin))
    assert details[0] == (
        "New lobbying filing by Jane Firm for Acme Power, period starting Jan 1, 2027"
    )
    assert details[1] == "Newly named bill: not available"
    assert pdc_store.link_bills(cur, run)["bill_links"] == 0


# Outside review ----------------------------------------------------------------------------------


def later() -> datetime:
    return datetime.now(UTC) + timedelta(minutes=1)


def queued(admin: Any, conn: Any, dispatcher: Any, **kwargs: Any) -> tuple[str, str, Rules, str]:
    """(user, workspace, rules, rule id) with one filing matched and waiting to be sent."""
    _, user, ws = member(admin)
    rules = Rules(admin, conn)
    follow(admin, ws, user)
    made = rule(admin, ws, user, **{"channel": "email", **kwargs})
    rules.event()
    assert rule_match.match_pending(dispatcher) == 1
    return user, ws, rules, made


@pytest.mark.parametrize(
    "change",
    [
        # What the web app writes when the member turns the whole alert off.
        "update app.alert_rules set paused_at = now()",
        # ... when they deselect the channel.
        "update app.alert_rules set event_types = '{}', paused_at = now()",
        "update app.alert_rules set event_types = '{}'",
        # ... when they deselect the event kind that was queued.
        "update app.alert_rules set event_types = '{rule.hearing}'",
        "delete from app.rule_follows",
        "delete from app.memberships",
    ],
)
def test_a_change_of_mind_stops_a_queued_email(
    change: str, conn: Any, admin: Any, dispatcher: Any, resend: FakeResend
) -> None:
    queued(admin, conn, dispatcher, cadence="daily")
    admin.cursor().execute(change)
    assert rule_send.send_due(dispatcher, now=later() + timedelta(days=1)) == {"suppressed": 1}
    assert resend.requests == []


def test_a_member_turned_client_guest_gets_no_queued_organization_email(
    conn: Any, admin: Any, dispatcher: Any, resend: FakeResend
) -> None:
    app, user, ws = member(admin)
    rules = Rules(admin, conn)
    follow(admin, ws, user, "agency", rules.agency)
    rule(admin, ws, user, "agency", rules.agency, channel="email")
    rules.event()
    assert rule_match.match_pending(dispatcher) == 1
    mine = app.client(ws, "Mine")
    admin.cursor().execute(
        "update app.memberships set role = 'guest', client_id = %s where user_id = %s", (mine, user)
    )
    assert rule_send.send_due(dispatcher, now=later()) == {"suppressed": 1}
    assert resend.requests == []


def _down(url: str, headers: dict[str, str], body: bytes) -> Any:
    raise urllib.error.URLError(TimeoutError("timed out"))


def _slow(url: str, headers: dict[str, str], body: bytes) -> Any:
    raise TimeoutError("The read operation timed out")


@pytest.mark.parametrize("transport", [_down, _slow])
def test_the_shared_transports_report_a_network_failure_as_retryable(
    transport: Any, resend: FakeResend, fake_slack: FakeSlack, monkeypatch: Any
) -> None:
    monkeypatch.setenv("EMAIL_DRIVER", "resend")
    email.set_transport(transport)
    slack.set_transport(transport)
    with pytest.raises(email.EmailError) as mail:
        email.send_email("delivered@resend.dev", "s", "t", idempotency_key="k")
    with pytest.raises(slack.SlackError) as post:
        slack.post_message(TEST_HOOK, {})
    assert not mail.value.permanent and not post.value.permanent
    assert "testtest" not in str(post.value)


def test_a_network_failure_counts_an_attempt_and_retries(
    conn: Any, admin: Any, dispatcher: Any, resend: FakeResend
) -> None:
    queued(admin, conn, dispatcher)
    email.set_transport(_slow)
    assert rule_send.send_due(dispatcher, now=later()) == {"retry": 1}
    assert _one(admin, "select attempts from app.rule_deliveries") == 1


def _long_digest(admin: Any, conn: Any, dispatcher: Any, fake: FakeSlack) -> int:
    app, user, ws = member(admin)
    rules = Rules(admin, conn)
    follow(admin, ws, user)
    hook = connection(admin, ws, user)
    rule(admin, ws, user, channel="slack", cadence="daily", connection=hook)
    for i in range(30):
        rules.event(
            "hearing.scheduled",
            key=f"h{i}",
            held_on="2037-02-01",
            place=f"Room {i:02d} " + "x" * 150,
        )
    assert rule_match.match_pending(dispatcher) == 30
    return 30


def _posted(fake: FakeSlack) -> str:
    return "\n".join(body["blocks"][0]["text"]["text"] for _, body in fake.posts)


def test_a_long_slack_digest_is_split_and_nothing_is_cut(
    conn: Any, admin: Any, dispatcher: Any, fake_slack: FakeSlack
) -> None:
    count = _long_digest(admin, conn, dispatcher, fake_slack)
    assert rule_send.send_due(dispatcher, now=later() + timedelta(days=1)) == {"sent": 1}
    assert len(fake_slack.posts) > 1
    assert all(len(b["blocks"][0]["text"]["text"]) <= 2900 for _, b in fake_slack.posts)
    assert all(f"Room {i:02d} " + "x" * 150 in _posted(fake_slack) for i in range(count))
    assert _one(admin, "select count(*) from app.rule_deliveries where status = 'sent'") == count


def test_a_failed_slack_batch_stays_pending_and_only_it_is_posted_again(
    conn: Any, admin: Any, dispatcher: Any, fake_slack: FakeSlack
) -> None:
    count = _long_digest(admin, conn, dispatcher, fake_slack)
    send = slack._transport

    def second_fails(url: str, headers: dict[str, str], body: bytes) -> slack.HttpResult:
        if fake_slack.posts:
            return slack.HttpResult(500, b"later")
        return send(url, headers, body)

    slack.set_transport(second_fails)
    assert rule_send.send_due(dispatcher, now=later() + timedelta(days=1)) == {"retry": 1}
    first = _posted(fake_slack)
    sent = _one(admin, "select count(*) from app.rule_deliveries where status = 'sent'")
    assert 0 < sent < count
    slack.set_transport(send)
    assert rule_send.send_due(dispatcher, now=later() + timedelta(days=2)) == {"sent": 1}
    text = _posted(fake_slack)
    assert all(text.count(f"Room {i:02d} ") == 1 for i in range(count)), first


def test_events_from_before_a_long_outage_are_still_matched(
    conn: Any, admin: Any, dispatcher: Any
) -> None:
    app, user, ws = member(admin)
    rules = Rules(admin, conn)
    follow(admin, ws, user)
    admin.cursor().execute("update app.rule_follows set added_at = now() - interval '30 days'")
    rule(admin, ws, user)
    rules.event()
    admin.cursor().execute("update core.rule_events set detected_at = now() - interval '10 days'")
    assert rule_match.match_pending(dispatcher) == 1
    assert rule_match.match_pending(dispatcher) == 0
    # The checkpoint has passed it; a later event, and one that committed late, still match.
    assert _one(admin, "select last_id from ingest.follow_checkpoints where source = 'rule'")
    rules.event("hearing.scheduled", key="n", held_on="2037-02-01")
    assert rule_match.match_pending(dispatcher) == 1


def test_the_checkpoint_never_passes_an_unmatched_event(
    conn: Any, admin: Any, dispatcher: Any, monkeypatch: Any
) -> None:
    app, user, ws = member(admin)
    rules = Rules(admin, conn)
    for i in range(3):
        rules.event("hearing.scheduled", key=f"o{i}", held_on="2037-02-01")
    admin.cursor().execute("update core.rule_events set detected_at = now() - interval '2 days'")
    monkeypatch.setattr(rule_match, "PASS", 1)
    seen = []
    for _ in range(3):
        rule_match.match_pending(dispatcher)
        seen.append(_one(admin, "select count(*) from ingest.follow_matches"))
    assert seen == [1, 2, 3]


def test_a_reminder_whose_day_has_passed_is_not_sent(
    conn: Any, admin: Any, dispatcher: Any
) -> None:
    app, user, ws = member(admin)
    Rules(admin, conn, closes=today() + timedelta(days=30))
    follow(admin, ws, user)
    admin.cursor().execute("update app.rule_follows set added_at = now() - interval '60 days'")
    rule(admin, ws, user)
    follow_events.record_due(conn, datetime.now(UTC) + timedelta(days=23))  # the 7-day reminder
    follow_events.record_due(conn, datetime.now(UTC) + timedelta(days=29))  # the 1-day reminder
    after = datetime.now(UTC) + timedelta(days=29)
    assert rule_match.match_pending(dispatcher, now=after) == 1
    assert [d[2] for d in deliveries(admin)][0].startswith("Comments close in 1 day")


def test_an_idle_sender_poll_reads_one_index(conn: Any, admin: Any, dispatcher: Any) -> None:
    user, ws, _, made = queued(admin, conn, dispatcher, cadence="daily")
    admin.cursor().execute(
        "insert into app.rule_deliveries (workspace_id, rule_id, user_id, source, event_id,"
        " channel, title, detail, types, path, next_attempt_at)"
        " select %s, %s, %s, 'rule', 1000 + g, 'email', 't', 'd', '{rule.filed}', '/x',"
        " now() + interval '1 day'"
        " from generate_series(1, 20000) g",
        (ws, made, user),
    )
    admin.cursor().execute("analyze app.rule_deliveries")
    assert rule_send.due_groups(dispatcher, datetime.now(UTC)) == []
    now = datetime.now(UTC)
    explain = "explain (analyze, buffers) " + rule_send.DUE.format(head=rule_send.HEAD)
    plan = "\n".join(r[0] for r in _all(admin, explain, (now, now)))
    assert "rule_deliveries_due" in plan and "Seq Scan on rule_deliveries" not in plan, plan
    assert "Rows Removed by Filter" not in plan, plan


def test_a_due_batch_takes_every_row_of_the_rules_it_picks(
    conn: Any, admin: Any, dispatcher: Any, monkeypatch: Any
) -> None:
    _, _, rules, _ = queued(admin, conn, dispatcher)
    for i in range(3):
        rules.event("hearing.scheduled", key=f"b{i}", held_on="2037-02-01")
    rule_match.match_pending(dispatcher)
    monkeypatch.setattr(rule_send, "HEAD", 1)
    [group] = rule_send.due_groups(dispatcher, later())
    assert len(group.delivery_ids) == 4
