"""K-23 acceptance check (spec section 13, decision 0140) on recorded fixtures only.

HB 1710 is loaded by a backfill as of 2026-02-11, then a live run as of 2026-02-12 writes its
third reading events, and the dispatcher delivers them. The "official record" the checker
reads again is the recorded final WSLWS payloads, served by FixtureClient: no test reaches the
network. Each test runs in a scratch copy of the migrated database.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pg8000.dbapi
import pytest
from kestrel_ingest import jobs
from kestrel_ingest.acceptance import wa as k23
from kestrel_ingest.adapters.wa_wslws.parse import TZ
from kestrel_ingest.adapters.wa_wslws.replay import FixtureClient, ReplayAdapter
from kestrel_ingest.alerts import match
from kestrel_ingest.dates import legislative_date
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.reference import ensure_wa
from kestrel_ingest.pipeline.runner import run_refs
from kestrel_ingest.pipeline.runs import RunKind, finish_run, start_run
from kestrel_ingest.pipeline.stage import bill_state

from .conftest import FIXTURES, HOST

TYPES = [
    "action.added",
    "stage.changed",
    "version.added",
    "vote.recorded",
    "bill.introduced",
    "hearing.scheduled",
]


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


@pytest.fixture
def reader(scratch_db: str) -> Iterator[pg8000.dbapi.Connection]:
    """The checker's own connection: the dispatcher role, set read-only."""
    c = _connect(scratch_db, "kestrel_ingest")
    k23.read_only(c)
    try:
        yield c
    finally:
        c.close()


def _one(conn: Any, sql: str, params: tuple[Any, ...] = ()) -> Any:
    cur = conn.cursor()
    cur.execute(sql, params)
    row = cur.fetchone()
    return None if row is None else row[0]


def _run(conn: Any, store: LocalRawStore, kind: RunKind, as_of: date) -> int:
    client = FixtureClient(FIXTURES)
    client.as_of = as_of
    adapter = ReplayAdapter(client)
    run_id = start_run(conn, adapter.name, WA, kind)
    result = run_refs(conn, adapter, store, run_id, kind, [adapter.ref(1710)], timezone=TZ)
    finish_run(conn, run_id, "succeeded", dict(result.counts), result.errors)
    assert result.errors == []
    return run_id


@pytest.fixture
def live_day(conn: Any, store: LocalRawStore, admin: Any, dispatcher: Any) -> tuple[date, str, str]:
    """(The Pacific day the events were detected, the bill id, the user id.)"""
    ensure_wa(conn, "2025-2026")
    _run(conn, store, "backfill", date(2026, 2, 11))
    bill = str(_one(admin, "select id from core.bills where base_number = 1710"))
    user = str(
        _one(
            admin,
            "insert into app.users (auth_user_id, email, name)"
            " values (%s, 'delivered@resend.dev', 'Pat Lobbyist') returning id",
            (f"user_{uuid.uuid4().hex[:8]}",),
        )
    )
    ws = str(
        _one(
            admin,
            "insert into app.workspaces (slug, name, created_by) values (%s, 'Cascade', %s)"
            " returning id",
            (f"ws-{uuid.uuid4().hex[:8]}", user),
        )
    )
    admin.cursor().execute(
        "insert into app.memberships (user_id, workspace_id, role) values (%s, %s, 'owner')",
        (user, ws),
    )
    admin.cursor().execute(
        "insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel,"
        " cadence) values (%s, %s, %s::jsonb, %s, 'in_app', 'instant')",
        (ws, user, json.dumps({"bills": [bill]}), TYPES),
    )
    _run(conn, store, "live", date(2026, 2, 12))
    jobs.run_pending(dispatcher, {"match_event": match.handle(dispatcher)})
    day = _one(
        admin, "select (min(detected_at) at time zone %s)::date from core.bill_events", (TZ,)
    )
    assert _one(admin, "select count(*) from app.deliveries") > 0
    return day, bill, user


