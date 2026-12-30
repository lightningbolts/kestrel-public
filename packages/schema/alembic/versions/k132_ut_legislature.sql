-- Alembic revision k132_ut_legislature: the Utah fast adapter's freshness target (K-132, decision 0167).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('ut-legislature', 'ocd-jurisdiction/country:us/state:ut/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
