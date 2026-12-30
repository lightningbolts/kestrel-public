-- Alembic revision k958_member_vote_pairs (K-958, decision 0860).

-- New, empty tables only: nothing here waits on a writer, and no existing table is touched.
set local lock_timeout = '10s';

-- Who each sitting member votes most and least like, for the connections explorer (K-958,
-- decision 0860): in the newest session with enough contested floor roll calls, up to five
-- closest members of the chamber, five closest from another party, and three furthest. Contested:
-- at least a tenth of the aye and nay votes on the losing side. `same` of `compared` roll calls
-- where both voted aye or nay. Written by kestrel_ml.members with ml.member_session_votes.
create table ml.member_vote_pairs (
  person_id uuid not null,                       -- core.people.id (no foreign keys: ml rows are rebuilt from core)
  other_id uuid not null,                        -- core.people.id
  session_id uuid not null,                      -- core.sessions.id
  chamber_id text not null,                      -- core.chambers.id both sit in
  jurisdiction_id text not null,                 -- the session's legislature, the unit the job recounts
  same integer not null check (same >= 0),
  compared integer not null check (compared > 0),
  kind text not null check (kind in ('closest', 'cross_party', 'furthest')),
  rank smallint not null check (rank > 0),
  primary key (person_id, session_id, kind, rank),
  check (same <= compared)
);
create index member_vote_pairs_chamber on ml.member_vote_pairs (jurisdiction_id, chamber_id);

-- The members sitting in a chamber when its pairs were last counted (K-958, decision 0860). A
-- member who joins or leaves makes this differ, so the chamber is counted again. One row per
-- chamber, written only when it changes.
create table ml.member_pair_rosters (
  chamber_id text primary key,                   -- core.chambers.id
  jurisdiction_id text not null,
  people uuid[] not null                         -- core.people.id, sorted
);

-- Each member's newest votes against their party in each session, at most eight, on bills only
-- (K-958, decision 0860): the connections explorer lists these. The rest of ml.member_party_breaks
-- has no date, so finding the newest there read every break or walked the session. Written by
-- kestrel_ml.members with ml.member_party_breaks; empty until the first count after the migration.
create table ml.member_newest_breaks (
  person_id uuid not null,                       -- core.people.id (no foreign keys: ml rows are rebuilt from core)
  session_id uuid not null,                      -- core.sessions.id
  voted_on date not null,
  vote_id uuid not null,                         -- core.votes.id
  jurisdiction_id text not null,                 -- the session's legislature, the unit the job recounts
  primary key (person_id, session_id, voted_on, vote_id)
);
create index member_newest_breaks_session on ml.member_newest_breaks (jurisdiction_id, session_id);

grant select, insert, update, delete
  on ml.member_vote_pairs, ml.member_pair_rosters, ml.member_newest_breaks to kestrel_ml;
grant select on ml.member_vote_pairs, ml.member_pair_rosters, ml.member_newest_breaks to kestrel_web;