def _check(reader: Any, day: date, tmp_path: Path, **kw: Any) -> k23.Report:
    return k23.run_check(reader, FixtureClient(FIXTURES), day, raw_dir=tmp_path / "raw", **kw)


def test_matching_sample_passes(
    reader: Any, live_day: tuple[date, str, str], tmp_path: Path
) -> None:
    day, _, _ = live_day
    report = _check(reader, day, tmp_path)
    assert report.population == 7
    assert len(report.sampled) == 7
    assert report.mismatches == [] and report.unchecked == []
    assert report.matched == 7
    assert report.duplicate_events == [] and report.duplicate_deliveries == []
    assert report.no_change_alerts == []
    assert report.passed
    text = k23.render(report)
    assert "Overall: **PASS**" in text and f"Seed: {k23.default_seed(day)}" in text
    # The official payloads read are kept for review, not stored in the database.
    assert (tmp_path / "raw" / "2025-26-1710" / "history.xml").exists()


def test_read_only_connection_refuses_writes(reader: Any, live_day: tuple[date, str, str]) -> None:
    with pytest.raises(pg8000.dbapi.DatabaseError, match="read-only"):
        reader.cursor().execute("update app.deliveries set read_at = now()")
    reader.rollback()


def test_mismatched_date_fails(
    reader: Any, admin: Any, live_day: tuple[date, str, str], tmp_path: Path
) -> None:
    day, _, _ = live_day
    event_id = _one(
        admin, "select event_id from core.bill_events where type = 'action.added' limit 1"
    )
    admin.cursor().execute(
        "update core.bill_events set occurred_on = occurred_on + 1 where event_id = %s",
        (event_id,),
    )
    report = _check(reader, day, tmp_path)
    assert not report.match_passed and not report.passed
    assert [f.event_id for f in report.mismatches] == [event_id]
    assert "date: stored" in report.mismatches[0].detail
    assert report.mismatches[0].bill == "HB 1710"
    assert "Overall: **FAIL**" in k23.render(report)


def test_duplicate_delivery_fails(
    reader: Any, admin: Any, live_day: tuple[date, str, str], tmp_path: Path
) -> None:
    """A second event for one stored action (a bill identity or hashing bug) delivered to the
    same user and channel: one fact, two alerts."""
    day, bill, user = live_day
    cur = admin.cursor()
    cur.execute(
        "select e.event_id, e.run_id, e.payload from core.bill_events e"
        " where e.type = 'vote.recorded' limit 1"
    )
    event_id, run_id, payload = cur.fetchone()
    dup = _one(
        admin,
        "select core.record_event(%s, 'vote.recorded', 'openstates:copy', current_date,"
        " %s::jsonb, %s)",
        (bill, json.dumps({**payload, "source": "openstates"}), run_id),
    )
    admin.cursor().execute(
        "update core.bill_events set occurred_on = (select occurred_on from core.bill_events"
        " where event_id = %s) where event_id = %s",
        (event_id, dup),
    )
    admin.cursor().execute(
        "insert into app.deliveries (workspace_id, rule_id, user_id, event_id, channel, status,"
        " sent_at)"
        " select workspace_id, rule_id, user_id, %s, channel, 'sent', now() from app.deliveries"
        " where event_id = %s",
        (dup, event_id),
    )
    report = _check(reader, day, tmp_path)
    assert not report.duplicates_passed and not report.passed
    assert len(report.duplicate_events) == 1
    assert len(report.duplicate_deliveries) == 1
    assert f"user {user}" in report.duplicate_deliveries[0].detail


