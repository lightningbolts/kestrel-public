-- Alembic revision k136_ak_basis_freshness: the Alaska fast adapter (K-136, decision 0240).
-- BASIS's change list is read at every cron start while Alaska is in session.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('ak-basis', 'ocd-jurisdiction/country:us/state:ak/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
