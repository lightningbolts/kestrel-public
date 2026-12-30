# 0273 The cast fill and the restage run in bounded statements

- Date: 2026-11-27
- Task: K-185 (people and restage statement timeouts)

## Context

The production database cancels a `kestrel_normalizer` statement after 2 minutes (the server default; the role sets none). On 2026-11-27 two daily jobs hit that limit. The Supabase Postgres log names each statement:

- **People import** (`openstates-people`). Six states failed: Michigan, Minnesota, Mississippi, Texas, Utah, and Virginia. That was the first daily run with the cast fill from decision 0110, and it had to catch up on 968,000 linked casts with no party. It failed in two places:
  - Five states failed in `cast_parties.votes_of`. The query found its people's casts with no party through `vote_casts_person_lookup`, an index on every cast. It then read each cast from the table to test `party_at_vote`. Texas has 571,000 linked casts and 44,000 with no party. With cold pages and the K-03 load competing for the disk, the read ran past 2 minutes.
  - Michigan failed in a fill update (`fill_missing_cast_roles`). One batch of 500 votes held 28,000 casts to rewrite, and every cast rewrite also updates 5 indexes.
  - The whole fill ran in the run's transaction, so each failure rolled back the batches already done, and the next day had to start from zero.
- **Restage**. The died walk in `restage_bills` timed out on Hawaii. The planner read all 3.8 million rows of `core.bill_actions` with `ilike '%died%'` to find the 39,000 actions that might say a bill died. The last-action update before it took 108 seconds for California's 11,500 bills, close to the limit.

The connection pool is shared (15 session slots), so a longer timeout would let one job hold a slot and its locks for longer and starve the others. Instead, each statement should do less work.

## Decision

- Two partial indexes (Alembic `k185_cast_fill_indexes`):
  - `vote_casts_no_party` on `(person_id, vote_id)`, for linked casts with no party only.
  - `bill_actions_died` on `(bill_id)`, for live actions whose description says "died" or whose classification has `failure`.
  - Both hold only the rows these lookups want, and a cast leaves `vote_casts_no_party` once it has a party. The migration uses decision 0063's lock and statement timeouts.
- `cast_parties.votes_of` and `missing_votes` read `vote_casts_no_party`, 25 people per query. The casts of people whose roles changed are read 25 people per query too. Each vote comes back with its count of every cast the update may write there, including another member's cast with no party, counted 2,000 votes per query.
- The casts of a person whose roles changed are refreshed in the same item (savepoint) as the role change. If that refresh fails, the role change rolls back with it, so the next import sees the change again. Only the fill of casts with no party commits batch by batch, and a retry finds whatever is left because those casts still have no party.
- `cast_parties.fill` groups votes so that one update touches at most `MAX_CASTS` (5,000) casts. When the run commits as it goes (production, `commit_every`), each batch is committed, so a failure later in the run keeps the casts already filled. The fill still writes only casts with no party or casts of changed people, and it never writes a null over a stored value. It records no events and writes no deliveries.
- `restage_bills` moves `last_action_on` 2,000 bills per statement (`RESTAGE_CHUNK`), from a materialized CTE, so each bill's latest action is read once. The died walk takes its bills from `bill_actions_died`. Each jurisdiction still commits once, as before.
- The statement timeout stays at 2 minutes.

## Consequence

- No people or restage statement grows with the size of a state. The largest statement now covers 5,000 casts, 25 people, or 2,000 bills.
- The first run after the deploy catches up on the casts with no party in bounded, committed steps. A run that fails partway leaves less for the next day.
- `cast_parties.votes_of` and `missing_votes` now return `(vote id, casts)` pairs. `fill` takes those pairs, or bare vote ids.
- The two new indexes cost a little extra write time. `vote_casts_no_party` holds about 1 million rows today, and fewer once the fill catches up. `bill_actions_died` holds about 39,000.