def test_alert_without_content_change_fails(
    conn: Any,
    store: LocalRawStore,
    reader: Any,
    admin: Any,
    live_day: tuple[date, str, str],
    tmp_path: Path,
) -> None:
    """A live run that fetched the same payloads again (so wrote nothing), and an event plus
    alert that appear anyway: the StatePulse bug."""
    day, bill, _ = live_day
    run_id = _run(conn, store, "live", date(2026, 2, 12))
    assert _one(admin, "select count(*) from core.bill_events where run_id = %s", (run_id,)) == 0
    ghost = _one(
        admin,
        "select core.record_event(%s, 'stage.changed', 'ghost>ghost', current_date,"
        ' \'{"identifier": "HB 1710", "source": "wa-wslws"}\'::jsonb, %s)',
        (bill, run_id),
    )
    admin.cursor().execute(
        "insert into app.deliveries (workspace_id, rule_id, user_id, event_id, channel, status,"
        " sent_at)"
        " select workspace_id, rule_id, user_id, %s, channel, 'sent', now() from app.deliveries"
        " limit 1",
        (ghost,),
    )
    report = _check(reader, day, tmp_path, sample_size=0)
    assert not report.no_change_passed and not report.passed
    assert [f.event_id for f in report.no_change_alerts] == [ghost]
    assert "content hash" in report.no_change_alerts[0].detail
    # With the bill's changed_at moved too, the identical payloads still give it away.
    admin.cursor().execute("update core.bills set changed_at = now() + interval '1 hour'")
    report = _check(reader, day, tmp_path, sample_size=0)
    assert [f.event_id for f in report.no_change_alerts] == [ghost]
    assert "equals its previous fetch" in report.no_change_alerts[0].detail


def test_seed_makes_sample_reproducible() -> None:
    ids = list(range(1000, 1600))
    first = k23.draw_sample(ids, 50, 20270111)
    assert first == k23.draw_sample(list(reversed(ids)), 50, 20270111)
    assert len(first) == 50 and first == sorted(first)
    assert first != k23.draw_sample(ids, 50, 20270112)
    assert k23.draw_sample(ids[:10], 50, 1) == ids[:10]
    assert k23.default_seed(date(2027, 1, 11)) == 20270111


def test_seed_reproduces_the_database_sample(
    reader: Any, live_day: tuple[date, str, str], tmp_path: Path
) -> None:
    day, _, _ = live_day
    a = _check(reader, day, tmp_path, sample_size=3, seed=7)
    b = _check(reader, day, tmp_path, sample_size=3, seed=7)
    assert a.sampled == b.sampled and len(a.sampled) == 3
    assert "Seed: 7" in k23.render(a)


def test_default_date_is_yesterday_pacific() -> None:
    args = k23.parse_args(["--report", "r.md"], today=date(2027, 1, 12))
    assert args.date == date(2027, 1, 11) == date(2027, 1, 12) - timedelta(days=1)
    assert args.sample == 50 and args.seed is None


# --- decision 0140 rules: unit tests on the recorded final record ----------------------------

FINAL = FIXTURES / "2025-26" / "1710"


def _parts() -> dict[str, bytes]:
    return {p.stem: p.read_bytes() for p in FINAL.glob("*.xml")}


def _official() -> Any:
    snap, parts = k23.official_record(FixtureClient(FIXTURES), "2025-26", 1710, None)
    assert snap is not None and parts["history"]
    return snap


_IDS = iter(range(10_000, 99_999))


def _ev(
    type: str,
    key: str,
    occurred_on: date | None,
    payload: dict[str, Any],
    *,
    run_id: int = 1,
    detected_at: datetime | None = None,
) -> k23.StoredEvent:
    when = detected_at or datetime(2026, 2, 12, 12, tzinfo=k23.ZONE)
    return k23.StoredEvent(
        event_id=next(_IDS),
        bill_id="b1",
        type=type,
        dedupe_key=key,
        occurred_on=occurred_on,
        detected_at=when,
        payload={"identifier": "HB 1710", "source": "wa-wslws", **payload},
        run_id=run_id,
        run_kind="live",
        identifier="HB 1710",
        base_number=1710,
        session_identifier="2025-2026",
        session_id="s1",
        changed_at=when,
    )


