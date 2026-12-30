-- Alembic revision k462_member_party_unity: party unity per member, session, and chamber, written
-- by kestrel_ml.members (K-462, docs/decisions/0515-precomputed-party-unity.md). A new, empty
-- table: the job fills each legislature on its next count.

-- Each member's party unity in one session and chamber, by the rules of core.party_unity (spec
-- section 15): the standing roll calls where the member voted aye or nay and their party had a
-- majority (eligible), those where they voted with it (with_party), and those where they voted
-- against it (broke_with_party). Written by kestrel_ml.members with ml.member_session_votes.
create table ml.member_party_unity (
  person_id uuid not null,                       -- core.people.id (no foreign keys: ml rows are rebuilt from core)
  session_id uuid not null,                      -- core.sessions.id
  chamber_id text not null,                      -- core.chambers.id of the roll calls
  jurisdiction_id text not null,                 -- the session's legislature, the unit the job recounts
  with_party integer not null,
  eligible integer not null check (eligible > 0),
  broke_with_party integer not null,
  unity numeric generated always as (round(with_party::numeric / eligible, 4)) stored,
  primary key (person_id, session_id, chamber_id)
);
create index member_party_unity_jurisdiction on ml.member_party_unity (jurisdiction_id);

-- The same grants as schema.sql's "on all tables in schema ml", in the same order, so the schema
-- drift check sees identical ACLs.
revoke all on ml.member_party_unity from kestrel_ml, kestrel_web;
grant select, insert, update, delete on ml.member_party_unity to kestrel_ml;
grant select on ml.member_party_unity to kestrel_web;
