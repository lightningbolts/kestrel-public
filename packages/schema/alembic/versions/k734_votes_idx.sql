-- Alembic revision k734_votes_idx (K-734; see the .py file and decision 0710).

set local lock_timeout = '15min';
set local statement_timeout = '30min';

-- A committee's roll calls, for the lookup tools' committee filter and grouping.
create index votes_committee on core.votes (committee_id, bill_id)
  where committee_id is not null and removed_at is null;
