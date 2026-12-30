"""K-708: the member jobs read and write only what changed (decision 0689).

* The voting-record count reads ingest.runs once per run, not once per legislature.
* Between daily full counts, a legislature changed only by live runs recounts only the sessions
  whose bills those runs recorded events on.
* A count writes only the rows that changed: an unchanged party break keeps its row, where the
  full delete and rewrite deleted 27 million of them in 2,360 counts.
* `python -m kestrel_ml.members` exits at once while another copy runs.
* Whatever it skips, the stored rows equal the live views.

Seeds: fixtures/members_seed.sql and fixtures/member_votes_seed.sql (test_member_votes).
"""

from __future__ import annotations

from typing import Any

import pytest
from kestrel_ml.members import votes
from kestrel_ml.members.refresh import JOB_LOCK_KEY, main
from kestrel_ml.members.votes import refresh_votes
from test_member_votes import (
    IAN,
    LIVE_SQL,
    LIVE_UNITY_SQL,
    S23,
    S25,
    STORED_SQL,
    STORED_UNITY_SQL,
    US,
    WA,
    _breaks,
    _rows,
    _su,
    _unity,
)
from test_member_votes import db as db  # noqa: F401 (the fixture)
from test_member_votes import ml as ml  # noqa: F401 (the fixture)
from test_members import _connect

# A cast with no run behind it on a 2025-26 roll call (as test_member_votes adds one).
IAN_CAST_SQL = f"""
insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote)
values ('00000000-0000-7000-8000-00000000f004', '{IAN}', 'Fox', 'nay', 'Independent')
"""

# A live run for Washington that recorded one event on a bill of the 2025-26 session.
S25_EVENT_SQL = f"""
with r as (
  insert into ingest.runs (adapter, jurisdiction_id, kind, status, finished_at, code_version)
  values ('wa-wslws', '{WA}', 'live', 'succeeded', now(), 'test') returning id
)
select core.record_event(b.id, 'vote.recorded', 'k708:' || b.id, current_date, '{{}}'::jsonb, r.id)
  from r, core.bills b
 where b.session_id = '{S25}'
 order by b.id limit 1
"""


class Recorder:
    """A connection whose cursors note every statement, and each count's sessions."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn
        self.statements: list[str] = []
        self.sessions: list[str] = []

    def cursor(self) -> Any:
        rec, real = self, self._conn.cursor()

        class _Cur:
            def execute(self, sql: str, args: Any = ()) -> Any:
                rec.statements.append(sql)
                if sql is votes.COUNT_SQL:
                    rec.sessions += list(args[0])
                return real.execute(sql, args) if args else real.execute(sql)

            def __getattr__(self, name: str) -> Any:
                return getattr(real, name)

        return _Cur()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


def _versions(conn: Any) -> dict[tuple[str, ...], str]:
    out: dict[tuple[str, ...], str] = {}
    for table, key in (
        ("member_party_breaks", "person_id::text, session_id::text, vote_id::text"),
        ("member_session_votes", "person_id::text, session_id::text"),
        ("member_party_unity", "person_id::text, session_id::text, chamber_id"),
    ):
        cur = conn.cursor()
        cur.execute(f"select {key}, xmin::text from ml.{table}")
        for row in cur.fetchall():
            out[(table, *row[:-1])] = row[-1]
    conn.commit()
    return out


def _matches_the_live_views(conn: Any) -> None:
    assert _rows(conn, STORED_SQL) == _rows(conn, LIVE_SQL)
    assert _unity(conn, STORED_UNITY_SQL) == _unity(conn, LIVE_UNITY_SQL)


def test_runs_are_read_once_per_run(db: str, ml: Any) -> None:  # noqa: F811
    refresh_votes(ml)
    _su(db, S25_EVENT_SQL)
    rec = Recorder(ml)
    again = refresh_votes(rec)
    assert again is not None and again.counted == [WA]
    # One read for every legislature; before K-708, one for each.
    reads = [s for s in rec.statements if "from ingest.runs r" in s and "core.bill_events" in s]
    assert len(reads) == 1


def test_only_the_sessions_with_events_are_recounted(db: str, ml: Any) -> None:  # noqa: F811
    refresh_votes(ml)
    # A cast added to a 2025-26 roll call, then a live run that recorded an event on that session.
    _su(db, IAN_CAST_SQL)
    _su(db, S25_EVENT_SQL)
    rec = Recorder(ml)
    again = refresh_votes(rec)
    assert again is not None and again.counted == [WA]
    # Before K-708 every Washington session was read again, 2023-24 too.
    assert set(rec.sessions) == {S25}
    _matches_the_live_views(ml)


def test_a_backfill_recounts_every_session(db: str, ml: Any) -> None:  # noqa: F811
    refresh_votes(ml)
    _su(
        db,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, finished_at,"
        " code_version) values ('wa-wslws', %s, 'backfill', 'succeeded', now(), 'test')",
        (WA,),
    )
    rec = Recorder(ml)
    assert refresh_votes(rec).counted == [WA]  # type: ignore[union-attr]
    assert set(rec.sessions) == {S25, S23}


def test_a_day_old_full_count_recounts_every_recent_session(db: str, ml: Any) -> None:  # noqa: F811
    """What changes with no event (a cast linked to a person later) waits a day at most, though
    events keep the legislature's count recent."""
    _su(db, "update core.sessions set end_date = current_date - 20 where id = %s", (S23,))
    refresh_votes(ml)
    _su(
        db,
        "update ml.member_vote_refreshes set full_at = now() - interval '25 hours'"
        " where jurisdiction_id = %s",
        (WA,),
    )
    _su(db, S25_EVENT_SQL)
    rec = Recorder(ml)
    assert refresh_votes(rec).counted == [WA]  # type: ignore[union-attr]
    assert set(rec.sessions) == {S25, S23}
    cur = ml.cursor()
    cur.execute(
        "select full_at > now() - interval '1 minute' from ml.member_vote_refreshes"
        " where jurisdiction_id = %s",
        (WA,),
    )
    assert cur.fetchone()[0] is True
    ml.commit()


