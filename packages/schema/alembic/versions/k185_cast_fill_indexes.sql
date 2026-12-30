-- K-185 (decision 0273): partial indexes for the people import's cast fill and the restage.
-- Vote and bill adapters write these tables all day, so wait for their transactions (0063).
-- Each build reads its table once (vote_casts read in 18 seconds in production on 2026-11-27).
set local lock_timeout = '15min';
set local statement_timeout = '20min';
-- Linked casts with no party yet: the people import fills them (decision 0110).
create index vote_casts_no_party on core.vote_casts (person_id, vote_id)
  where person_id is not null and party_at_vote is null;
-- Live actions that may say the bill died: the restage walks only those bills (decision 0108).
create index bill_actions_died on core.bill_actions (bill_id)
  where removed_at is null and (description ilike '%died%' or 'failure' = any (classification));
