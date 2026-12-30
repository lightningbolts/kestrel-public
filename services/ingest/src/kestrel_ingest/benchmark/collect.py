"""Reconcile a detection window, including delivery and probe evidence arriving later."""

import json
import xml.etree.ElementTree as ET
from datetime import datetime
from functools import lru_cache
from typing import Any

from kestrel_ingest import hooks
from kestrel_ingest.pipeline.raw_store import RawStore

from .feeds import Clocks, fields, observations

# Only an original early announcement shares the early sample. A subsequent
# correction is a separate event. Never pick an arbitrary file from a multi-file run.
_COLLECT_TEMPLATE = r"""
with window_events as (
 select e.*,k.dedupe_key,
        original.id early_id
 from core.bill_events e join core.event_keys k on k.id=e.event_id
 left join core.early_actions original
   on original.id=(e.payload->>'early_action_id')::uuid and original.bill_id=e.bill_id
   and original.first_run_id=e.run_id and starts_with(k.dedupe_key,'early:')
   and e.type='action.added'
 where e.detected_at>=coalesce(%s::timestamptz,'-infinity')
), events as (
 select e.event_id,e.bill_id,e.type,e.occurred_on,e.detected_at,e.payload,e.run_id,
        e.dedupe_key,e.early_id from window_events e
 union all
 select null,h.bill_id,'action.added',h.acted_on,h.detected_at,'{}',h.first_run_id,
        null,h.id from core.early_actions h
 where h.detected_at>=coalesce(%s::timestamptz,'-infinity')
 and not h.announced and not exists(select 1 from window_events e where e.early_id=h.id)
), deliveries as (
 __DELIVERIES_CTE__
), evidence as (
 select e.*,b.jurisdiction_id,coalesce(h.source,r.adapter) adapter,
        coalesce(h.detected_at,e.detected_at) detected,
        coalesce(h.source_ref,e.payload->>'source_ref',e.dedupe_key) ref,
        coalesce((e.payload->>'raw_object_id')::bigint,h.raw_object_id,
                 a.raw_object_id,v.raw_object_id,b.raw_object_id) raw_id,
        v.voted_at,
        case when r.adapter='wa-wslws' and e.type='action.added'
          then concat('wa:',s.identifier,':',b.bill_type,':',b.base_number,':',e.occurred_on,':',
                 lower(regexp_replace(trim(e.payload->>'description'),'\s+',' ','g'))) end wa,
        case when r.adapter='wa-wslws' and e.type in ('action.added','bill.introduced')
          then concat(':',b.bill_type,':',b.base_number,':') end wa_bill
 from events e join core.bills b on b.id=e.bill_id
 join core.sessions s on s.id=b.session_id
 left join ingest.runs r on r.id=e.run_id
 left join core.early_actions h on h.id=e.early_id and h.bill_id=b.id
 -- Seek by bill and binary hash. A non-action key (including early:...) need
 -- not be hex. Compare the suffix as text to preserve exact occurrence spelling.
 left join lateral (
   select a.raw_object_id from core.bill_actions a
   where e.type='action.added' and a.bill_id=e.bill_id
     and a.action_hash=case when split_part(e.dedupe_key,':',1) ~ '^([0-9a-f]{2})*$'
                           then decode(split_part(e.dedupe_key,':',1),'hex') end
     and e.dedupe_key=split_part(e.dedupe_key,':',1) ||
         case when a.occurrence=1 then '' else ':'||a.occurrence end
   limit 1
 ) a on true
 left join core.votes v on e.type='vote.recorded' and v.bill_id=b.id
    and v.source_key=e.dedupe_key
 where r.kind is distinct from 'backfill'
)
insert into ingest.latency_samples as old
 (sample_key,jurisdiction_id,adapter,event_type,event_id,bill_id,probe_id,
  raw_object_id,occurred_on,occurred_at,source_reported_at,source_posted_at,
  fetched_at,detected_at,queued_at,delivered_at)
select coalesce('early:'||e.early_id,'event:'||e.event_id),e.jurisdiction_id,e.adapter,
       e.type,e.event_id,e.bill_id,p.id,o.id,e.occurred_on,
       coalesce(e.voted_at,(e.payload->>'occurred_at')::timestamptz,p.occurred_at),
       p.source_reported_at,p.source_posted_at,o.fetched_at,e.detected,d.created_at,d.sent
from evidence e left join deliveries d using(event_id)
left join ingest.raw_objects o on o.id=e.raw_id and o.run_id=e.run_id
left join lateral (
 select * from ingest.latency_probes l where l.jurisdiction_id=e.jurisdiction_id
 and l.adapter=e.adapter and (
       l.fingerprint=e.wa
       or (e.wa_bill is not null and l.status='seen' and position(e.wa_bill in l.fingerprint) > 0
           and l.source_posted_at between e.detected - interval '30 minutes'
                                      and e.detected + interval '30 minutes')
       or (l.fingerprint='ref:'||e.ref and
           (e.type in ('action.added','vote.recorded','bill.introduced')
            or e.payload ? 'source_ref'))
 )
 order by l.checked_at limit 1
) p on true
on conflict (sample_key) do update set
 event_id=coalesce(excluded.event_id,old.event_id),
 probe_id=coalesce(excluded.probe_id,old.probe_id),
 raw_object_id=coalesce(old.raw_object_id,excluded.raw_object_id),
 fetched_at=coalesce(old.fetched_at,excluded.fetched_at),
 occurred_at=case when old.ground_truth then old.occurred_at
                  else coalesce(excluded.occurred_at,old.occurred_at) end,
 source_reported_at=coalesce(excluded.source_reported_at,old.source_reported_at),
 source_posted_at=coalesce(excluded.source_posted_at,old.source_posted_at),
 queued_at=case when old.delivered_at is not null and excluded.delivered_at is null
                then old.queued_at else coalesce(excluded.queued_at,old.queued_at) end,
 delivered_at=coalesce(excluded.delivered_at,old.delivered_at)
where (old.event_id is null and excluded.event_id is not null)
   or (old.raw_object_id is null and excluded.raw_object_id is not null)
   or (excluded.probe_id is not null and old.probe_id is distinct from excluded.probe_id)
   or (not old.ground_truth and excluded.occurred_at is not null
       and old.occurred_at is distinct from excluded.occurred_at)
   or (excluded.queued_at is not null and old.queued_at is distinct from excluded.queued_at)
   or (excluded.delivered_at is not null
       and old.delivered_at is distinct from excluded.delivered_at)
"""


