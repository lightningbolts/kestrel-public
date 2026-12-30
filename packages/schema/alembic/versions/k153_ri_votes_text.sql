-- Alembic revision k153_ri_votes_text: Rhode Island roll calls and text versions (decision 0187;
-- see the .py file).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('ri-rilegislature', 'ocd-jurisdiction/country:us/state:ri/government', interval '15 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
