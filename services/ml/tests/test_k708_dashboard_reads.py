"""K-708: the dashboard job reads and writes only what changed (decision 0689).

* It reads ingest.runs once per run, not once per scope, and that read uses runs_finished.
* A recount writes only the figures that changed: a figure that comes out the same keeps its row.
* With no vote recorded since the last count that day, the vote figures are kept, and no
  statement reads core.vote_casts.
* Whatever it keeps or skips, the stored rows equal those of a count from nothing.

Seeds: the K-11 and K-51 seeds (test_dashboards.SEEDS).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from kestrel_ml.changes import QUIET_ADAPTERS, RUNS_SQL, ChangeLog
from kestrel_ml.dashboards.refresh import refresh_all
from test_dashboards import OR_JUR, TODAY, _connect, rows
from test_dashboards import db as db  # noqa: F401 (the fixture)
from test_dashboards import ml as ml  # noqa: F401 (the fixture)

US_JUR = "ocd-jurisdiction/country:us/government"
WA_JUR = "ocd-jurisdiction/country:us/state:wa/government"


class Recorder:
    """A connection whose cursors note every statement they run."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn
        self.statements: list[str] = []

    def cursor(self) -> Any:
        rec, real = self, self._conn.cursor()

        class _Cur:
            def execute(self, sql: str, args: Any = ()) -> Any:
                rec.statements.append(sql)
                return real.execute(sql, args) if args else real.execute(sql)

            def __getattr__(self, name: str) -> Any:
                return getattr(real, name)

        return _Cur()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


def vote_counts(statements: list[str]) -> list[str]:
    """The figure writes that read casts: party unity and the maps' vote scores. (A map's reasons
    for a missing score also look for casts, but write no figure.)"""
    return [
        s
        for s in statements
        if "vote_casts" in s
        and ("insert into ml.dashboard_figures" in s or "insert into pg_temp.map_votes" in s)
    ]


def runs_reads(statements: list[str]) -> int:
    """Statements that ask ingest.runs which runs changed a count (CHANGED_SQL or RUNS_SQL)."""
    return sum(1 for s in statements if "from ingest.runs r" in s and "core.bill_events" in s)


def event_run(db: str, jurisdiction: str, event_type: str = "action.added") -> None:  # noqa: F811
    """A finished live run that recorded one event of `event_type` on a bill of `jurisdiction`."""
    su = _connect(db, "kestrel")
    try:
        cur = su.cursor()
        cur.execute(
            "insert into ingest.runs (adapter, jurisdiction_id, kind, status, finished_at,"
            " code_version) values ('test', %s, 'live', 'succeeded', now(), 'test') returning id",
            (jurisdiction,),
        )
        run_id = cur.fetchone()[0]
        cur.execute(
            "select core.record_event(b.id, %s, 'k708:' || %s || b.id, current_date, '{}'::jsonb,"
            " %s) from core.bills b where b.jurisdiction_id = %s order by b.id limit 1",
            (event_type, event_type, run_id, jurisdiction),
        )
        assert cur.fetchone() is not None
        su.commit()
    finally:
        su.close()


def snapshot(conn: Any) -> dict[str, list[tuple[Any, ...]]]:
    """Every stored dashboard row, without the times it was written."""
    return {
        "figures": rows(
            conn,
            "select id::text, scope, panel, chamber_id, grp, label, measure, value,"
            " bill_ids::text, person_ids::text, ord from ml.dashboard_figures order by 1",
        ),
        "type_figures": rows(
            conn,
            "select id::text, scope, panel, bill_type, chamber_id, grp, label, measure, value,"
            " bill_ids::text, ord from ml.dashboard_type_figures order by 1",
        ),
        "panels": rows(
            conn,
            "select scope, panel, jurisdiction_id, session_id::text, sources::text, facts::text"
            " from ml.dashboard_panels order by 1, 2",
        ),
        "shapes": rows(
            conn,
            "select map_key, district_id::text, members::text, figures::text,"
            " type_figures::text from ml.district_shapes order by 1, 2",
        ),
    }


def from_nothing(conn: Any) -> dict[str, list[tuple[Any, ...]]]:
    """The rows a count from nothing gives: every panel deleted, then every scope counted."""
    cur = conn.cursor()
    cur.execute("delete from ml.dashboard_panels")
    cur.execute("delete from ml.dashboard_refreshes")
    conn.commit()
    refresh_all(conn, today=TODAY, everything=True)
    return snapshot(conn)


def versions(conn: Any) -> dict[str, str]:
    """Each figure row's xmin: it changes when the row is written again."""
    return dict(
        rows(conn, "select id::text, xmin::text from ml.dashboard_figures")
        + rows(conn, "select id::text, xmin::text from ml.dashboard_type_figures")
    )


def test_runs_are_read_once_per_run(db: str, ml: Any) -> None:  # noqa: F811
    first = refresh_all(ml, today=TODAY)
    assert len(first.dashboards) >= 2 and first.maps
    event_run(db, OR_JUR)
    rec = Recorder(ml)
    again = refresh_all(rec, today=TODAY)
    assert again.dashboards == ["or"]
    # One read for the whole run; before K-708, one for every scope counted today.
    assert runs_reads(rec.statements) == 1


def test_the_runs_read_uses_the_finish_time_index(ml: Any) -> None:  # noqa: F811
    cur = ml.cursor()
    # The seed holds a handful of runs, so the planner would scan them all; production holds
    # every run since the start. Forbid the scan to see the index the read can use.
    cur.execute("set local enable_seqscan = off")
    since = datetime(2026, 12, 1, tzinfo=UTC)
    cur.execute("explain (format json) " + RUNS_SQL, (since, list(QUIET_ADAPTERS), since, since))
    plan = str(cur.fetchone()[0])
    ml.rollback()
    assert "runs_finished" in plan, plan