def test_day_bounds_hold_an_event_at_1130_pm_pacific() -> None:
    start, end = k23.day_bounds(date(2027, 1, 11))
    late = datetime(2027, 1, 11, 23, 30, tzinfo=ZoneInfo(TZ))
    assert start <= late < end
    assert late.astimezone(UTC) == datetime(2027, 1, 12, 7, 30, tzinfo=UTC)
    assert not (start <= datetime(2027, 1, 12, 0, 0, tzinfo=ZoneInfo(TZ)) < end)
    assert k23.pacific_date("2027-01-12T07:30:00+00:00") == date(2027, 1, 11)
    assert k23.pacific_date("2027-01-11T23:30:00") == date(2027, 1, 11)


def test_raw_reader_checks_actions_and_roll_calls_without_the_adapter() -> None:
    raw = k23.read_raw(_parts())
    roll = next(r for r in raw.roll_calls if r.sequence == "31" and r.agency == "House")
    assert roll.voted_on == date(2026, 2, 12)
    assert roll.counts == {"aye": 57, "nay": 39, "absent": 0, "excused": 2}
    key = "wa-wslws:2025-26:House:31:2026-02-12"
    vote = {"chamber_id": "wa-lower", "motion": roll.motion, "counts": roll.counts}
    assert k23.raw_problem(_ev("vote.recorded", key, roll.voted_on, vote), raw) is None
    yea = {**vote, "counts": {"yea": 57, "nay": 39, "absent": 0, "excused": 2}}
    problem = k23.raw_problem(_ev("vote.recorded", key, roll.voted_on, yea), raw)
    assert problem is not None and "rule 9" in problem.detail and not problem.explainable
    off = {**vote, "counts": {**roll.counts, "aye": 56}}
    problem = k23.raw_problem(_ev("vote.recorded", key, roll.voted_on, off), raw)
    assert problem is not None and "raw roll call counts" in problem.detail
    senate = {**vote, "chamber_id": "wa-upper"}
    problem = k23.raw_problem(_ev("vote.recorded", key, roll.voted_on, senate), raw)
    assert problem is not None and "Agency House" in problem.detail

    line = raw.history[0]
    action = {"description": line.text, "chamber_id": "wa-lower"}
    assert k23.raw_problem(_ev("action.added", "ab" * 32, line.acted_on, action), raw) is None
    moved = k23.raw_problem(
        _ev("action.added", "ab" * 32, line.acted_on + timedelta(days=1), action), raw
    )
    assert moved is not None and not moved.explainable and "raw history dates" in moved.detail
    gone = k23.raw_problem(
        _ev("action.added", "ab" * 32, line.acted_on, {"description": "Not a line."}), raw
    )
    assert gone is not None and gone.explainable
    twice = k23.raw_problem(_ev("action.added", "ab" * 32 + ":2", line.acted_on, action), raw)
    assert twice is not None and "occurrence 2" in twice.detail


def test_hearing_status_time_and_room_are_matched() -> None:
    official = _official()
    h = official.hearings[0]
    on = legislative_date(h.starts_at, TZ)
    shown = {"status": h.status, "starts_at": h.starts_at.isoformat(), "location": h.location}
    assert k23.match_event(_ev("hearing.scheduled", h.source_key, on, shown), official) is None
    other = "cancelled" if h.status != "cancelled" else "scheduled"
    for change, word in (
        ({"status": other}, "status"),
        ({"starts_at": (h.starts_at + timedelta(hours=2)).isoformat()}, "time"),
        ({"location": "Senate Rules Room"}, "room"),
    ):
        ev = _ev("hearing.scheduled", h.source_key, on, {**shown, **change})
        problem = k23.match_event(ev, official)
        assert problem is not None and word in problem.detail and problem.explainable


