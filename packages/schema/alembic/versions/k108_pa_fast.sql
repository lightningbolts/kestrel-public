-- Alembic revision k108_pa_fast: the Pennsylvania fast adapter (K-108, decision 0225).
-- The bills from the hourly Bill History XML; the roll calls and House floor results from the
-- votes feeds and the Daily Session Update, polled every 5 minutes.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('pa-palegis', 'ocd-jurisdiction/country:us/state:pa/government', interval '1 hour', true),
  ('pa-palegis-votes', 'ocd-jurisdiction/country:us/state:pa/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
