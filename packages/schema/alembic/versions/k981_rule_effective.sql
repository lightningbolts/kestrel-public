-- Alembic revision k981_rule_effective (K-981, decision 0876): the reminder job reads the rules
-- that took effect in the last few days. Pages read on while it builds; a rules load waits.
set local lock_timeout = '10s';

create index rule_filings_effective on core.rule_filings (effective_on, jurisdiction_id)
  where effective_on is not null and kind in ('final', 'emergency');
