-- Alembic revision 0030: the House Clerk floor summary (K-106, decision 0153).
-- The check swap takes an access exclusive lock on core.early_actions, which only the hint
-- runners write. Wait out their transactions (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- The House's kinds of floor vote: agreeing to the Senate's amendment or a conference report
-- ('concur'), and the motion to recommit ('recommit').
alter table core.early_actions drop constraint early_actions_family_check;
alter table core.early_actions add constraint early_actions_family_check
  check (family in ('final', 'cloture', 'cloture_proceed', 'proceed', 'concur', 'recommit'));

-- The floor summary is polled every 30 to 60 seconds; roll calls follow the numbers it names.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('us-house-floor', 'ocd-jurisdiction/country:us/government', interval '2 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
update ingest.freshness_targets set target = interval '15 minutes'
  where adapter = 'us-votes' and jurisdiction_id = 'ocd-jurisdiction/country:us/government';
