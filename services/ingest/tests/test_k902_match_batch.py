"""K-902. Run the dispatcher against a scratch database with Washington bills."""

from datetime import date, timedelta
from typing import Any
from unittest.mock import Mock, patch

import pytest
from kestrel_ingest import jobs
from kestrel_ingest.alerts import __main__ as loop
from kestrel_ingest.alerts import match
from kestrel_ingest.pipeline.reference import ensure_wa
from wa_wslws import conftest as wa
from wa_wslws import test_k08_alerts as k08
from wa_wslws.test_k08_alerts import App, _all, _bill, _one, _run
from wa_wslws.test_k16_slack import connection, slack_rule
from wa_wslws.test_k38_follow_alerts import _follow, _paid, _person

scratch_db, conn, store = wa.scratch_db, wa.conn, wa.store
admin, dispatcher = k08.admin, k08.dispatcher

STATUS = "select status, attempts from ingest.jobs where kind='match_event' order by id"
ROWS = (
    "select event_id, user_id, channel, rule_id, status from app.deliveries"
    " order by event_id, channel"
)


@pytest.fixture
def queue(admin: Any, conn: Any, store: Any) -> Any:
    db = admin
    ensure_wa(conn, "2025-2026")
    _run(conn, store, "backfill", date(2026, 2, 12), [1710, 5998])
    bill = _bill(db, 1710)
    app = App(db)
    user = app.user()
    ws = app.workspace(user)
    for channel in ("email", "in_app"):
        app.rule(ws, user, {"jurisdictions": ["wa"]}, ["stage.changed"], channel=channel)
    run = _one(
        db,
        "insert into ingest.runs (adapter,kind,code_version)"
        " values ('test','replay','x') returning id",
    )

    def enqueue(n: int) -> list[int]:
        ids = []
        for i in range(n):
            event = _one(
                db,
                "select core.record_event(%s,'stage.changed',%s, '2026-02-12','{}'::jsonb,%s)",
                (bill, str(i), run),
            )
            db.cursor().execute(
                "insert into ingest.jobs(kind,payload)"
                " values ('match_event',jsonb_build_object('event_id',%s::bigint))",
                (event,),
            )
            ids.append(event)
        return ids

    return enqueue


SPONSOR = '{"name":"Pat Test","kind":"cosponsor","change":"add"}'


def _sponsor(admin: Any, bill: str) -> str:
    person = _person(admin, "Pat Test")
    admin.cursor().execute(
        "insert into core.bill_sponsors (bill_id,person_id,name_raw,kind,ordinal)"
        " values (%s,%s,'Pat Test','cosponsor',99)",
        (bill, person),
    )
    return person


