-- Alembic revision 0023: the host and process that own a run (decision 0110).
set local lock_timeout = '15min';

-- The writer's host name and process id, set when the run starts; null when not recorded.
alter table ingest.runs add column host text, add column pid integer;
