"""K-793: compare both set-based reads with the original per-run event checks."""

from kestrel_ml.changes import CHANGED_SQL, QUIET_ADAPTERS, RUNS_SQL
from test_dashboards import OR_JUR, _connect
from test_dashboards import db as db  # noqa: F401

OLD_RUNS_SQL = """
select r.id, r.jurisdiction_id, r.kind, r.status, r.finished_at
  from ingest.runs r
 where (r.finished_at >= %s or r.finished_at is null)
   and (r.jurisdiction_id is not null or not (r.adapter = any(%s::text[])))
   and ((r.kind <> 'live' and r.finished_at >= %s)
        or (r.kind = 'live' and (r.status = 'running' or r.finished_at >= %s)
            and exists (select from core.bill_events e where e.run_id = r.id)))
"""

OLD_CHANGED_SQL = """
select exists (
  select from ingest.runs r
   where (r.jurisdiction_id = any(%s::text[])
          or (r.jurisdiction_id is null and not (r.adapter = any(%s::text[]))))
     and ((r.kind <> 'live' and r.finished_at >= %s)
          or (r.kind = 'live' and (r.status = 'running' or r.finished_at >= %s)
              and exists (select from core.bill_events e where e.run_id = r.id)))
)
"""


def test_event_runs_match_correlated_reads(db: str) -> None:  # noqa: F811
    conn = _connect(db, "kestrel")
    try:
        cur = conn.cursor()
        # Events use transaction time, before the floor even for a run finishing at it.
        cur.execute("select now() + interval '1 hour'")
        floor = cur.fetchone()[0]
        cur.execute(
            """
            insert into ingest.runs
              (adapter, jurisdiction_id, kind, status, finished_at, code_version)
            select adapter, jurisdiction_id, kind, status,
                   case when status <> 'running' then %s::timestamptz end, 'test'
              from (values
                ('test', 'active', 'live', 'running'),
                ('test', 'finished', 'live', 'succeeded'),
                ('test', 'empty', 'live', 'succeeded'),
                ('test', 'history', 'backfill', 'succeeded'),
                ('test', 'again', 'replay', 'succeeded'),
                ('bill-text', null, 'backfill', 'succeeded')
              ) as seed(adapter, jurisdiction_id, kind, status)
            returning id, jurisdiction_id
            """,
            (floor,),
        )
        runs = {jur: run_id for run_id, jur in cur.fetchall()}
        for jur in ("active", "finished"):
            for suffix in ("a", "b"):
                cur.execute(
                    "select core.record_event(b.id, 'action.added', %s, current_date, '{}', %s)"
                    " from core.bills b where b.jurisdiction_id = %s order by b.id limit 1",
                    (f"k793:{jur}:{suffix}", runs[jur], OR_JUR),
                )
        quiet = list(QUIET_ADAPTERS)
        params = (floor, quiet, floor, floor)
        cur.execute(OLD_RUNS_SQL, params)
        expected = sorted(cur.fetchall())
        cur.execute(RUNS_SQL, params)
        assert sorted(cur.fetchall()) == expected
        assert {row[0] for row in expected} & set(runs.values()) == {
            runs[jur] for jur in ("active", "finished", "history", "again")
        }
        for jur in ("active", "finished", "empty", "history", "again", "other"):
            scope = ([jur], quiet, floor, floor)
            cur.execute(OLD_CHANGED_SQL, scope)
            changed = cur.fetchone()[0]
            cur.execute(CHANGED_SQL, scope)
            assert cur.fetchone()[0] is changed
    finally:
        conn.close()
