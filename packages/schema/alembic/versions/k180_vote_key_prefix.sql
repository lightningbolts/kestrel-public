-- K-180: prefix lookups on core.votes.source_key ('nj-njleg:222:%') use an index.
-- Vote adapters write core.votes all day, so wait for their transactions (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '20min';
create index votes_source_key_prefix on core.votes (source_key text_pattern_ops);
