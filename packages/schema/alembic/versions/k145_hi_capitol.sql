-- Alembic revision k145_hi_capitol: the Hawaii fast adapter's freshness target (K-145, decision 0173).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('hi-capitol', 'ocd-jurisdiction/country:us/state:hi/government', interval '10 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
