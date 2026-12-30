-- Alembic revision k1185_statute_body_words (K-1185; see the .py file and decision 0963).

-- A plain `create index` in Alembic's transaction, as in k713: it takes a SHARE lock, so the law
-- pages go on reading and only a statute load waits. The lock wait is capped at 10 s, so a load in
-- progress fails the migration (and it is run again) instead of queueing page reads behind it
-- (decision 0063). The statement timeout covers the build over 1.55 million sections, about 2 GB of
-- text, on Small compute's disk; the migrate job itself stops at 60 minutes.
set local lock_timeout = '10s';
set local statement_timeout = '50min';

-- A tsvector holds at most 1 MB, and a longer one is an error that would stop a load. The first
-- 200,000 characters stay well under it. Queries must use the same expression (lib/ai/server/topicLaw.ts).
create index statutes_body_words on core.statutes
  using gin (to_tsvector('english', left(body, 200000)));

-- The planner has no statistics on the expression until the table is analyzed.
analyze core.statutes;
