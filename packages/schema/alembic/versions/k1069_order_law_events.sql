-- K-1069 (decision 0933). core.follow_events also holds an executive order signed or changing
-- status, and a change to the text of a code's sections. The table is small and only the
-- dispatcher and the loaders write it, so the check is replaced in place.
set local lock_timeout = '10s';
set local statement_timeout = '5min';

alter table core.follow_events drop constraint follow_events_type_check;
alter table core.follow_events add constraint follow_events_type_check check (type in (
  'rule.closes_7', 'rule.closes_1', 'rule.effective', 'org.filing', 'org.bill',
  'order.signed', 'order.status', 'law.changed'));