def test_vote_motion_and_stage_payload_are_matched() -> None:
    official = _official()
    v = official.votes[0]
    vote = {"chamber_id": v.chamber_id, "motion": v.motion, "counts": dict(v.reported_counts)}
    assert k23.match_event(_ev("vote.recorded", v.source_key, v.voted_on, vote), official) is None
    wrong = _ev("vote.recorded", v.source_key, v.voted_on, {**vote, "motion": "Amendment 7"})
    problem = k23.match_event(wrong, official)
    assert problem is not None and "motion" in problem.detail

    state = bill_state(official)
    t = state.transitions[-1]
    key = f"{t.from_stage}>{t.to_stage}"
    on = official.actions[t.action_index].acted_on
    stage = {"from": t.from_stage, "to": t.to_stage}
    assert k23.match_event(_ev("stage.changed", key, on, stage), official) is None
    shown = {"from": t.from_stage, "to": "ghost"}
    problem = k23.match_event(_ev("stage.changed", key, on, shown), official)
    assert problem is not None and "the alert says" in problem.detail


def test_vote_duplicates_need_the_same_motion() -> None:
    on = date(2026, 2, 12)
    tally = {"aye": 57, "nay": 39}

    def vote(key: str, motion: str, source: str = "wa-wslws", counts: Any = tally) -> Any:
        payload = {"chamber_id": "wa-lower", "motion": motion, "counts": counts, "source": source}
        return _ev("vote.recorded", key, on, payload)

    amend = vote("k1", "Amendment 12")
    final = vote("k2", "3rd Reading & Final Passage")
    copy = vote("os:k3", "3rd  reading & final passage", source="openstates")
    found = k23.duplicate_events([amend, final, copy], [amend, final, copy])
    assert len(found) == 1 and f"{final.event_id}, {copy.event_id}" in found[0].detail
    # Roll calls whose tallies cannot be read keep their own keys: no group of the whole day.
    blank = [vote("k4", "Amendment 1", counts={}), vote("k5", "Amendment 1", counts={})]
    assert k23.duplicate_events(blank, blank) == []


def test_action_occurrence_repeats_an_earlier_run() -> None:
    first_seen = datetime(2026, 2, 12, 9, tzinfo=k23.ZONE)
    line = {"description": "Third reading, passed.", "chamber_id": "wa-lower"}
    one = _ev("action.added", "cd" * 32, date(2026, 2, 12), line, run_id=1, detected_at=first_seen)
    two = _ev(
        "action.added",
        "cd" * 32 + ":2",
        date(2026, 2, 12),
        line,
        run_id=2,
        detected_at=first_seen + timedelta(hours=1),
    )
    assert len(k23.duplicate_events([two], [one, two])) == 1
    # The history the later run read printed the line twice: a real second action.
    assert k23.duplicate_events([two], [one, two], lambda ev: 2) == []
    assert len(k23.duplicate_events([two], [one, two], lambda ev: 1)) == 1
    # Both occurrences in one run's commit are two lines of one history, not a repeat.
    same_run = replace(two, run_id=1)
    assert k23.duplicate_events([same_run], [one, same_run]) == []


def test_sponsor_and_version_duplicates() -> None:
    on = date(2026, 2, 12)
    add = {"name": "Rep. Pat Doe", "kind": "cosponsor", "change": "add"}
    a = _ev("sponsor.changed", "p1+add", on, add)
    b = _ev("sponsor.changed", "p2+add", on, {**add, "name": "rep. pat  doe"})
    assert len(k23.duplicate_events([a, b], [a, b])) == 1
    gone = _ev("sponsor.changed", "p1+remove", on, {**add, "change": "remove"})
    assert k23.duplicate_events([a, gone], [a, gone]) == []
    v1 = _ev("version.added", "https://x/1710.pdf", on, {"version_label": "E3SHB"})
    v2 = _ev("version.added", "https://x/1710-v2.pdf", on, {"version_label": "E3SHB"})
    assert len(k23.duplicate_events([v1, v2], [v1, v2])) == 1
    v3 = _ev("version.added", "https://x/1710-s.pdf", on, {"version_label": "SHB"})
    assert k23.duplicate_events([v1, v3], [v1, v3]) == []


