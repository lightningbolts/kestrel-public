# 0364 Fast bill writes: a few round trips per bill

- Date: 2026-11-29
- Task: K-286. Follows decisions 0105 (one round trip a statement), 0106 (batched child rows), 0310 (leased connections) and 0340 (the transaction pooler).

## Context

On 2026-11-29 the in-session fast adapters spent 3 to 5 seconds per bill. A Maine live run made 6 requests, counted about 374 bills as changed, and took 877 seconds. Almost all of that was our own database work. Production reaches the database through the Supabase transaction pooler, 10 to 30 ms a round trip from the archbox (decision 0340), so the cost of a bill is the number of times the writer waits on the server. Local timing hides this: there, a round trip costs a fraction of a millisecond.

Socket flushes per bill on the shared committer (`commit_snapshot`), against the Maine and Kansas fixtures, before this change:

| Bill | Changed | Unchanged |
| --- | --- | --- |
| Maine LD 127 (6 roll calls, 9 events) | 72 | 13 |
| Maine LD 323 (3 events) | 22 | 9 |
| Kansas HB 2760, 2762, 2767 (2 events each) | 22 to 24 | 5 |

Maine's `prepare` (`ensure_me`) cost 5 to 6 more round trips for every bill, and the whole Maine live run took 142. The cost came from:

- every roll call written alone: an upsert, its casts, the member-id link, the party fill, and the two reads of the name matcher, so 6 to 8 round trips per roll call;
- every event written as two statements (`record_event`, then its jobs);
- one round trip for each transaction's `begin`, and one for each write whose answer was not used;
- one read at a time for the bill's actions, versions, sponsors, votes, committees, and members;
- `prepare` run for every bill, though it only ensures the bill's session.

## Decision

1. **The connection queues what it need not wait for** (`kestrel_ingest.db.Connection`):
   - A transaction's `begin` is written but not sent, and goes out with the first statement.
   - `db.defer(cur, sql, args)` does the same for a write whose rows and row count nobody reads. Its error is raised by the next statement or by the commit, which then commits nothing.
   - `db.prefetch(cur, sql, args)` queues a read. The later `cur.execute` of the same statement with the same arguments, in the same transaction, takes that answer without a round trip. The rows are as of the point the read was queued, so a caller prefetches only reads that nothing it writes in between can change.
   - Each queued message keeps its own Sync, so the server answers each one in turn. A rollback discards them. While messages are queued the connection counts as in a transaction, so a lease never closes it under them.
   - On any other connection (stock pg8000 in the tests), `defer` runs at once and `prefetch` does nothing.
2. **The committer batches by bill.**
   - All the roll calls of a bill are written by `write_votes`: one upsert for every vote, one insert for every cast, and one pass each of the member-id link, the party fill, and the name matcher. `write_vote` is `write_votes` for one vote.
   - All the events of a bill go in one statement, `core.record_event()` row by row in order plus the two jobs of each new event. The function is volatile, so each call sees the keys the calls before it wrote (rule 26 holds).
   - The bill lookup also returns the other sources' hashes.
   - `commit_bill_votes` reads its session, bill, and payload hash in one statement, reads the stored rows of all its votes at once, and writes them in one batch.
   - `store_raw` writes all the parts of one fetch in one insert.
3. **A changed bill's reads travel together.** After the bill row is written, `_write` prefetches the bill's stored actions, versions, sponsors, and votes, the people its sponsors name, and the jurisdiction's committees (`_prefetch_reads`). It skips the committees when the snapshot brings its own, and skips the sponsors when an adopting primary deletes them first. Every write that returns nothing it uses is deferred.
4. **An unchanged bill relinks only what is open.** When the hash matches, the bill lookup also returns:
   - the snapshot's votes with a linked cast that has no party;
   - the snapshot's votes with a cast that has no person;
   - the bill's sponsors with no person, committee, or class;
   - the bill's actions with no committee.
   A relink with nothing open costs nothing. The committee and sponsor reads of the rest are prefetched.
5. **`run_refs` runs `prepare` once per session.** It counts a session as done once that work is committed. Maine's `ensure_me` commits itself. Delaware's and Puerto Rico's leave their writes in the bill's transaction, so they run again until a bill's commit keeps them.
6. **The production connection under test.** With `KESTREL_TEST_CONNECTION=kestrel`, every `pg8000.dbapi.connect` in the tests returns the production connection, so the whole suite can run against the queued behavior. `tests/fast/test_k286_write_trips.py` runs the Maine fixtures on that connection. It holds a changed bill to 10 round trips, an unchanged bill to 5, and the live run to 50, and checks that the events are exactly the ones K-139 expects.

## Consequence

After this change, on the same fixtures:

| Bill | Changed | Unchanged |
| --- | --- | --- |
| Maine LD 127 | 8 | 4 |
| Maine LD 323 | 5 | 3 |
| Kansas HB 2760, 2762, 2767 | 5 | 3 |

`prepare` now runs once per run. The Maine live run takes 40 round trips (from 142) and the Kansas live run 53 (from 130). At 30 ms a round trip, a changed Maine bill costs about 0.25 s of waiting instead of 2.2 s. An unchanged bill whose casts and sponsors are all linked costs about two round trips: the lookup and the rollback.

What is written does not change: the same rows, the same events, the same jobs. One ordering moves. An error in a deferred write is raised by the next statement of the bill's transaction, not by the write itself. The bill's transaction still rolls back whole, and the run logs it against the bill as before.

A roll call of a changed bill is still rewritten even when it did not change. That is now one batch for the whole bill, not 6 to 8 round trips per vote.

A new read added to `_write` is not prefetched until it is added to `_prefetch_reads`; until then it costs its own round trip and is still correct. A prefetched read must stay ahead of any write that could change it. That rule is the reason for the skips in `_prefetch_reads`.
