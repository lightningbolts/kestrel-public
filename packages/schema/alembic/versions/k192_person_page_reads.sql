-- Alembic revision k192_person_page_reads: the person page's reads (K-192,
-- docs/decisions/0279-person-page-reads.md). The new indexes are small (core.votes holds about
-- 400,000 rows, core.bill_sponsors about 2 million), so each builds in seconds; writers wait
-- meanwhile and readers do not. Wait for the ingest jobs' long transactions as decision 0063 says.
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- A chamber's or a session's standing roll calls, newest first in the order the person page
-- shows them (day, then time with none last, then id), so a read for one person walks a few
-- dozen roll calls and probes vote_casts_person for each, instead of joining every cast.
create index votes_chamber_roll_calls on core.votes (chamber_id, voted_on desc, voted_at desc nulls last, id desc)
  where removed_at is null and record_kind = 'roll_call';
create index votes_session_roll_calls on core.votes (session_id, voted_on desc, voted_at desc nulls last, id desc)
  where removed_at is null and record_kind = 'roll_call';

-- Standing sponsorships linked to a person, by bill: whether a session's sponsor records are
-- loaded (sponsorsNotLoaded) stops at the first bill that has one.
create index bill_sponsors_linked on core.bill_sponsors (bill_id) where person_id is not null and removed_on is null;

-- vote_casts takes rows in bulk and is rarely updated, so the default insert threshold (20% of
-- the table) left about a quarter of it not all-visible, and index-only scans read the heap.
-- Setting storage parameters takes a lock that blocks neither reads nor writes.
alter table core.vote_casts set (autovacuum_vacuum_insert_scale_factor = 0.02, autovacuum_vacuum_scale_factor = 0.05,
                                 autovacuum_analyze_scale_factor = 0.02);

-- Each person's roll calls in one session, counted as the voting record counts them (decision
-- 0039): aye and paired aye as aye, nay and paired nay as nay, every other position as not
-- voting, and a party break as in core.vote_cast_flags. Written by kestrel_ml.members.
create table ml.member_session_votes (
  person_id uuid not null,                       -- core.people.id (no foreign keys: ml rows are rebuilt from core)
  session_id uuid not null,                      -- core.sessions.id
  jurisdiction_id text not null,                 -- the session's legislature, the unit the job recounts
  roll_calls integer not null,                   -- standing roll calls the person has a cast in
  last_voted_on date not null,                   -- the newest of them, which orders the session menu
  aye integer not null,
  nay integer not null,
  not_voting integer not null,
  broke integer not null,                        -- aye or nay against the majority of the person's party on that roll call
  computed_at timestamptz not null,
  primary key (person_id, session_id)
);
create index member_session_votes_jurisdiction on ml.member_session_votes (jurisdiction_id);

-- The roll calls behind member_session_votes.broke, for the voting record's Broke with party filter.
create table ml.member_party_breaks (
  person_id uuid not null,
  session_id uuid not null,
  vote_id uuid not null,                         -- core.votes.id
  jurisdiction_id text not null,
  primary key (person_id, session_id, vote_id)
);
create index member_party_breaks_jurisdiction on ml.member_party_breaks (jurisdiction_id);

-- When the job last recounted each legislature's voting records: the start of that count's
-- transaction. A run for the legislature that finished after it may have changed the casts.
create table ml.member_vote_refreshes (
  jurisdiction_id text primary key,
  refreshed_at timestamptz not null
);

-- The same grants as schema.sql's "on all tables in schema ml", in the same order, so the schema
-- drift check sees identical ACLs.
revoke all on ml.member_session_votes, ml.member_party_breaks, ml.member_vote_refreshes from kestrel_ml, kestrel_web;
grant select, insert, update, delete on ml.member_session_votes, ml.member_party_breaks, ml.member_vote_refreshes to kestrel_ml;
grant select on ml.member_session_votes, ml.member_party_breaks, ml.member_vote_refreshes to kestrel_web;
