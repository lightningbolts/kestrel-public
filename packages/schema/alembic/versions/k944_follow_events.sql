-- K-944 (decision 0845). Events for followed rules and organizations that core.rule_events does
-- not hold: a comment deadline 7 days or 1 day away, a rule taking effect, and an organization's
-- new filing or newly named bill. No foreign keys to core.rule_*, core.agencies, core.lobby_*,
-- core.orgs, or core.bills, so this migration locks no table a running load writes.
set local lock_timeout = '10s';
set local statement_timeout = '5min';

create table core.follow_events (
  id bigint generated always as identity primary key,
  jurisdiction_id text not null,
  type text not null check (type in (
    'rule.closes_7', 'rule.closes_1', 'rule.effective', 'org.filing', 'org.bill')),
  subject text not null,                         -- a document number, an org id, or a report key
  dedupe_key text not null,
  occurred_on date,                              -- the deadline, effective, or period date
  detected_at timestamptz not null default now(),
  payload jsonb not null,
  run_id bigint,                                 -- null for the dated rule reminders
  unique (jurisdiction_id, type, subject, dedupe_key)
);
create index follow_events_detected on core.follow_events (detected_at);

-- Written only through this function. It skips a repeat and every backfill run (rules 5 and 26).
create function core.record_follow_event(
  p_jurisdiction_id text, p_type text, p_subject text, p_dedupe_key text, p_occurred_on date,
  p_payload jsonb, p_run_id bigint)
returns bigint language plpgsql as $$
declare v_id bigint;
begin
  if p_run_id is not null
     and exists (select 1 from ingest.runs r where r.id = p_run_id and r.kind = 'backfill') then
    return null;
  end if;
  insert into core.follow_events (jurisdiction_id, type, subject, dedupe_key, occurred_on,
                                  payload, run_id)
  values (p_jurisdiction_id, p_type, p_subject, p_dedupe_key, p_occurred_on, p_payload, p_run_id)
  on conflict do nothing
  returning id into v_id;
  return v_id;
end $$;

-- Which rule and follow events the dispatcher has matched, so each is matched once.
create table ingest.follow_matches (
  source text not null check (source in ('rule', 'follow')),
  event_id bigint not null,
  matched_at timestamptz not null default now(),
  primary key (source, event_id)
);

-- Every event up to last_id is matched, so the matcher reads only past it.
create table ingest.follow_checkpoints (
  source text primary key check (source in ('rule', 'follow')),
  last_id bigint not null
);

-- The same grants as schema.sql section 16 (decision 0251).
revoke all on core.follow_events from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.follow_events to kestrel_normalizer;
grant select on core.follow_events to kestrel_ingest, kestrel_ml, kestrel_web;
revoke all on function core.record_follow_event(text, text, text, text, date, jsonb, bigint) from public;
grant execute on function core.record_follow_event(text, text, text, text, date, jsonb, bigint) to kestrel_normalizer;
grant select, insert, update on ingest.follow_matches to kestrel_ingest, kestrel_normalizer;
grant delete on ingest.follow_matches to kestrel_ingest;
revoke all on sequence core.follow_events_id_seq from kestrel_normalizer, kestrel_ingest, kestrel_web;
grant usage on sequence core.follow_events_id_seq to kestrel_normalizer, kestrel_ingest;
grant select, insert, update on ingest.follow_checkpoints to kestrel_ingest;
