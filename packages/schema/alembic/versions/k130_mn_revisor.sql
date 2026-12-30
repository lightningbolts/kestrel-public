-- Alembic revision k130_mn_revisor: the Minnesota bill action runner (K-130, decision 0239).
-- Polled every 15 minutes in session; a journal's bills reach core within 1 hour of it.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('mn-revisor', 'ocd-jurisdiction/country:us/state:mn/government', interval '1 hour', true)
on conflict (adapter, jurisdiction_id) do nothing;