def test_exit_codes_for_short_and_empty_days() -> None:
    full = k23.Report(day=date(2027, 1, 11), seed=1, sample_size=2, population=2, sampled=[1, 2])
    assert k23.exit_code(full) == 0
    short = k23.Report(day=date(2027, 1, 11), seed=1, sample_size=50, population=7)
    short.sampled = list(range(7))
    assert k23.exit_code(short) == 3 and short.short == 43
    text = k23.render(short)
    assert "43 short" in text and "350 over 7 days" in text and "Overall: **PASS**" in text
    empty = k23.Report(day=date(2027, 1, 11), seed=1, sample_size=50)
    assert k23.exit_code(empty) == 1 and not empty.passed
    assert "Empty day" in k23.render(empty)


def test_refuses_to_start_without_shared_pacing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("KESTREL_BOT_DOMAIN", "example.test")
    monkeypatch.setenv("SCRAPER_CONTACT_EMAIL", "bot@example.test")
    monkeypatch.setenv("KESTREL_ACCEPTANCE_DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none")
    monkeypatch.delenv("KESTREL_SHARED_PACING", raising=False)
    assert k23.main(["--report", str(tmp_path / "r.md")]) == 2
    assert "KESTREL_SHARED_PACING=1" in capsys.readouterr().err
    assert not (tmp_path / "r.md").exists()


# --- decision 0140 rules on the scratch database ---------------------------------------------


def test_sample_covers_actions_votes_stages_and_hearings(
    reader: Any, admin: Any, live_day: tuple[date, str, str], tmp_path: Path
) -> None:
    day, _, _ = live_day
    report = _check(reader, day, tmp_path)
    cur = admin.cursor()
    cur.execute(
        "select distinct type from core.bill_events where event_id = any(%s)", (report.sampled,)
    )
    types = {r[0] for r in cur.fetchall()}
    assert {"action.added", "vote.recorded", "stage.changed"} <= types
    assert report.matched == len(report.sampled) and report.passed
    assert k23.exit_code(report) == 3  # 7 events, under the day's 50


def test_empty_day_does_not_pass(
    reader: Any, live_day: tuple[date, str, str], tmp_path: Path
) -> None:
    report = _check(reader, date(2020, 1, 6), tmp_path)
    assert report.population == 0 and report.empty and not report.passed
    assert k23.exit_code(report) == 1


def test_wrong_date_is_not_excused_by_a_later_removal(
    reader: Any, admin: Any, live_day: tuple[date, str, str], tmp_path: Path, store: LocalRawStore
) -> None:
    day, bill, _ = live_day
    cur = admin.cursor()
    cur.execute(
        "select e.event_id, k.dedupe_key, e.run_id from core.bill_events e"
        " join core.event_keys k on k.id = e.event_id where e.type = 'action.added' limit 1"
    )
    event_id, key, run_id = cur.fetchone()
    cur.execute(
        "update core.bill_events set occurred_on = occurred_on + 1 where event_id = %s",
        (event_id,),
    )
    _one(
        admin,
        "select core.record_event(%s, 'action.removed', %s, null,"
        ' \'{"identifier": "HB 1710", "source": "wa-wslws"}\'::jsonb, %s)',
        (bill, key, run_id),
    )
    report = _check(reader, day, tmp_path, raw_store=store)
    wrong = [f for f in report.mismatches if f.event_id == event_id]
    assert len(wrong) == 1 and "date: stored" in wrong[0].detail
    assert report.superseded == []


