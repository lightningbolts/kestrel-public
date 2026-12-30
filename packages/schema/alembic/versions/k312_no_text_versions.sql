-- Alembic revision k312_no_text_versions (K-312, decision 0385). The bulk text jobs
-- (text.bulk.targets, the listings job) read a state's live versions with no text, and the text
-- backlog reads the current sessions' (text.backfill). Each read visited every version of the
-- state through its bills: in production 20 to 43 s a call, 104 s at most, near the 120 s
-- statement timeout. This index holds only the versions with no text, so the reads touch those
-- rows alone, and it shrinks as the text fleet fills them.
-- The build holds a share lock on core.bill_versions, which the normalizer writes, so it waits
-- for a lock and builds with room to spare (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '20min';
create index bill_versions_no_text on core.bill_versions (bill_id)
  where text_sha256 is null and removed_at is null;