def test_serial_equivalence(queue: Any, admin: Any, dispatcher: Any) -> None:
    a, b = _bill(admin, 1710), _bill(admin, 5998)
    c = str(
        _one(
            admin,
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id,"
            " bill_type, base_number, identifier, title, stage, content_hash, changed_at)"
            " select jurisdiction_id, session_id, origin_chamber_id, bill_type, 1777, 'HB 1777',"
            " 'Water', stage, content_hash, now() from core.bills where id=%s returning id",
            (a,),
        )
    )
    app = App(admin)
    user = app.user("owner@example.test")
    ws = _paid(admin, app.workspace(user))
    client = app.client(ws, "Client")
    guest = app.user("guest@example.test")
    app.member(guest, ws, "guest", client)
    watch = app.watchlist(ws, user)
    app.item(ws, watch, a, user, client=client)
    stage = ["stage.changed"]
    slow = app.rule(ws, user, {"watchlists": [watch]}, stage, cadence="daily", min_priority=1)
    fast = app.rule(ws, user, {"bills": [a, b]}, stage)
    topic = app.rule(ws, user, {"filter": {"q": "voting rights", "jurisdictions": ["wa"]}}, stage)
    slack_rule(admin, ws, guest, connection(admin, ws, user), {"bills": [a]}, stage)
    app.rule(ws, user, {"bills": [a]}, ["vote.recorded"], channel="in_app")
    person = _sponsor(admin, a)
    types = ["bill.introduced", "sponsor.changed", "vote.recorded"]
    follow = app.rule(ws, user, {"people": [person], "follow": True}, types)
    people = app.rule(ws, user, {"people": [person]}, types, channel="in_app")
    run = _one(admin, "select id from ingest.runs where kind='replay' limit 1")

    def record(bill: str, kind: str, key: str, payload: str = "{}", source: int = run) -> int:
        return int(
            _one(
                admin,
                "select core.record_event(%s,%s,%s,'2026-02-12',%s::jsonb,%s)",
                (bill, kind, key, payload, source),
            )
        )

    ids = [record((a, b, c)[i % 3], stage[0], str(i)) for i in range(33)]
    early = record(a, "action.added", "early", '{"early_action_id":"x","family":"vote"}')
    removal = SPONSOR.replace('"add"', '"remove"')
    before = record(a, "sponsor.changed", "before", removal)
    _follow(admin, ws, person, user)
    after = record(a, "sponsor.changed", "after", removal)
    key = _one(
        admin,
        "update core.votes set counts_match=false, checked_at=null"
        " where id=(select id from core.votes where bill_id=%s and record_kind='roll_call' limit 1)"
        " returning source_key",
        (a,),
    )
    held = record(a, "vote.recorded", key)
    admin.cursor().execute(
        "update core.vote_casts set person_id=%s where id=(select c.id from core.vote_casts c"
        " join core.votes v on v.id=c.vote_id where v.source_key=%s limit 1)",
        (person, key),
    )
    clear = record(a, "vote.recorded", "clear")
    intro = record(a, "bill.introduced", "intro")
    back = record(
        a,
        stage[0],
        "back",
        source=_one(admin, "select id from ingest.runs where kind='backfill' limit 1"),
    )
    additions = [record(a, "sponsor.changed", f"add-{i}", SPONSOR) for i in range(20)]
    ids.extend([early, held, clear, intro, before, after, back, *additions])
    links = (
        "select d.event_id,d.user_id,d.channel,r.rule_id,r.workspace_id,r.user_id"
        " from app.delivery_rules r join app.deliveries d on d.id=r.delivery_id"
    )

    def snapshot() -> tuple[set[Any], set[Any]]:
        return (set(map(tuple, _all(admin, ROWS))), set(map(tuple, _all(admin, links))))

    expected = {i: match.match_event(dispatcher, i) for i in ids}
    rows, rules = snapshot()
    assert expected[back] == 0 and all(row[2] != "slack" for row in rows)
    assert {(i, str(rule), status) for i, _, _, rule, status in rows} >= {
        (ids[0], fast, "pending"),
        (intro, follow, "pending"),
    }
    assert {str(r[3]) for r in rules if r[0] == ids[0] and str(r[1]) == user} == {slow, fast, topic}
    assert {i for i, _, _, rid, *_ in rules if str(rid) == follow} == {intro, after, held}
    assert {i for i, _, _, rid, *_ in rules if str(rid) == people} == {
        intro,
        before,
        after,
        held,
        *additions,
    }
    assert {
        (i, status) for i, _, ch, _, status in rows if ch == "in_app" and i in (held, clear, early)
    } == {
        (clear, "sent"),
        (held, "pending"),
        (early, "sent"),
    }
    admin.cursor().execute("delete from app.delivery_rules")
    admin.cursor().execute("delete from app.deliveries")
    assert match.match_events(dispatcher, ids[::-1]) == expected
    assert not snapshot()[0]
    dispatcher.commit()
    assert snapshot() == (rows, rules)
    assert match.match_events(dispatcher, ids) == dict.fromkeys(ids, 0)


def test_constant_queries(queue: Any, dispatcher: Any, admin: Any) -> None:
    def check(batch: list[int], count: int, statements: int) -> None:
        db = Mock(wraps=dispatcher)
        db.cursor.return_value = Mock(wraps=dispatcher.cursor())
        assert match.match_events(db, batch) == dict.fromkeys(batch, count)
        assert db.cursor.return_value.execute.call_count == statements
        db.commit.assert_not_called()
        dispatcher.rollback()

    ids = queue(40)
    check(ids[:1], 2, 5)
    check(ids, 2, 5)

    bill = _bill(admin, 1710)
    app = App(admin)
    user = app.user("burst@example.test")
    ws = _paid(admin, app.workspace(user))
    person = _sponsor(admin, bill)
    _follow(admin, ws, person, user)
    types = ["sponsor.changed", "vote.recorded", "action.added"]
    app.rule(ws, user, {"bills": [bill]}, types, channel="in_app")
    app.rule(ws, user, {"people": [person]}, types, channel="in_app")
    app.rule(ws, user, {"people": [person], "follow": True}, types, channel="in_app")
    run = _one(admin, "select id from ingest.runs where kind='replay' limit 1")
    burst = [
        _one(
            admin,
            "select core.record_event(%s,%s,%s,'2026-02-12',%s::jsonb,%s)",
            (bill, kind, f"{kind}-{i}", SPONSOR if kind == "sponsor.changed" else "{}", run),
        )
        for i in range(40)
        for kind in types
    ]
    check(burst[:3], 1, 9)
    check(burst, 1, 9)


def test_dispatch(queue: Any, admin: Any, dispatcher: Any) -> None:
    queue(60)
    db = Mock(wraps=dispatcher)
    with patch.object(match, "match_events", wraps=match.match_events) as run:
        assert loop.run_matches(db) == {"match_done": 60}
        assert [len(c.args[1]) for c in run.call_args_list] == [50, 10]
    assert db.commit.call_count == 4  # Two claim commits and two atomic match commits.
    assert _all(admin, STATUS) == [["done", 1]] * 60
    assert len(_all(admin, ROWS)) == 120


