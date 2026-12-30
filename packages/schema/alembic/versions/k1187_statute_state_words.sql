-- Alembic revision k1187_statute_state_words (K-1187; see the .py file and decision 0965).

-- btree_gin lets a GIN index hold a plain column beside the words. It ships with Postgres, as
-- btree_gist does.
create extension if not exists btree_gin;

-- As in k1185: a SHARE lock, so pages go on reading and only a statute load waits, and a load in
-- progress fails this at once instead of queueing reads behind it.
set local lock_timeout = '10s';
set local statement_timeout = '50min';

-- Queries must use the same expression (lib/ai/server/lawSearch.ts).
create index statutes_state_words on core.statutes
  using gin (jurisdiction_id, to_tsvector('english', left(body, 200000)));

analyze core.statutes;
