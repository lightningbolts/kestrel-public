-- Alembic revision k1186_statute_long_bodies (K-1186; see the .py file and decision 0964).

-- As in k1185: pages go on reading, and a load in progress fails this at once instead of queueing
-- reads behind it. octet_length() takes a stored text's size without unpacking it, so the build reads
-- no text, and the index holds some two hundred rows.
set local lock_timeout = '10s';
set local statement_timeout = '15min';

-- Queries must use the same condition (lib/ai/server/topicLaw.ts).
create index statutes_long_bodies on core.statutes (jurisdiction_id, cite) where octet_length(body) > 90000;