def test_poison(queue: Any, admin: Any, dispatcher: Any) -> None:
    ids = queue(3)
    original = match.match_events

    def poison(db: Any, events: list[int]) -> dict[int, int]:
        result = original(db, events)
        if ids[1] in events:
            raise RuntimeError("poison")
        return result

    with patch.object(match, "match_events", poison):
        assert loop.run_matches(dispatcher) == {
            "match_batch_failed": 1,
            "match_done": 2,
            "match_pending": 1,
        }
    assert _all(admin, STATUS) == [["done", 1], ["pending", 1], ["done", 1]]
    assert [r[0] for r in _all(admin, ROWS)] == [ids[0]] * 2 + [ids[2]] * 2


def test_missing(queue: Any, admin: Any, dispatcher: Any) -> None:
    ids = queue(3)
    admin.cursor().execute(
        """insert into ingest.jobs(kind,payload) values ('match_event','{"event_id":-1}')"""
    )
    with patch.object(match, "match_events", wraps=match.match_events) as run:
        assert loop.run_matches(dispatcher) == {"match_done": 3, "match_dead": 1}
        assert [c.args[1] for c in run.call_args_list] == [ids + [-1], ids]
    assert _all(admin, STATUS) == [["done", 1]] * 3 + [["dead", 1]]


def test_lease(queue: Any, admin: Any, dispatcher: Any) -> None:
    queue(1)
    jobs.claim_batch(dispatcher, ["match_event"], "abandoned", 1)
    admin.cursor().execute(
        "update ingest.jobs set locked_at=now()-interval '121 seconds' where kind='match_event'"
    )
    with patch.object(jobs, "expire_leases", wraps=jobs.expire_leases) as expire:
        assert loop.run_matches(dispatcher) == {"match_done": 1}
        assert expire.call_args.args[2] == timedelta(minutes=2)
    assert _all(admin, STATUS) == [["done", 2]]


def test_lost_attempt_rolls_back_batch(queue: Any, admin: Any, dispatcher: Any) -> None:
    ids = queue(3)
    original = jobs.mark_done_batch

    def lose(db: Any, batch: list[jobs.Job]) -> bool:
        admin.cursor().execute(
            "update ingest.jobs set attempts=attempts+1 where id=%s", (batch[1].id,)
        )
        return original(db, batch)

    with patch.object(jobs, "mark_done_batch", lose):
        assert loop.run_matches(dispatcher) == {"match_done": 2, "match_lost": 1}
    assert _all(admin, STATUS) == [["done", 1], ["running", 2], ["done", 1]]
    assert [r[0] for r in _all(admin, ROWS)] == [ids[0]] * 2 + [ids[2]] * 2


def test_interrupted_fallback_releases_unstarted() -> None:
    db = Mock()
    batch = [jobs.Job(i, "match_event", {"event_id": i}, 1, 6) for i in range(3)]
    with (
        patch.object(jobs, "claim_batch", return_value=batch.copy()),
        patch.object(match, "match_events", side_effect=RuntimeError()),
        patch.object(jobs, "fail", side_effect=OSError()),
        patch.object(jobs, "release_many") as release,
        pytest.raises(OSError),
    ):
        loop.run_matches(db)
    release.assert_called_once_with(db, batch[1:])


def test_deadline_finishes_claimed_batch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(loop, "MATCH_BATCH", 2)
    batch = [jobs.Job(i, "match_event", {"event_id": i}, 1, 6) for i in range(2)]
    db = Mock()
    db.cursor.return_value.rowcount = 2
    with (
        patch.object(jobs, "claim_batch", return_value=batch) as claim,
        patch.object(match, "match_events") as run,
    ):
        assert loop.run_matches(db, lambda: claim.called) == {"match_done": 2}
        run.assert_called_once_with(db, [0, 1])
        claim.assert_called_once()
        db.commit.assert_called_once()


def test_serial_fallback_releases_at_the_deadline() -> None:
    # A batch that fails falls back to one job at a time; past the deadline the rest go back.
    batch = [jobs.Job(i, "match_event", {"event_id": i}, 1, 6) for i in range(50)]
    db = Mock()
    db.cursor.return_value.rowcount = 1
    ran: list[int] = []
    released: list[list[jobs.Job]] = []
    with (
        patch.object(jobs, "claim_batch", return_value=batch.copy()),
        patch.object(match, "match_events", side_effect=RuntimeError()),
        patch.object(match, "match_event", side_effect=lambda c, i, **kw: ran.append(i) or 0),
        patch.object(
            jobs,
            "release_many",
            side_effect=lambda c, rest: released.append(list(rest)) or len(rest),
        ),
    ):
        counts = loop.run_matches(db, lambda: len(ran) >= 1)
    assert ran == [0]
    assert counts == {"match_batch_failed": 1, "match_done": 1, "match_released": 49}
    assert released == [batch[1:]]
