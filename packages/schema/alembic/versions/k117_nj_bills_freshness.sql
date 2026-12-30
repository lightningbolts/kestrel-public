-- The New Jersey bill runner (K-117, decision 0234): the hourly text database, 1 hour in session.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('nj-njleg-bills', 'ocd-jurisdiction/country:us/state:nj/government', interval '1 hour', true)
on conflict (adapter, jurisdiction_id) do nothing;
