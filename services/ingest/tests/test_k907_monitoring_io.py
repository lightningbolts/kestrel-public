"""Monitoring history and overlapping collection windows (decision 0808)."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.benchmark.collect import collect
from kestrel_ingest.health.check import BILL_DATA_SQL, SNAPSHOT_SQL, bill_sources, read_states
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.reference import ensure_wa
from wa_wslws.conftest import HOST, scratch_db  # noqa: F401

# Frozen before K-907.
OLD_SNAPSHOT_SQL = """
with p as (select %s::timestamptz as now, %s::int as recent),
live as (
  select adapter, coalesce(jurisdiction_id, '') as jurisdiction_id, status, started_at,
         finished_at, errors
  from ingest.runs where kind = 'live' and adapter <> 'worker-deploy'  -- its own rule (0497)
), agg as (
  select adapter, jurisdiction_id,
         max(finished_at) filter (where status = 'succeeded') as last_success,
         max(started_at) as last_started,
         count(*) filter (where status in ('failed', 'partial')
                            and started_at > (select now from p) - interval '24 hours')::int
           as failed_runs_24h
  from live group by 1, 2
), keys as (
  select adapter, jurisdiction_id from agg
  union select adapter, jurisdiction_id from ingest.freshness_targets
  where adapter <> 'bill-data'  -- its own query (decision 0303)
)
select k.adapter, k.jurisdiction_id, t.target, coalesce(t.in_session_only, false),
       exists (
         select 1 from core.sessions s join core.jurisdictions j on j.id = s.jurisdiction_id
         where s.jurisdiction_id = k.jurisdiction_id
           and s.start_date <= ((select now from p) at time zone j.timezone)::date
           and (s.end_date is null
                or s.end_date >= ((select now from p) at time zone j.timezone)::date)
           -- a session with a dated regular child counts only through its children (decision 0107)
           and not exists (select 1 from core.sessions c
                           where c.parent_id = s.id and c.kind = 'regular'
                             and c.start_date is not null)
       ) as in_session,
       a.last_success, a.last_started, coalesce(a.failed_runs_24h, 0),
       (select coalesce(array_agg(x.status order by x.started_at desc), '{}')
          from (select status, started_at from ingest.runs l
                where l.kind = 'live' and l.adapter <> 'worker-deploy'
                  and l.adapter = k.adapter
                  and coalesce(l.jurisdiction_id, '') = k.jurisdiction_id
                  and l.status <> 'running'
                order by started_at desc limit 2) x) as last_two,
       (select coalesce(jsonb_agg(jsonb_build_object('started_at', f.started_at,
                                                     'finished_at', f.finished_at,
                                                     'status', f.status)
                                  order by f.started_at desc), '[]'::jsonb)
          from (select status, started_at, finished_at from ingest.runs l
                where l.kind = 'live' and l.adapter <> 'worker-deploy'
                  and l.adapter = k.adapter
                  and coalesce(l.jurisdiction_id, '') = k.jurisdiction_id
                  and l.status in ('failed', 'partial')
                  and l.started_at > (select now from p) - interval '24 hours'
                order by started_at desc limit (select recent from p)) f) as recent_failures,
       (select l.errors -> 0 ->> 'error' from ingest.runs l
          where l.kind = 'live' and l.adapter <> 'worker-deploy'
            and l.adapter = k.adapter
            and coalesce(l.jurisdiction_id, '') = k.jurisdiction_id
            and l.status in ('failed', 'partial') and jsonb_array_length(l.errors) > 0
          order by started_at desc limit 1) as last_error,
       coalesce(h.stale_checks, 0)