def test_superseded_event_counts_only_when_its_run_published_it(
    reader: Any, admin: Any, live_day: tuple[date, str, str], tmp_path: Path, store: LocalRawStore
) -> None:
    """The record read today (history as of 2026-02-11) lacks the day's actions, and a later
    action.removed undid each. The live run's own archived history had them, so they count;
    an action the run never read does not."""
    day, bill, _ = live_day
    cur = admin.cursor()
    cur.execute(
        "select e.event_id, k.dedupe_key, e.run_id from core.bill_events e"
        " join core.event_keys k on k.id = e.event_id where e.type = 'action.added'"
    )
    actions = cur.fetchall()
    run_id = actions[0][2]
    ghost = _one(
        admin,
        "select core.record_event(%s, 'action.added', %s, date '2026-02-12',"
        ' \'{"identifier": "HB 1710", "source": "wa-wslws", "chamber_id": "wa-lower",'
        ' "description": "Never published."}\'::jsonb, %s)',
        (bill, "ef" * 32, run_id),
    )
    for key in [k for _, k, _ in actions] + ["ef" * 32]:
        _one(
            admin,
            "select core.record_event(%s, 'action.removed', %s, null,"
            ' \'{"identifier": "HB 1710", "source": "wa-wslws"}\'::jsonb, %s)',
            (bill, key, run_id),
        )
    earlier = FixtureClient(FIXTURES)
    earlier.as_of = date(2026, 2, 11)

    def check(**kw: Any) -> k23.Report:
        return k23.run_check(reader, earlier, day, raw_dir=tmp_path / "now", **kw)

    report = check(raw_store=store)
    action_ids = {a[0] for a in actions}
    assert {f.event_id for f in report.superseded} == action_ids
    assert all("payloads had it" in f.detail for f in report.superseded)
    ghost_findings = [f for f in report.mismatches if f.event_id == ghost]
    assert len(ghost_findings) == 1 and "did not have it either" in ghost_findings[0].detail
    # Without the archive nothing shows the facts were published: unchecked, not matched.
    blind = check()
    assert action_ids <= {f.event_id for f in blind.unchecked} and blind.superseded == []


def test_suppressed_and_later_deliveries_are_not_the_days_alerts(
    reader: Any, admin: Any, live_day: tuple[date, str, str], tmp_path: Path
) -> None:
    day, bill, _ = live_day
    cur = admin.cursor()
    cur.execute(
        "select event_id, run_id, payload from core.bill_events where type = 'vote.recorded'"
    )
    event_id, run_id, payload = cur.fetchone()
    dup = _one(
        admin,
        "select core.record_event(%s, 'vote.recorded', 'openstates:copy2', current_date,"
        " %s::jsonb, %s)",
        (bill, json.dumps({**payload, "source": "openstates"}), run_id),
    )
    cur.execute(
        "update core.bill_events set occurred_on = (select occurred_on from core.bill_events"
        " where event_id = %s) where event_id = %s",
        (event_id, dup),
    )
    cur.execute(
        "insert into app.deliveries (workspace_id, rule_id, user_id, event_id, channel, status)"
        " select workspace_id, rule_id, user_id, %s, channel, 'suppressed' from app.deliveries"
        " where event_id = %s",
        (dup, event_id),
    )
    before = _check(reader, day, tmp_path, sample_size=0)
    assert before.duplicate_deliveries == []
    cur.execute(
        "update app.deliveries set status = 'sent', sent_at = %s where event_id = %s",
        (datetime.combine(day + timedelta(days=1), time(0, 30), ZoneInfo(TZ)), dup),
    )
    day_alerts, _ = k23.deliveries_on(reader, day)
    next_alerts, _ = k23.deliveries_on(reader, day + timedelta(days=1))
    reader.rollback()
    assert dup not in {d.event.event_id for d in day_alerts}
    assert [d.event.event_id for d in next_alerts] == [dup]


