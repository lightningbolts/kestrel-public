# ruff: noqa: F811  (the K-08 fixtures imported below are used as test arguments)
"""K-33 alerts on followed legislators (decision 0040): a rule with a `people` scope matches a
roll call the person voted in, a bill they sponsor being introduced, and their own sponsorship
being added, and one event matched several ways still gives one delivery per user and channel.

The recorded Washington fixtures carry no person ids for sponsors or casts (the roster links
them later), so each test links one person to the stored rows as the superuser, standing in for
the normalizer, before the dispatcher runs.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from kestrel_ingest import jobs
from kestrel_ingest.alerts import match
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.reference import ensure_wa

from .test_k08_alerts import (  # noqa: F401 (admin, dispatcher, and hb1710 are fixtures)
    App,
    _bill,
    _deliveries,
    _one,
    _run,
    _status_change,
    admin,
    dispatcher,
    hb1710,
)


def _person(admin: Any, name: str) -> str:
    return str(
        _one(
            admin,
            "insert into core.people (full_name, sort_name) values (%s, %s) returning id",
            (name, name),
        )
    )


def _run_matches(dispatcher: Any) -> None:
    jobs.run_pending(dispatcher, {"match_event": match.handle(dispatcher)})


def test_a_vote_matches_the_people_who_cast_it(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str
) -> None:
    app = App(admin)
    user = app.user()
    ws = app.workspace(user)
    voter = _person(admin, "Jane Doe")
    other = _person(admin, "John Roe")
    follows_voter = app.rule(ws, user, {"people": [voter]}, ["vote.recorded"])
    other_user = app.user("other@resend.dev")
    app.member(other_user, ws, "editor")
    app.rule(ws, other_user, {"people": [other]}, ["vote.recorded"])
    _status_change(conn, store)
    vote = _one(
        admin,
        "select v.id from core.votes v join core.event_keys k on k.dedupe_key = v.source_key"
        " where k.type = 'vote.recorded' and v.record_kind = 'roll_call' limit 1",
    )
    assert vote is not None
    admin.cursor().execute(
        "update core.vote_casts set person_id = %s where id ="
        " (select id from core.vote_casts where vote_id = %s and position = 'aye' limit 1)",
        (voter, vote),
    )
    _run_matches(dispatcher)
    got = _deliveries(admin)
    # Only the follower of the person who voted gets the vote; the other person cast nothing.
    assert [(u, t, r) for u, t, _, _, r, _ in got] == [(user, "vote.recorded", follows_voter)]


def test_introduced_and_sponsor_added_match_the_sponsor(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any
) -> None:
    ensure_wa(conn, "2025-2026")
    app = App(admin)
    user = app.user()
    ws = app.workspace(user)
    sponsor = _person(admin, "Jane Doe")
    nobody = _person(admin, "John Roe")
    app.rule(ws, user, {"people": [sponsor]}, ["bill.introduced", "sponsor.changed"])
    app.rule(
        ws, user, {"people": [nobody]}, ["bill.introduced", "sponsor.changed"], channel="in_app"
    )
    # A live replay of a bill Kestrel has never seen: it is introduced, with its sponsors.
    _run(conn, store, "replay", date(2026, 2, 11), [1710])
    bill = _bill(admin, 1710)
    name = _one(
        admin,
        "select name_raw from core.bill_sponsors where bill_id = %s and kind = 'primary'",
        (bill,),
    )
    assert name is not None
    admin.cursor().execute(
        "update core.bill_sponsors set person_id = %s where bill_id = %s and name_raw = %s",
        (sponsor, bill, name),
    )
    added = _one(
        admin,
        "select count(*) from core.bill_events where type = 'sponsor.changed'"
        " and payload->>'name' = %s and payload->>'change' = 'add'",
        (name,),
    )
    assert added == 1
    _run_matches(dispatcher)
    got = sorted((t, ch) for _, t, ch, _, _, _ in _deliveries(admin))
    # The sponsor's follower hears of the introduction and their own sponsorship, by email only:
    # the in-app rule follows someone who sponsors nothing.
    assert got == [("bill.introduced", "email"), ("sponsor.changed", "email")]


def test_people_scope_with_other_rules_gives_one_delivery_per_channel(
    conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any, hb1710: str
) -> None:
    """One vote matched by a people rule, a bill rule, and a list rule gives one delivery."""
    app = App(admin)
    user = app.user()
    ws = app.workspace(user)
    wl = app.watchlist(ws, user)
    app.item(ws, wl, hb1710, user)
    voter = _person(admin, "Jane Doe")
    instant = app.rule(ws, user, {"people": [voter]}, ["vote.recorded"])
    app.rule(ws, user, {"bills": [hb1710]}, ["vote.recorded"], cadence="daily")
    app.rule(ws, user, {"watchlists": [wl], "people": [voter]}, ["vote.recorded"], cadence="hourly")
    _status_change(conn, store)
    admin.cursor().execute(
        "update core.vote_casts set person_id = %s where id = (select c.id from core.vote_casts c"
        " join core.votes v on v.id = c.vote_id where v.record_kind = 'roll_call' limit 1)",
        (voter,),
    )
    _run_matches(dispatcher)
    got = _deliveries(admin)
    assert [(t, ch, r) for _, t, ch, _, r, _ in got] == [("vote.recorded", "email", instant)]
    # Matching the event again writes nothing.
    cur = admin.cursor()
    cur.execute("select event_id from core.bill_events where type = 'vote.recorded'")
    for (event_id,) in cur.fetchall():
        assert match.match_event(dispatcher, event_id) == 0
    assert len(_deliveries(admin)) == 1


def test_scope_items_people() -> None:
    rule = match.Rule("r", "ws", "u", {"people": ["p1"]}, None, "email", "instant", "owner", None)
    assert match.scope_items(rule, "b", ("j", "wa"), [], frozenset({"p1", "p2"})) == []
    assert match.scope_items(rule, "b", ("j", "wa"), [], frozenset({"p2"})) is None
    assert match.scope_items(rule, "b", ("j", "wa"), []) is None
    guest = match.Rule("r", "ws", "u", {"people": ["p1"]}, None, "email", "instant", "guest", "c1")
    # A client guest still sees only their own client's bills.
    assert match.scope_items(guest, "b", ("j", "wa"), [], frozenset({"p1"})) is None
    item = match.Item("ws", "wl", "c1", 2)
    assert match.scope_items(guest, "b", ("j", "wa"), [item], frozenset({"p1"})) == [item]
