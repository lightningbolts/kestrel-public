-- Alembic revision k991_prefix_and_vacuum (K-991, decision 0880).
-- The waits match decision 0063: a loader may hold a table for minutes.
set local lock_timeout = '15min';
set local statement_timeout = '30min';

-- "The rules under this law" by byte range ("RCW 49.46." and more), in any collation. About
-- 100,000 rows each, so a plain build takes a moment.
create index rule_statute_refs_prefix
  on core.rule_statute_refs (statute_jurisdiction_id, statute_cite text_pattern_ops);
create index rule_filing_statutes_prefix
  on core.rule_filing_statutes (jurisdiction_id, cite text_pattern_ops);

-- Clear old rows after a twentieth of a table changed, not a fifth: these held 11% to 20% of old
-- rows, which every index read on a page still visits. core.bills has had this since K-440.
alter table core.statute_nodes set (autovacuum_vacuum_scale_factor = 0.05, autovacuum_vacuum_insert_scale_factor = 0.05);
alter table core.bill_actions set (autovacuum_vacuum_scale_factor = 0.05, autovacuum_vacuum_insert_scale_factor = 0.05);
alter table core.bill_sponsors set (autovacuum_vacuum_scale_factor = 0.05, autovacuum_vacuum_insert_scale_factor = 0.05);
alter table core.bill_versions set (autovacuum_vacuum_scale_factor = 0.05, autovacuum_vacuum_insert_scale_factor = 0.05);
alter table core.related_bills set (autovacuum_vacuum_scale_factor = 0.05, autovacuum_vacuum_insert_scale_factor = 0.05);
