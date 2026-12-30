-- The Connecticut fast adapter (K-146, decision 0259): the General Assembly's FTP files are
-- rewritten on the hour, and the runner reads them at 5 and 15 minutes past.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('ct-cga', 'ocd-jurisdiction/country:us/state:ct/government', interval '1 hour', true)
on conflict (adapter, jurisdiction_id) do nothing;
