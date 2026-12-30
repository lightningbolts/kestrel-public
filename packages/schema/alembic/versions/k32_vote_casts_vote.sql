-- Alembic revision k32_vote_casts_vote: every cast on a vote, for tallies (docs/decisions/0039).
-- vote_casts_person skips casts with no person, and vote_casts_person_lookup leads on person_id.
create index vote_casts_vote on core.vote_casts (vote_id);
