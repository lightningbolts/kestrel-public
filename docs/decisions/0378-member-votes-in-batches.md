# 0378: Count a legislature's voting records in batches of roll calls

## Context

Decision 0373 counts each session of a legislature's voting records in its own statement. On production on 2026-11-30 that statement still passed the 2-minute statement timeout (the role default) for the large sessions of 13 legislatures (IL, NY, OH, OK, OR, PA, RI, SC, TN, TX, UT, VA, WA), so every hourly run of `python -m kestrel_ml.members` exited 1 and their member pages showed counts two days old and growing staler. New York's 2025-26 session has 15,493 roll calls, about 2 million casts; `core.vote_casts` is 21.7 million rows and 2.5 GB. Under load the Small compute's disk is slow: the casts of 300 New York roll calls read 1,072 blocks through `vote_casts_vote` at about 18 ms a block, about 19 s. A whole New York session at that rate takes some 17 minutes. A bigger compute and a longer timeout are both ruled out.

## Decision

- `count_jurisdiction` counts each session in batches of at most `VOTE_BATCH` roll calls, one statement each. The batch's roll call ids come from `core.votes` by session, in id order, by keyset paging (`id > last`, no offset).
- `VOTE_BATCH` is 1,000: at the rate above, 1,000 roll calls read about 3,600 blocks in about 65 s, half the timeout, leaving room for a slower disk. A Congress roll call carries about 430 casts, about three times a New York one, so a US House batch reads more blocks; Congress was not among the failing legislatures, and the log line below shows each legislature's seconds if that changes. New York's 2025-26 session takes 16 batches.
- A party's majority is per roll call, so a batch of whole roll calls gives exact party breaks. Breaks are inserted as before, since batches never overlap. Each batch adds its counts into `ml.member_session_votes` by `insert ... on conflict (person_id, session_id) do update`, summing roll calls, aye, nay, not voting and breaks, and taking the later `last_voted_on`. No migration.
- Everything else stays: one transaction per legislature (readers see the old rows until the new ones commit), `enable_seqscan` off for that transaction, the refresh time from the transaction's start, the advisory lock, and a failed legislature keeps its last counts while the run goes on (K-293).
- The job prints one line per legislature counted, with its roll calls, batches and seconds, so a failure later in the run shows how far the count got.

## Consequence

- The statement timeout applies to one batch's casts, so no legislature's size can pass it again; a large legislature takes more statements, not longer ones.
- A legislature's transaction now runs longer than 2 minutes for New York. It holds row locks only on its own `ml` rows, which only this job writes, under the advisory lock.
- `services/ml/tests/test_k304_member_votes_batches.py` keeps the single-statement count of decision 0373 and checks the batches give the same rows.
