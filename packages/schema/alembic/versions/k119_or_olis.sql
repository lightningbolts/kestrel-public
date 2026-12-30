-- Alembic revision k119_or_olis: the Oregon fast adapter's freshness target (K-119, decision 0235).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('or-olis', 'ocd-jurisdiction/country:us/state:or/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
