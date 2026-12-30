-- Alembic revision k425_as_of_index: an index on core.bills (jurisdiction_id, changed_at) (K-425,
-- decision 0483). A dashboard panel's feed moves to its newest check only while no bill of the
-- legislature has changed since the panel was counted; the web app asks that once per page for
-- every legislature on it. Without the index each ask reads every bill of the legislature.
-- The build holds a share lock on core.bills, which ingest writes, so it waits for a lock and
-- builds with room to spare (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '20min';
create index bills_jur_changed on core.bills (jurisdiction_id, changed_at);