def test_change_log_answers_as_the_per_scope_query(db: str, ml: Any) -> None:  # noqa: F811
    """The log read once gives the per-scope answer of decision 0373 for each case it covers."""
    from kestrel_ml.changes import changed_since

    cur = ml.cursor()
    cur.execute("select now() - interval '1 minute'")
    since = cur.fetchone()[0]
    ml.commit()
    event_run(db, OR_JUR)
    su = _connect(db, "kestrel")
    try:
        su.cursor().execute(
            "insert into ingest.runs (adapter, jurisdiction_id, kind, status, finished_at,"
            " code_version) values ('test', %s, 'backfill', 'succeeded', now(), 'test'),"
            " ('bill-text', null, 'backfill', 'succeeded', now(), 'test'),"
            " ('test', %s, 'live', 'succeeded', now(), 'test')",
            (WA_JUR, US_JUR),
        )
        su.commit()
    finally:
        su.close()
    log = ChangeLog.load(ml, since)
    for jurs in ([OR_JUR], [WA_JUR], [US_JUR], [OR_JUR, US_JUR], ["nowhere"]):
        assert log.changed_since(ml, jurs, since) == changed_since(ml, jurs, since), jurs
    ml.rollback()


def test_an_unchanged_figure_is_not_written_again(ml: Any) -> None:  # noqa: F811
    refresh_all(ml, today=TODAY)
    before = versions(ml)
    stored = snapshot(ml)
    assert before
    refresh_all(ml, today=TODAY, everything=True)
    # Same rows, and not one written again: before K-708 each recount deleted every figure and
    # inserted it again.
    assert snapshot(ml)["figures"] == stored["figures"]
    assert snapshot(ml)["type_figures"] == stored["type_figures"]
    assert versions(ml) == before


def test_a_recount_after_a_change_equals_a_count_from_nothing(
    db: str,  # noqa: F811
    ml: Any,  # noqa: F811
) -> None:
    refresh_all(ml, today=TODAY)
    # A Washington bill passes and a new one is introduced, with the event that announces it.
    su = _connect(db, "kestrel")
    try:
        cur = su.cursor()
        cur.execute(
            "update core.bills set stage = 'enacted', last_action_on = %s"
            " where id = (select id from core.bills where jurisdiction_id = %s"
            "             and removed_at is null order by id limit 1)",
            (TODAY, WA_JUR),
        )
        cur.execute(
            "update core.bills set removed_at = now()"
            " where id = (select id from core.bills where jurisdiction_id = %s"
            "             and removed_at is null order by id desc limit 1)",
            (WA_JUR,),
        )
        su.commit()
    finally:
        su.close()
    event_run(db, WA_JUR)
    again = refresh_all(ml, today=TODAY)
    assert "wa" in again.dashboards
    assert snapshot(ml) == from_nothing(ml)


def test_vote_figures_are_kept_when_no_vote_was_recorded(db: str, ml: Any) -> None:  # noqa: F811
    refresh_all(ml, today=TODAY)
    stored_votes = rows(
        ml,
        "select count(*) from ml.dashboard_figures where panel = 'unity'"
        " or (panel = 'district_map' and measure in ('unity', 'missed_rate'))",
    )[0][0]
    assert stored_votes > 0, "the seed has vote figures"
    # A new action moves its bill to the top of every list it is in, vote figures included.
    su = _connect(db, "kestrel")
    try:
        su.cursor().execute(
            "update core.bills set last_action_on = %s where id in ("
            " select v.bill_id from core.votes v join core.sessions s on s.id = v.session_id"
            " where v.bill_id is not null order by v.bill_id desc limit 1)",
            (TODAY,),
        )
        su.commit()
    finally:
        su.close()
    for jur in (WA_JUR, US_JUR):
        event_run(db, jur)
    rec = Recorder(ml)
    again = refresh_all(rec, today=TODAY)
    assert {"wa", "us"} <= set(again.dashboards) and again.maps
    # No count read a cast: the vote figures were kept.
    assert vote_counts(rec.statements) == []
    assert snapshot(ml) == from_nothing(ml)


def test_a_recorded_vote_recounts_the_vote_figures(db: str, ml: Any) -> None:  # noqa: F811
    refresh_all(ml, today=TODAY)
    # The seed's floor roll calls are Congress's: its unity panel and the U.S. House map's scores.
    event_run(db, US_JUR, "vote.recorded")
    rec = Recorder(ml)
    again = refresh_all(rec, today=TODAY)
    assert "us" in again.dashboards and "us-lower-wa" in again.maps
    assert vote_counts(rec.statements)
    assert snapshot(ml) == from_nothing(ml)


@pytest.mark.parametrize("kind", ["backfill", "replay"])
def test_a_backfill_recounts_the_vote_figures(db: str, ml: Any, kind: str) -> None:  # noqa: F811
    """A backfill records no events (rule 5), so it may have changed any vote."""
    refresh_all(ml, today=TODAY)
    su = _connect(db, "kestrel")
    try:
        su.cursor().execute(
            "insert into ingest.runs (adapter, jurisdiction_id, kind, status, finished_at,"
            " code_version) values ('test', %s, %s, 'succeeded', now(), 'test')",
            (WA_JUR, kind),
        )
        su.commit()
    finally:
        su.close()
    rec = Recorder(ml)
    refresh_all(rec, today=TODAY)
    assert vote_counts(rec.statements)