from keys k
left join agg a using (adapter, jurisdiction_id)
left join ingest.freshness_targets t using (adapter, jurisdiction_id)
left join ingest.adapter_health h using (adapter, jurisdiction_id)
order by 1, 2
"""

OLD_BILL_DATA_SQL = """
with p as (select %s::timestamptz as now, %s::text[] as sources),
j as (
  select t.jurisdiction_id as id, t.target,
         ((select now from p) at time zone coalesce(jj.timezone, 'UTC'))::date as today
  from ingest.freshness_targets t
  left join core.jurisdictions jj on jj.id = t.jurisdiction_id
  where t.adapter = 'bill-data'
), fetches as (
  -- A fetch from the legislature: any run of a bill source, first loads included, except
  -- Open States backfills, which read the bulk dump (decision 0303).
  select r.jurisdiction_id,
         max(r.finished_at) filter (where r.status in ('succeeded', 'partial')
                                      and r.finished_at <= p.now) as last_fetch,
         max(r.started_at) as last_started
  from ingest.runs r, p
  where r.jurisdiction_id in (select id from j)
    and (r.adapter = any(p.sources) or (r.adapter = 'openstates' and r.kind = 'live'))
    and r.kind in ('live', 'backfill')
  group by r.jurisdiction_id
)
select j.id, j.target, j.today,
       exists (
         select 1 from core.sessions s where s.jurisdiction_id = j.id
           and s.start_date <= j.today and (s.end_date is null or s.end_date >= j.today)
           and not exists (select 1 from core.sessions c
                           where c.parent_id = s.id and c.kind = 'regular'
                             and c.start_date is not null)
       ) as in_session,
       f.last_fetch, f.last_started,
       -- Dated on or before the jurisdiction's own today: an effective date or a scheduled
       -- hearing never makes a state look current.
       (select max(b.last_action_on) from core.bills b
          where b.jurisdiction_id = j.id and b.last_action_on <= j.today) as newest_action,
       coalesce((select h.stale_checks from ingest.adapter_health h
                 where h.adapter = 'bill-data' and h.jurisdiction_id = j.id), 0)
