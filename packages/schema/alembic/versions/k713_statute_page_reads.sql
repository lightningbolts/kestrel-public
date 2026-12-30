-- Alembic revision k713_statute_page_reads (K-713; see the .py file and decision 0693).

-- Alembic runs in a transaction, so these are plain `create index`, not `concurrently`. Each takes
-- a SHARE lock: reads of the table go on, and writes wait until its build ends. The statute loads
-- are paused for this deploy. The lock wait is capped at 10 s, so the migration fails (and is run
-- again) instead of queueing page reads behind a long wait (decision 0063). The statement timeout
-- covers the build: about 3 s for each index locally at production size (1.5M nodes, 2.45M links),
-- so 15 minutes leaves room for Small compute's throttled disk reads.
set local lock_timeout = '10s';
set local statement_timeout = '15min';

-- resolveCite: a state's page slug names the cite's last word (`citeTail` in lib/data/statutes.ts,
-- `split_part(cite, ' ', -1)` here). Only live nodes are looked up.
create index statute_nodes_cite_tail
  on core.statute_nodes (jurisdiction_id, split_part(cite, ' ', -1))
  where removed_at is null;

-- statuteBills for a node with no subtree: the links whose cite starts with the node's cite and a
-- full stop or a space, read as a byte range (text_pattern_ops, whatever the collation; K-180).
create index statute_bill_links_cite_prefix
  on core.statute_bill_links (jurisdiction_id, cite text_pattern_ops);
