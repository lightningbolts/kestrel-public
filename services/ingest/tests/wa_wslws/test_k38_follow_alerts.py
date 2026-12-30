# ruff: noqa: F811  (the K-08 fixtures imported below are used as test arguments)
"""K-38 follow alerts (decision 0046): a rule whose scope is `{"people": [p], "follow": true}`
matches only while its workspace follows the person, and only for events detected at or after
the follow. A paused rule or one with no event types matches nothing, a follow alert and a bill
rule still give one delivery per channel, and a backfill never alerts. Review fixes (PR #58): a
sponsor a new bill arrived with alerts once, for the introduction; the Free plan has no email
follow alerts, whatever the rule's cadence says; a follow email is instant whatever its row
says; and the sender checks a queued follow email again before it goes out.

As in the K-33 test, the recorded fixtures carry no person ids, so each test links one vote cast
to the person as the superuser, standing in for the normalizer.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from kestrel_ingest import jobs
from kestrel_ingest.alerts import match, send
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.reference import ensure_wa

from .test_k08_alerts import (  # noqa: F401 (admin, dispatcher, hb1710, resend are fixtures)
    LATER,
    App,
    FakeResend,
    _bill,
    _deliveries,
    _one,
    _run,
    _status_change,
    admin,
    dispatcher,
    hb1710,
    resend,
)

FOLLOW_TYPES = ["vote.recorded", "bill.introduced", "sponsor.changed"]


def _person(admin: Any, name: str) -> str:
    return str(
        _one(
            admin,
            "insert into core.people (full_name, sort_name) values (%s, %s) returning id",
            (name, name),
        )
    )


def _follow(admin: Any, ws: str, person: str, by: str, at: str = "now()") -> None:
    admin.cursor().execute(
        "insert into app.follows (workspace_id, person_id, added_by, added_at)"
        f" values (%s, %s, %s, {at})",
        (ws, person, by),
    )


def _paid(admin: Any, ws: str) -> str:
    """Put a workspace on a paid plan, as Stripe's webhook would; the Free plan has no email
    follow alerts."""
    admin.cursor().execute("update app.workspaces set plan = 'advocate' where id = %s", (ws,))
    return ws


def _scope(person: str) -> dict[str, Any]:
    return {"people": [person], "follow": True}


def _link_voter(admin: Any, person: str) -> None:
    """Make the person one aye on the roll call the replay recorded."""
    vote = _one(
        admin,
        "select v.id from core.votes v join core.event_keys k on k.dedupe_key = v.source_key"
        " where k.type = 'vote.recorded' and v.record_kind = 'roll_call' limit 1",
    )
    assert vote is not None
    admin.cursor().execute(
        "update core.vote_casts set person_id = %s where id ="
        " (select id from core.vote_casts where vote_id = %s and position = 'aye' limit 1)",
        (person, vote),
    )


def _run_matches(dispatcher: Any) -> None:
    jobs.run_pending(dispatcher, {"match_event": match.handle(dispatcher)})


def test_a_follow_alert_matches_only_while_its_workspace_follows(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str
) -> None:
    app = App(admin)
    voter = _person(admin, "Jane Doe")
    owner = app.user()
    ws = _paid(admin, app.workspace(owner))
    _follow(admin, ws, voter, owner)
    on = app.rule(ws, owner, _scope(voter), FOLLOW_TYPES, channel="in_app")
    # The same workspace: a member who turned the alert off, and one who took email off.
    paused = app.user("paused@resend.dev")
    app.member(paused, ws, "editor")
    rule = app.rule(ws, paused, _scope(voter), FOLLOW_TYPES, channel="in_app")
    admin.cursor().execute("update app.alert_rules set paused_at = now() where id = %s", (rule,))
    emptied = app.user("emptied@resend.dev")
    app.member(emptied, ws, "editor")
    app.rule(ws, emptied, _scope(voter), [], channel="email")
    # Sponsorships only: a vote is not one.
    sponsorships = app.user("sponsor@resend.dev")
    app.member(sponsorships, ws, "editor")
    app.rule(ws, sponsorships, _scope(voter), ["bill.introduced", "sponsor.changed"])
    # Another workspace has a follow rule but does not follow the person: the first workspace's
    # follow does not count for it.
    outsider = app.user("outsider@resend.dev")
    other_ws = _paid(admin, app.workspace(outsider))
    app.rule(other_ws, outsider, _scope(voter), FOLLOW_TYPES)
    _status_change(conn, store)
    _link_voter(admin, voter)
    _run_matches(dispatcher)
    got = _deliveries(admin)
    assert [(u, t, ch, r) for u, t, ch, _, r, _ in got] == [(owner, "vote.recorded", "in_app", on)]


def test_unfollow_stops_matches_and_a_later_follow_misses_earlier_events(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str
) -> None:
    app = App(admin)
    voter = _person(admin, "Jane Doe")
    user = app.user()
    ws = _paid(admin, app.workspace(user))
    app.rule(ws, user, _scope(voter), FOLLOW_TYPES)
    # No follow row (an unfollow deletes it): the rule matches nothing.
    unfollowed_ws = app.workspace(user)
    app.rule(unfollowed_ws, user, _scope(voter), FOLLOW_TYPES, channel="in_app")
    _status_change(conn, store)
    _link_voter(admin, voter)
    # The first workspace follows only after the events were detected (rule 5: no alerts on
    # history), so it gets nothing either.
    _follow(admin, ws, voter, user, at="clock_timestamp() + interval '1 second'")
    _run_matches(dispatcher)
    assert _deliveries(admin) == []


def test_follow_alert_and_bill_rule_give_one_delivery_per_channel(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str
) -> None:
    app = App(admin)
    voter = _person(admin, "Jane Doe")
    user = app.user()
    ws = _paid(admin, app.workspace(user))
    _follow(admin, ws, voter, user)
    follow_email = app.rule(ws, user, _scope(voter), FOLLOW_TYPES, cadence="instant")
    follow_app = app.rule(ws, user, _scope(voter), FOLLOW_TYPES, channel="in_app")
    app.rule(ws, user, {"bills": [hb1710]}, ["vote.recorded"], cadence="daily")
    app.rule(ws, user, {"bills": [hb1710]}, ["vote.recorded"], channel="in_app")
    _status_change(conn, store)
    _link_voter(admin, voter)
    _run_matches(dispatcher)
    got = sorted((t, ch) for _, t, ch, _, _, _ in _deliveries(admin))
    assert got == [("vote.recorded", "email"), ("vote.recorded", "in_app")]
    # The instant email follow rule wins over the daily bill rule.
    rules = {ch: r for _, _, ch, _, r, _ in _deliveries(admin)}
    assert rules["email"] == follow_email
    assert follow_app  # both in-app rules are instant; either may carry the delivery


def test_backfill_events_never_match_a_follow(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str
) -> None:
    app = App(admin)
    voter = _person(admin, "Jane Doe")
    user = app.user()
    ws = _paid(admin, app.workspace(user))
    _follow(admin, ws, voter, user, at="now() - interval '1 day'")
    app.rule(ws, user, _scope(voter), FOLLOW_TYPES)
    run_id = _one(
        admin,
        "insert into ingest.runs (adapter, kind, code_version) values ('test', 'backfill', 'x')"
        " returning id",
    )
    event_id = _one(
        admin,
        "select core.record_event(%s, 'bill.introduced', 'k38', '2026-02-12', %s::jsonb, %s)",
        (hb1710, '{"people": ["' + voter + '"]}', run_id),
    )
    assert match.match_event(dispatcher, event_id) == 0
    assert _deliveries(admin) == []


def test_an_introduction_alerts_a_follower_once_and_a_later_sponsor_still_alerts(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any
) -> None:
    ensure_wa(conn, "2025-2026")
    app = App(admin)
    sponsor = _person(admin, "Jane Doe")
    later = _person(admin, "John Roe")
    user = app.user()
    ws = _paid(admin, app.workspace(user))
    for person in (sponsor, later):
        _follow(admin, ws, person, user)
        app.rule(ws, user, _scope(person), FOLLOW_TYPES, channel="in_app")
    # A plain people rule (K-33) keeps both events.
    plain = app.user("plain@resend.dev")
    app.member(plain, ws, "editor")
    app.rule(ws, plain, {"people": [sponsor]}, FOLLOW_TYPES, channel="in_app")
    # A live replay of a bill Kestrel has never seen: an introduction and an addition per sponsor.
    _run(conn, store, "replay", date(2026, 2, 11), [1710])
    bill = _bill(admin, 1710)
    name = _one(
        admin,
        "select name_raw from core.bill_sponsors where bill_id = %s and kind = 'primary'",
        (bill,),
    )
    admin.cursor().execute(
        "update core.bill_sponsors set person_id = %s where bill_id = %s and name_raw = %s",
        (sponsor, bill, name),
    )
    assert (
        _one(
            admin,
            "select count(*) from core.bill_events where type = 'sponsor.changed'"
            " and payload->>'name' = %s and payload->>'change' = 'add'",
            (name,),
        )
        == 1
    )
    _run_matches(dispatcher)
    mine = sorted(t for u, t, _, _, _, _ in _deliveries(admin) if u == user)
    assert mine == ["bill.introduced"]
    theirs = sorted(t for u, t, _, _, _, _ in _deliveries(admin) if u == plain)
    assert theirs == ["bill.introduced", "sponsor.changed"]
    # A later run adds a cosponsor dated after the introduction: that is news of its own.
    admin.cursor().execute(
        "insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal, added_on)"
        " values (%s, %s, 'Roe', 'cosponsor', 99, '2026-03-02')",
        (bill, later),
    )
    run_id = _one(
        admin,
        "insert into ingest.runs (adapter, kind, code_version) values ('test', 'live', 'x')"
        " returning id",
    )
    event_id = _one(
        admin,
        "select core.record_event(%s, 'sponsor.changed', 'k38-roe', '2026-03-02',"
        ' \'{"name": "Roe", "kind": "cosponsor", "change": "add"}\'::jsonb, %s)',
        (bill, run_id),
    )
    assert match.match_event(dispatcher, event_id) == 1
    mine = sorted(t for u, t, _, _, _, _ in _deliveries(admin) if u == user)
    assert mine == ["bill.introduced", "sponsor.changed"]


def test_the_free_plan_has_no_email_follow_alerts(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str
) -> None:
    app = App(admin)
    voter = _person(admin, "Jane Doe")
    user = app.user()
    ws = app.workspace(user)  # the column default: the Free plan
    _follow(admin, ws, voter, user)
    app.rule(ws, user, _scope(voter), FOLLOW_TYPES)  # an email row, as after a downgrade
    app.rule(ws, user, _scope(voter), FOLLOW_TYPES, channel="in_app")
    _status_change(conn, store)
    _link_voter(admin, voter)
    _run_matches(dispatcher)
    assert [(t, ch) for _, t, ch, _, _, _ in _deliveries(admin)] == [("vote.recorded", "in_app")]


def _queued_follow_email(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, cadence: str = "instant"
) -> tuple[str, str, str, str]:
    """A paid workspace that follows a voter, one email follow rule, and its delivery pending
    in the merge window. Returns (workspace, user, voter, rule)."""
    app = App(admin)
    voter = _person(admin, "Jane Doe")
    user = app.user()
    ws = _paid(admin, app.workspace(user))
    _follow(admin, ws, voter, user)
    rule = app.rule(ws, user, _scope(voter), FOLLOW_TYPES, cadence=cadence)
    _status_change(conn, store)
    _link_voter(admin, voter)
    _run_matches(dispatcher)
    assert [(t, ch, s) for _, t, ch, s, _, _ in _deliveries(admin)] == [
        ("vote.recorded", "email", "pending")
    ]
    return ws, user, voter, rule


def test_a_follow_email_is_instant_whatever_its_row_says(
    conn: Any,
    store: LocalRawStore,
    admin: Any,
    dispatcher: Any,
    hb1710: str,
    resend: FakeResend,
) -> None:
    # A row written as daily (the first K-38 version on the Free plan) on a now-paid workspace.
    _queued_follow_email(conn, store, admin, dispatcher, cadence="daily")
    assert send.send_due(dispatcher, now=datetime.now(UTC) + LATER) == {"sent": 1}
    assert len(resend.requests) == 1


def test_a_queued_follow_email_stops_after_unfollow(
    conn: Any,
    store: LocalRawStore,
    admin: Any,
    dispatcher: Any,
    hb1710: str,
    resend: FakeResend,
) -> None:
    ws, _, voter, _ = _queued_follow_email(conn, store, admin, dispatcher)
    # Another member unfollows inside the merge window; this user's rule is still on.
    admin.cursor().execute(
        "delete from app.follows where workspace_id = %s and person_id = %s", (ws, voter)
    )
    assert send.send_due(dispatcher, now=datetime.now(UTC) + LATER) == {"suppressed": 1}
    assert resend.requests == []
    assert _one(admin, "select last_error from app.deliveries") == "follow alert stopped"


def test_a_queued_follow_email_stops_when_email_or_the_event_type_is_taken_off(
    conn: Any,
    store: LocalRawStore,
    admin: Any,
    dispatcher: Any,
    hb1710: str,
    resend: FakeResend,
) -> None:
    _, _, _, rule = _queued_follow_email(conn, store, admin, dispatcher)
    # Email taken off keeps the row with no event types (decision 0046).
    admin.cursor().execute("update app.alert_rules set event_types = '{}' where id = %s", (rule,))
    assert send.send_due(dispatcher, now=datetime.now(UTC) + LATER) == {"suppressed": 1}
    assert resend.requests == []


def test_a_queued_follow_email_stops_after_votes_are_taken_off(
    conn: Any,
    store: LocalRawStore,
    admin: Any,
    dispatcher: Any,
    hb1710: str,
    resend: FakeResend,
) -> None:
    _, _, _, rule = _queued_follow_email(conn, store, admin, dispatcher)
    admin.cursor().execute(
        "update app.alert_rules set event_types = '{bill.introduced,sponsor.changed}'"
        " where id = %s",
        (rule,),
    )
    assert send.send_due(dispatcher, now=datetime.now(UTC) + LATER) == {"suppressed": 1}
    assert resend.requests == []


def test_a_queued_follow_email_stops_after_a_downgrade(
    conn: Any,
    store: LocalRawStore,
    admin: Any,
    dispatcher: Any,
    hb1710: str,
    resend: FakeResend,
) -> None:
    ws, _, _, _ = _queued_follow_email(conn, store, admin, dispatcher)
    admin.cursor().execute("update app.workspaces set plan = 'public' where id = %s", (ws,))
    assert send.send_due(dispatcher, now=datetime.now(UTC) + LATER) == {"suppressed": 1}
    assert resend.requests == []


def test_a_still_valid_follow_email_sends(
    conn: Any,
    store: LocalRawStore,
    admin: Any,
    dispatcher: Any,
    hb1710: str,
    resend: FakeResend,
) -> None:
    _queued_follow_email(conn, store, admin, dispatcher)
    assert send.send_due(dispatcher, now=datetime.now(UTC) + LATER) == {"sent": 1}
    assert [s for _, _, _, s, _, _ in _deliveries(admin)] == ["sent"]


def test_follows_flag() -> None:
    def rule(scope: Any) -> match.Rule:
        return match.Rule("r", "ws", "u", scope, None, "email", "instant", "owner", None)

    assert match._follows(rule({"people": ["p"], "follow": True}))
    assert not match._follows(rule({"people": ["p"]}))
    assert not match._follows(rule({"people": ["p"], "follow": "true"}))
    assert not match._follows(rule(None))