def test_an_unchanged_row_is_not_written_again(ml: Any) -> None:  # noqa: F811
    refresh_votes(ml)
    before = _versions(ml)
    breaks = _breaks(ml)
    assert breaks and before
    refresh_votes(ml, everything=True)
    # Same rows, none written again: before K-708 every count deleted its legislature's rows
    # and inserted them again.
    assert _breaks(ml) == breaks
    assert _versions(ml) == before
    _matches_the_live_views(ml)


def test_a_changed_row_is_written_and_a_gone_one_deleted(db: str, ml: Any) -> None:  # noqa: F811
    refresh_votes(ml)
    breaks = _breaks(ml)
    assert breaks
    # The roll call behind a break is removed, and a cast is added elsewhere in the session.
    (person, session, vote) = sorted(breaks)[0]
    _su(db, "update core.votes set removed_at = now() where id = %s", (vote,))
    _su(db, IAN_CAST_SQL)
    refresh_votes(ml, everything=True)
    assert (person, session, vote) not in _breaks(ml)
    _matches_the_live_views(ml)


def test_the_job_exits_while_another_runs(
    db: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("KESTREL_ML_DATABASE_URL", raising=False)
    monkeypatch.setenv("KESTREL_DB_NAME", db)
    other = _connect(db, "kestrel_ml")
    try:
        other.cursor().execute("select pg_advisory_lock(%s)", (JOB_LOCK_KEY,))
        other.commit()
        assert main([]) == 0
        cur = other.cursor()
        cur.execute(
            "select (select count(*) from ml.member_activity),"
            " (select count(*) from ml.member_vote_refreshes)"
        )
        assert cur.fetchone() == [0, 0]
        other.commit()
    finally:
        other.close()
    # Once it ends, the next job runs.
    assert main([]) == 0
    conn = _connect(db, "kestrel_ml")
    try:
        cur = conn.cursor()
        cur.execute("select count(*) from ml.member_vote_refreshes")
        assert cur.fetchone()[0] == 2  # Washington and the U.S.
    finally:
        conn.close()


def test_the_us_is_untouched_by_a_washington_event(db: str, ml: Any) -> None:  # noqa: F811
    refresh_votes(ml)
    _su(db, S25_EVENT_SQL)
    again = refresh_votes(ml)
    assert again is not None and US in again.unchanged
