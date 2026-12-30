-- The Delaware fast adapter (K-143, decision 0149 section 1): 5 minutes in session.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('de-legis', 'ocd-jurisdiction/country:us/state:de/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
