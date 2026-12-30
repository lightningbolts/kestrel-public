"""Compare bounded reads with the pre-K-908 statements frozen in fixtures/k908."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from kestrel_ml.changes import load_change_log
from kestrel_ml.dashboards import law, maps, refresh, weeks
from kestrel_ml.dashboards.figures import VOTES, figure_session
from kestrel_ml.members import votes
from test_dashboards import TODAY, _connect, rows
from test_dashboards import db as map_db  # noqa: F401
from test_k594_law_counts import NOW
from test_k594_law_counts import ml as dashboard_db  # noqa: F401
from test_k708_member_reads import S25_EVENT_SQL, Recorder
from test_member_votes import S23, S25, WA, _su
from test_member_votes import db as db  # noqa: F401
from test_member_votes import ml as ml  # noqa: F401


def test_weekly_slots() -> None:
    slots = range(56)
    for day in range(7):
        assert sum(votes._rotation_due(i, day) for i in slots) == 8
    for i in slots:
        assert sum(votes._rotation_due(i, day) for day in range(7)) == 1


def run_votes(conn: Any) -> votes.VoteResult:
    result = votes.refresh_votes(conn)
    assert result is not None
    return result


def old(name: str) -> str:
    return (Path(__file__).parent / "fixtures" / "k908" / f"{name}.sql").read_text()


@pytest.mark.parametrize("reason", ["daily", "undated", "future", "weekly", "backfill", "replay"])
def test_rotation(db: str, ml: Any, reason: str, monkeypatch: pytest.MonkeyPatch) -> None:
    votes.refresh_votes(ml)
    _su(db, "update core.sessions set end_date = current_date - 32 where id = %s", (S23,))
    _su(
        db,
        "update ml.member_vote_refreshes set full_at = now() - interval '25 hours',"
        " history_at = now() - interval '7 days' where jurisdiction_id = %s",
        (WA,),
    )
    if reason == "undated":
        _su(db, "update core.sessions set end_date = null where id = %s", (S23,))
    if reason == "future":
        # Move the other session ahead of the open biennium, keeping its roll calls.
        _su(
            db,
            "update core.sessions set start_date = current_date + 10, end_date = null"
            " where id = %s",
            (S23,),
        )
    # Only WA has a previous-day history timestamp. Exercise both sides of its slot.
    rotation = votes._rotation_due
    monkeypatch.setattr(
        votes, "_rotation_due", lambda slot, day: rotation(slot, (slot + (reason != "weekly")) % 7)
    )
    if reason in ("backfill", "replay"):
        _su(
            db,
            "insert into ingest.runs (adapter, jurisdiction_id, kind, status, finished_at,"
            " code_version) values ('wa-wslws', %s, %s, 'succeeded', now(), 'test')",
            (WA, reason),
        )
    rec = Recorder(ml)
    votes.refresh_votes(rec)
    assert set(rec.sessions) == ({S25} if reason in ("daily", "undated", "future") else {S25, S23})
    assert WA in run_votes(ml).unchanged


@pytest.mark.parametrize("parent", [S25, None])
def test_open_special_session(
    db: str, ml: Any, monkeypatch: pytest.MonkeyPatch, parent: str | None
) -> None:
    # Reuse the older fixture's bills and roll calls as a special session of this biennium.
    _su(
        db,
        "update core.sessions set kind = 'special', parent_id = %s,"
        " start_date = current_date - 2, end_date = null where id = %s",
        (parent, S23),
    )
    votes.refresh_votes(ml)
    monkeypatch.setattr(votes, "_rotation_due", lambda slot, day: False)
    _su(
        db,
        "update ml.member_vote_refreshes set full_at = now() - interval '25 hours'"
        " where jurisdiction_id = %s",
        (WA,),
    )
    nightly = Recorder(ml)
    votes.refresh_votes(nightly)
    assert set(nightly.sessions) == {S25, S23}

    _su(db, S25_EVENT_SQL.replace(S25, S23))
    hourly = Recorder(ml)
    votes.refresh_votes(hourly)
    assert set(hourly.sessions) == {S23}


@pytest.mark.parametrize("other_start, expected", [("2025-01-12", S25), ("2025-01-14", S23)])
def test_short_identifier_uses_first_action(
    db: str, ml: Any, other_start: str, expected: str
) -> None:
    votes.refresh_votes(ml)
    _su(db, "update core.sessions set start_date = null, identifier = '119' where id = %s", (S25,))
    _su(
        db,
        """insert into core.bill_actions (bill_id, ordinal, acted_on, description, action_hash)
        values ('00000000-0000-7000-8000-00000000b001', 1, '2025-01-13', 'Filed', 'x')""",
    )
    _su(
        db,
        "update ml.member_vote_refreshes set full_at = now() - interval '25 hours'"
        " where jurisdiction_id = %s",
        (WA,),
    )
    # Bracket the first action by one day on either side with the competing session.
    _su(
        db,
        "update core.sessions set start_date = %s, end_date = current_date - 90 where id = %s",
        (other_start, S23),
    )
    log = load_change_log(ml, "ml.member_vote_refreshes")
    assert votes.sessions_to_count(ml, log, WA) == {expected}


@pytest.mark.parametrize("before_floor", [False, True])
def test_changed_archived_session_counts_hourly(
    db: str, ml: Any, monkeypatch: pytest.MonkeyPatch, before_floor: bool
) -> None:
    # A live change to an archived session is recounted at once, not on its weekly slot.
    votes.refresh_votes(ml)
    if before_floor:
        _su(
            db,
            "update ml.member_vote_refreshes set refreshed_at = now() - interval '27 hours'"
            " where jurisdiction_id = %s",
            (WA,),
        )
    _su(db, "update core.sessions set end_date = current_date - 400 where id = %s", (S23,))
    monkeypatch.setattr(votes, "_rotation_due", lambda slot, day: False)
    _su(db, S25_EVENT_SQL.replace(S25, S23))
    hourly = Recorder(ml)
    votes.refresh_votes(hourly)
    assert set(hourly.sessions) == ({S23, S25} if before_floor else {S23})


def test_history_retry(db: str, ml: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    votes.refresh_votes(ml)
    _su(db, "update core.sessions set end_date = null where id = %s", (S23,))
    _su(
        db,
        "update ml.member_vote_refreshes set full_at = now() - interval '25 hours',"
        " history_at = null where jurisdiction_id = %s",
        (WA,),
    )
    monkeypatch.setattr(votes, "_rotation_due", lambda slot, day: True)

    with monkeypatch.context() as patch:
        patch.setattr(
            votes, "COUNT_SQL", "select 1/0, %s::uuid[], %s::uuid[], %s::text, %s::text, %s::text"
        )
        assert run_votes(ml).failed == [WA]

    retries = rows(
        ml,
        "select jurisdiction_id from ml.vote_history_retries"
        " where retry_at between now() + interval '5 hours' and now() + interval '6 hours'",
    )
    assert [j for (j,) in retries] == [WA]
    recent = Recorder(ml)
    assert run_votes(recent).counted == [WA]
    assert set(recent.sessions) == {S25}
    assert WA in run_votes(ml).unchanged

    # Even after the weekly slot, retry the missed history and clear the delay.
    monkeypatch.setattr(votes, "_rotation_due", lambda slot, day: False)
    expire = (
        "update ml.vote_history_retries set retry_at = now() - interval '1 minute'"
        " where jurisdiction_id = %s"
    )
    with monkeypatch.context() as patch:
        patch.setattr(
            votes, "COUNT_SQL", "select 1/0, %s::uuid[], %s::uuid[], %s::text, %s::text, %s::text"
        )
        for attempt, hours in enumerate((12, 24, 168, 168), start=2):
            _su(db, expire, (WA,))
            assert run_votes(ml).failed == [WA]
            assert rows(
                ml,
                "select attempts, round(extract(epoch from retry_at - now()) / 3600)::int"
                " from ml.vote_history_retries",
            ) == [[attempt, hours]]
            assert WA in run_votes(ml).unchanged
    _su(db, expire, (WA,))
    retry = Recorder(ml)
    votes.refresh_votes(retry)
    assert set(retry.sessions) == {S23, S25}
    assert rows(ml, "select jurisdiction_id from ml.vote_history_retries") == []
    assert WA in run_votes(ml).unchanged


def test_replay_finishes_after_log_load(db: str, ml: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    votes.refresh_votes(ml)
    _su(db, "update core.sessions set end_date = null where id = %s", (S23,))
    _su(
        db,
        "update ml.member_vote_refreshes set full_at = now() - interval '25 hours'"
        " where jurisdiction_id = %s",
        (WA,),
    )
    _su(
        db,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values ('wa-wslws', %s, 'replay', 'running', 'test')",
        (WA,),
    )

    def finish_replay(conn: Any, table: str) -> Any:
        log = load_change_log(conn, table)
        _su(
            db,
            "update ingest.runs set finished_at = now(), status = 'succeeded'"
            " where jurisdiction_id = %s and kind = 'replay' and status = 'running'",
            (WA,),
        )
        return log

    with monkeypatch.context() as patch:
        patch.setattr(votes, "load_change_log", finish_replay)
        recent = Recorder(ml)
        votes.refresh_votes(recent)
        assert set(recent.sessions) == {S25}
    replay = Recorder(ml)
    votes.refresh_votes(replay)
    assert set(replay.sessions) == {S23, S25}
    assert WA in run_votes(ml).unchanged


def test_law_and_weeks(dashboard_db: Any) -> None:  # noqa: F811
    conn = dashboard_db
    for jur, _, _ in law._legislatures(conn):
        params = law._params(NOW, jur)
        assert rows(conn, law.LAW_SQL, params) == rows(conn, old("law"), params)
    lo = weeks.first_week(TODAY)
    # The 2023 bills exercise the last_action_on cutoff, including bills with old actions.
    assert rows(
        conn,
        "select b.id from core.bills b join core.bill_actions a on a.bill_id = b.id"
        " where b.jurisdiction_id = %s and b.removed_at is null and b.last_action_on < %s"
        " and a.removed_at is null group by b.id having max(a.acted_on) < %s",
        (WA, lo, lo),
    )
    conn.cursor().execute(old("weeks"), (TODAY, WA, lo, TODAY, WA, lo, TODAY, WA, lo, TODAY, "wa"))
    query = "select (to_jsonb(w) - 'computed_at')::text from ml.dashboard_weeks w order by 1"
    expected = rows(conn, query)
    weeks.write_weeks(conn, "wa", WA, TODAY)
    assert expected and rows(conn, query) == expected


@pytest.fixture
def chamber(map_db: str) -> Iterator[Any]:  # noqa: F811
    _su(
        map_db,
        """
        insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)
        select b.id, '00000000-0000-7000-8000-000000000111', 'Member', 'cosponsor', 2
          from core.bills b where b.origin_chamber_id = 'us-lower'
        """,
    )
    conn = _connect(map_db, "kestrel_ml")
    try:
        yield conn
    finally:
        conn.close()


def test_map_scores(chamber: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    conn = chamber
    monkeypatch.setattr(maps, "SCORE_BATCH", 1)
    key = "us-lower-wa"
    session = "00000000-0000-7000-8000-000000000119"
    ch = "us-lower"
    spec = next(s for s in maps.map_specs(conn, TODAY) if s.key == key)
    maps.refresh_map(conn, spec, TODAY, True, True)
    for name, extra in (
        ("votes", (ch, ch)),
        ("cosponsors", (spec.bills_jurisdiction_id, TODAY, TODAY)),
    ):
        params = (key, TODAY, TODAY, session, *extra, ch)
        expected = rows(conn, old(name), params)
        cols = "chamber_id, grp, label, measure, value, bill_ids, person_ids, ord"
        if name == "votes":
            query = (
                f"select {cols} from ml.dashboard_figures where scope = %s"
                " and measure in ('unity','missed_rate')"
            )
            actual = rows(conn, query, (key,))
        else:
            query = f"""select {cols}, 'all' from ml.dashboard_figures
                         where scope = %s and measure = 'cosponsor_bipartisan'
                         union all select chamber_id, grp, label, measure, value, bill_ids,
                         null::uuid[], ord, bill_type from ml.dashboard_type_figures
                         where scope = %s and measure = 'cosponsor_bipartisan'"""
            actual = rows(conn, query, (key, key))
        assert expected and sorted(actual) == sorted(expected)


def test_missed_rate_without_unity(map_db: str, chamber: Any) -> None:  # noqa: F811
    _su(map_db, "update core.vote_casts set position = 'absent'")
    spec = next(s for s in maps.map_specs(chamber, TODAY) if s.key == "us-lower-wa")
    maps.refresh_map(chamber, spec, TODAY, True, True)
    session = figure_session(
        chamber, spec.bills_jurisdiction_id, TODAY, VOTES, chamber_id=spec.chamber_id
    )
    reasons = maps.score_reasons(chamber, spec, TODAY, session, None)
    assert "missed_rate" not in reasons
    assert reasons["unity"] == "no_party_majority"


def test_map_backoff(chamber: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def timeout(conn: Any, spec: maps.MapSpec, *args: Any) -> None:
        calls.append(spec.key)
        raise RuntimeError("statement timeout")

    monkeypatch.setattr(refresh, "refresh_map", timeout)
    refresh.refresh_all(chamber, today=TODAY)
    first = calls.copy()
    refresh.refresh_all(chamber, today=TODAY)
    assert first and calls == first
    for attempt, hours in enumerate((6, 12, 24, 168), 1):
        if attempt > 1:
            refresh.refresh_all(chamber, today=TODAY)
        retries = rows(
            chamber,
            "select scope, attempts, round(extract(epoch from retry_at - now()) / 3600)::int"
            " from ml.map_retries",
        )
        assert {tuple(row) for row in retries} == {(key, attempt, hours) for key in first}
        chamber.cursor().execute("update ml.map_retries set retry_at = now() - interval '1 hour'")
        chamber.commit()
    monkeypatch.undo()
    result = refresh.refresh_all(chamber, today=TODAY)
    assert sorted(result.maps) == sorted(first)
    assert rows(chamber, "select scope from ml.map_retries") == []
