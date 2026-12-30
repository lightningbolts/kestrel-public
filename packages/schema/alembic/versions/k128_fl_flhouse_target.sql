-- The Florida fast adapter's freshness target (K-128, decision 0168).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('fl-flhouse', 'ocd-jurisdiction/country:us/state:fl/government', interval '30 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