from j left join fetches f on f.jurisdiction_id = j.id
order by 1
"""


@pytest.fixture
def db(scratch_db: str) -> Iterator[Any]:  # noqa: F811
    connection = pg8000.dbapi.connect(
        host=HOST, database=scratch_db, user="kestrel", password="kestrel"
    )
    try:
        yield connection
    finally:
        connection.close()


def test_snapshot_matches_original(db: Any) -> None:
    now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    cur = db.cursor()
    cur.execute("""insert into ingest.freshness_targets (adapter,target)
                   values ('target-only','1 hour')""")
    for adapter, jid, status, hours in [
        ("dormant", WA, "succeeded", 120 * 24),
        ("global", None, "succeeded", 48),
        ("global", None, "failed", 25),
        ("global", "", "failed", 24),
        ("global", None, "partial", 23),
        ("global", "", "failed", 3),
        ("global", None, "failed", 2),
        ("global", None, "running", 1),
        ("worker-deploy", None, "running", 0),
    ]:
        start = now - timedelta(hours=hours)
        end = None if status == "running" else start + timedelta(minutes=1)
        cur.execute(
            """insert into ingest.runs
            (adapter,jurisdiction_id,kind,status,started_at,finished_at,code_version,errors)
            values (%s,%s,'live',%s,%s,%s,'test',%s::jsonb)""",
            (adapter, jid, status, start, end, '[{"error":"timeout"}]' if hours == 25 else "[]"),
        )
    cur.execute(OLD_SNAPSHOT_SQL, (now, 2))
    columns, rows = cur.description, cur.fetchall()
    cur.execute(SNAPSHOT_SQL, (now, 2))
    assert cur.description == columns
    assert cur.fetchall() == rows


def test_old_success_and_bill_fetches(db: Any) -> None:
    now = datetime.now(UTC)
    cur = db.cursor()
    cur.execute(
        """insert into ingest.freshness_targets (adapter,jurisdiction_id,target)
                   values ('bill-data',%s,'2 days') on conflict do nothing""",
        (WA,),
    )
    for adapter, kind, status, days in [
        ("old-only", "live", "succeeded", 120),
        ("wa-wslws", "live", "succeeded", 100),
        ("openstates", "live", "succeeded", 4),
        ("wa-wslws", "backfill", "partial", 3),
        ("openstates", "backfill", "succeeded", 1),
        ("wa-wslws", "live", "failed", 2),
        ("wa-wslws", "replay", "succeeded", 0),
        ("wa-wslws", "backfill", "succeeded", -1),
    ]:
        end = now - timedelta(days=days)
        cur.execute(
            """insert into ingest.runs
            (adapter,jurisdiction_id,kind,status,started_at,finished_at,code_version)
            values (%s,%s,%s,%s,%s,%s,'test')""",
            (adapter, WA, kind, status, min(end, now) - timedelta(minutes=1), end),
        )
        params = (now, ["wa-wslws"])
        cur.execute(OLD_BILL_DATA_SQL, params)
        columns, expected = cur.description, cur.fetchall()
        cur.execute(BILL_DATA_SQL, (now, bill_sources()))
        assert cur.description == columns
        assert cur.fetchall() == expected
    states = {(s.adapter, s.jurisdiction_id): s for s in read_states(db, now)}
    assert states["old-only", WA].last_success == now - timedelta(days=120)
    assert states["wa-wslws", WA].last_success == now - timedelta(days=100)


def test_bill_sources() -> None:
    sources = json.loads(bill_sources())
    assert sources[WA] == "wa-wslws"
    assert sources["ocd-jurisdiction/country:us/government"] == "govinfo-billstatus"
    assert "openstates" not in sources.values()


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[3] / "packages/schema/drizzle").exists(),
    reason="open-core mode: requires app schema",
)
def test_refresh_schedule() -> None:
    cron = Path(__file__).resolve().parents[3] / "infra/cron/crontab"
    runs = [
        line.split()
        for line in cron.read_text().splitlines()
        if "kestrel_ingest.benchmark refresh" in line
    ]
    assert {tuple(r[:5]): int(r[r.index("--collect-days") + 1]) for r in runs} == {
        ("4-59/15", "*", "*", "*", "*"): 2,
        ("11", "4", "*", "*", "*"): 14,
    }


@pytest.mark.parametrize("delay_days", [1, 3])
@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[3] / "packages/schema/drizzle").exists(),
    reason="open-core mode: requires app schema",
)
def test_late_delivery(db: Any, delay_days: int) -> None:
    ensure_wa(db, "2025-2026")
    cur = db.cursor()
    cur.execute(
        """insert into core.bills
        (jurisdiction_id,session_id,bill_type,base_number,identifier,title,stage,
         content_hash,changed_at)
        select jurisdiction_id,id,'HB',1104,'HB 1104','Test','introduced','x',now()
        from core.sessions where jurisdiction_id=%s and identifier='2025-2026' returning id""",
        (WA,),
    )
    bill = cur.fetchone()[0]
    cur.execute(
        """insert into ingest.runs(adapter,jurisdiction_id,kind,code_version)
        values ('wa-wslws',%s,'live','test') returning id""",
        (WA,),
    )
    run = cur.fetchone()[0]
    cur.execute(
        """insert into ingest.raw_objects(run_id,source,url,bytes,sha256,object_key)
        values (%s,'wa-wslws','https://example.test',1,decode('ab','hex'),'test') returning id""",
        (run,),
    )
    raw = cur.fetchone()[0]
    cur.execute(
        """insert into core.bill_actions
        (bill_id,ordinal,acted_on,description,action_hash,occurrence,raw_object_id)
        values (%s,2,current_date,'Reading',decode('abcd','hex'),2,%s)""",
        (bill, raw),
    )
    cur.execute(
        """select core.record_event(%s,'action.added','abcd:2',current_date,'{}',%s),
                   now()""",
        (bill, run),
    )
    event, detected = cur.fetchone()
    assert collect(db, detected - timedelta(days=2)) == 1
    cur.execute("""insert into app.users(auth_user_id,email)
        values (gen_random_uuid(),'k907@example.test') returning id""")
    user = cur.fetchone()[0]
    cur.execute(
        """insert into app.workspaces(slug,name,created_by)
        values ('k907','K907',%s) returning id""",
        (user,),
    )
    workspace = cur.fetchone()[0]
    cur.execute(
        """insert into app.alert_rules
        (workspace_id,user_id,scope,event_types,channel,cadence)
        values (%s,%s,'{}','{action.added}','in_app','instant') returning id""",
        (workspace, user),
    )
    rule = cur.fetchone()[0]
    sent = detected + timedelta(days=delay_days)
    cur.execute(
        """insert into app.deliveries
        (workspace_id,rule_id,user_id,event_id,channel,status,sent_at)
        values (%s,%s,%s,%s,'in_app','sent',%s)""",
        (workspace, rule, user, event, sent),
    )
    later = sent + timedelta(minutes=15)
    if delay_days > 2:
        assert collect(db, later - timedelta(days=2)) == 0
        cur.execute("select delivered_at from ingest.latency_samples where event_id=%s", (event,))
        assert cur.fetchone()[0] is None
        assert collect(db, later - timedelta(days=14)) == 1
    else:
        assert collect(db, later - timedelta(days=2)) == 1
    cur.execute("select delivered_at from ingest.latency_samples where event_id=%s", (event,))
    assert cur.fetchone()[0] == sent
    cur.execute("select raw_object_id from ingest.latency_samples where event_id=%s", (event,))
    assert cur.fetchone()[0] == raw
    # Older evidence is picked up only on the daily pass. A noncanonical suffix
    # must not resolve to the second occurrence.
    cur.execute(
        "select core.record_event(%s,'action.added','abcd:02',current_date,'{}',%s)",
        (bill, run),
    )
    other = cur.fetchone()[0]
    later = detected + timedelta(days=13)
    assert collect(db, later - timedelta(days=2)) == 0
    assert collect(db, later - timedelta(days=14)) == 1
    cur.execute("select raw_object_id from ingest.latency_samples where event_id=%s", (other,))
    assert cur.fetchone()[0] is None
