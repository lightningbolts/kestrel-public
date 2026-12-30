-- Alembic revision k133_sc_fast: the South Carolina fast adapter (K-133, decision 0170).
-- The House and Senate status activity reports are read every 5 minutes in session; a changed
-- measure's bill page follows in the same run.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('sc-statehouse', 'ocd-jurisdiction/country:us/state:sc/government', interval '10 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