def record(conn: Any, key: str, occurred_at: datetime) -> None:
    cur = conn.cursor()
    cur.execute(
        """update ingest.latency_samples set occurred_at=%s,ground_truth=true
       where sample_key=%s or 'event:'||event_id=%s returning sample_key""",
        (occurred_at, key, key),
    )
    if not cur.fetchone():
        raise ValueError(f"No sample for {key}. Run collect first.")


def collect_sql() -> str:
    return _COLLECT_TEMPLATE.replace("__DELIVERIES_CTE__", hooks.benchmark_deliveries_cte())


def collect(conn: Any, since: datetime | None = None, store: RawStore | None = None) -> int:
    cur = conn.cursor()
    cur.execute(collect_sql(), (since, since))
    count = int(cur.rowcount)
    conn.commit()
    enrich(conn, since, store)
    return count


def enrich(conn: Any, since: datetime | None, store: RawStore | None) -> None:
    """Read archived metadata once per shared file. Never assign a feed time to every item."""

    @lru_cache(maxsize=8)
    def read(source: str, key: str) -> dict[str, Clocks]:
        assert store is not None
        body = store.get(key)
        try:
            return observations(source, body)
        except (ET.ParseError, ValueError):
            return {}

    cur = conn.cursor()
    cur.execute(
        """select s.sample_key,s.adapter,o.object_key,e.payload,
             s.event_type,
             coalesce(h.source_ref,e.payload->>'source_ref',k.dedupe_key)
        from ingest.latency_samples s
        left join core.event_keys k on k.id=s.event_id
        left join core.bill_events e on e.event_id=k.id
        left join core.early_actions h on s.sample_key='early:'||h.id
        left join ingest.raw_objects o on o.id=s.raw_object_id
        where s.detected_at>=coalesce(%s::timestamptz,'-infinity')
        and (s.source_reported_at is null or s.occurred_at is null or s.source_posted_at is null)
        and ((%s::boolean and o.id is not null) or e.payload ?| array[
            'source_posted_at','source_reported_at','occurred_at','occurredAt','updatedAt',
            'actionTime','timestamp','headers','metadata','published','pubDate','updated'])
        order by o.object_key""",
        (since, store is not None),
    )
    rows = cur.fetchall()
    conn.commit()
    updates = []
    for key, source, obj, payload, event_type, ref in rows:
        data = payload or {}
        clocks = fields(data)
        raw = Clocks()
        if obj and store:
            items = read(source, obj)
            raw = items.get(f"ref:{ref}", Clocks())
            if len(items) == 1 and next(iter(items)).startswith("sha:"):
                single = next(iter(items.values()))
                # A bill document can cover multiple actions. Only an explicit
                # item match can supply their occurrence and publication times.
                raw = single if event_type == "bill.introduced" else Clocks(single.reported)
        actual = clocks.actual or raw.actual
        reported = clocks.reported or raw.reported
        posted = clocks.posted or raw.posted
        if actual or reported or posted:
            updates.append(dict(key=key, actual=actual, reported=reported, posted=posted))
    if updates:
        cur.execute(
            """update ingest.latency_samples s set
             occurred_at=coalesce(s.occurred_at,x.actual),
             source_posted_at=coalesce(s.source_posted_at,x.posted),
             source_reported_at=coalesce(s.source_reported_at,x.reported)
             from jsonb_to_recordset(%s::jsonb) x(key text,actual timestamptz,
                    reported timestamptz,posted timestamptz)
             where s.sample_key=x.key and (
               (s.source_reported_at is null and x.reported is not null)
               or (s.occurred_at is null and x.actual is not null)
               or (s.source_posted_at is null and x.posted is not null))""",
            (json.dumps(updates, default=str),),
        )
        conn.commit()
