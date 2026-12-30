-- Alembic revision k1187_drop_body_words (K-1187; see the .py file and decision 0965).

-- The drop locks out readers for an instant. If it cannot have the lock soon it fails, and is run
-- again, instead of queueing page reads behind it.
set local lock_timeout = '5s';

drop index if exists core.statutes_body_words;