def test_alert_is_unproven_when_the_bill_changed_later(
    reader: Any, admin: Any, live_day: tuple[date, str, str], tmp_path: Path
) -> None:
    """An event for an action the backfill had already stored, in the live run that changed the
    bill. Once the bill changes again, changed_at no longer shows which commit moved it, and no
    row of the action carries the live run: unproven, not a pass."""
    day, bill, _ = live_day
    cur = admin.cursor()
    cur.execute(
        "select a.action_hash, a.description, a.acted_on from core.bill_actions a"
        " join ingest.runs r on r.id = a.last_run_id where r.kind = 'backfill' limit 1"
    )
    h, desc, on = cur.fetchone()
    live_run = _one(admin, "select run_id from core.bill_events limit 1")
    ghost = _one(
        admin,
        "select core.record_event(%s, 'action.added', %s, %s, %s::jsonb, %s)",
        (
            bill,
            bytes(h).hex(),
            on,
            json.dumps({"identifier": "HB 1710", "source": "wa-wslws", "description": desc}),
            live_run,
        ),
    )
    cur.execute(
        "insert into app.deliveries (workspace_id, rule_id, user_id, event_id, channel, status,"
        " sent_at) select workspace_id, rule_id, user_id, %s, channel, 'sent', now()"
        " from app.deliveries limit 1",
        (ghost,),
    )
    cur.execute("update core.bills set changed_at = now() + interval '1 hour'")
    report = _check(reader, day, tmp_path, sample_size=0)
    assert [f.event_id for f in report.unproven_alerts] == [ghost]
    assert "unproven" in report.unproven_alerts[0].detail
    assert report.no_change_alerts == [] and not report.passed


def test_previous_fetch_comes_from_a_succeeded_run(
    conn: Any,
    store: LocalRawStore,
    reader: Any,
    admin: Any,
    live_day: tuple[date, str, str],
) -> None:
    again = _run(conn, store, "live", date(2026, 2, 12))
    assert k23.bill_payloads_changed(reader, again, "2025-26", 1710) is False
    reader.rollback()
    # The first live run failed: its payloads are no baseline, so the backfill's are, and the
    # history differs from them.
    admin.cursor().execute(
        "update ingest.runs set status = 'failed' where kind = 'live' and id <> %s", (again,)
    )
    assert k23.bill_payloads_changed(reader, again, "2025-26", 1710) is True
    reader.rollback()


def test_run_fallback_ignores_the_feed_and_first_fetches(
    reader: Any, admin: Any, live_day: tuple[date, str, str]
) -> None:
    def run() -> int:
        return int(
            _one(
                admin,
                "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
                " values ('wa-wslws', %s, 'live', 'succeeded', 'test') returning id",
                (WA,),
            )
        )

    def fetched(run_id: int, url: str, body: bytes, hours: int) -> None:
        admin.cursor().execute(
            "insert into ingest.raw_objects (run_id, source, url, fetched_at, bytes, sha256,"
            " object_key) values (%s, 'wa-wslws', %s, now() + make_interval(hours => %s), %s,"
            " sha256(%s), 'raw/x')",
            (run_id, url, hours, len(body), body),
        )

    feed = (
        "https://wslwebservices.leg.wa.gov/LegislationService.asmx/"
        f"{k23.FEED_METHOD}?biennium=2025-26&beginDate=2026-02-11&endDate=2026-02-12"
    )
    meetings = "https://wslwebservices.leg.wa.gov/CommitteeMeetingService.asmx/GetCommitteeMeetings"
    first, second = run(), run()
    fetched(first, feed, b"a", 10)
    fetched(second, feed, b"b", 11)
    fetched(second, meetings + "?new=1", b"c", 11)
    assert k23.run_payloads_changed(reader, second) is None
    reader.rollback()
    fetched(first, meetings, b"d", 10)
    fetched(second, meetings, b"d", 11)
    assert k23.run_payloads_changed(reader, second) is False
    reader.rollback()
