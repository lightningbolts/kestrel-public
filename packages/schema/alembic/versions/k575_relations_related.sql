-- Alembic revision k575_relations_related: index core.bill_relations by the related bill
-- (K-575, docs/decisions/0611-prior-session-links.md).
set local lock_timeout = '1min';

create index if not exists bill_relations_related on core.bill_relations (related_bill_id);
