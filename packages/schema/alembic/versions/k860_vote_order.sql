-- K-860, decision 0770. The column alone, so the table's exclusive lock ends at once; the
-- indexes follow in k860_vote_order_idx, where reads go on during the builds.
set local lock_timeout = '15min';
set local statement_timeout = '30min';

alter table core.votes add column day_seq integer;
