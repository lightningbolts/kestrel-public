-- Alembic revision k791_hot_lookup_idx (K-791, decision 0743).

set local lock_timeout = '15min';
set local statement_timeout = '30min';

create index statute_activity_asof on core.statute_activity (jurisdiction_id, session_id, computed_at desc);
create index committees_jurisdiction on core.committees (jurisdiction_id);
create index hearings_committee_session on core.hearings (committee_id, session_id);
