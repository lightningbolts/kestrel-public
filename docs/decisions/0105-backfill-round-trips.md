# 0105: One round trip per statement, and many bills per backfill transaction

## Context

The K-03 bill load runs on the archbox, about 56 ms from the Supabase pooler. On 2026-11-25 the
eight loaders wrote about 900 new bills an hour each. New York took 18 hours. The database did
little of that time: the loader's own statements used about 15 ms of database time per bill,
while each statement took about 110 ms of wall time. The load was waiting on the network.

Two things made it wait more than it had to:

- pg8000 1.31 sends Parse, then Describe, then Bind with Execute, each followed by a Sync and a
  wait for the server. Every statement with parameters, and every commit and rollback, costs
  three round trips. libpq sends the same messages with one Sync.
- The backfill committed each bill in its own transaction: a begin and a commit per bill, on
  top of the bill's own statements.

Decision 0001 rules out psycopg, so the fix stays in pg8000.

## Decision

- `kestrel_ingest.db.connect` returns `kestrel_ingest.db.Connection`, a pg8000 connection whose
  `execute_unnamed` sends Parse, Describe, Bind, and Execute with one Sync and reads the
  answers in one wait. The server skips to the Sync after an error, so the error is raised
  once and the connection stays usable after a rollback, as before. `backfill.db.connect`
  uses it too. `tests/test_db_round_trips.py` counts the round trips, checks rows, row counts,
  types, and errors, and fails if a pg8000 upgrade moves the names the subclass uses. If an
  upgrade sends one Sync itself, the subclass can go.
- At the owner's request, the Open States backfill writes up to `BATCH` (25) bills in one
  transaction, an exception now written into spec section 5, through
  `pipeline.commit.write_snapshot`, and commits once per batch and at the end of each session.
  Counts are added only after the commit. When a bill in the batch raises, or the commit does,
  the batch is rolled back and written again one bill per transaction through the old path
  (`commit_snapshot` with retries), so only the failing bill is retried or logged and the
  others still go in. A batch holds its bills' row locks until it commits.
- An unchanged bill in a batch writes nothing, as before: `write_snapshot` returns before any
  write unless it relinks casts or sponsors, which the old path committed too. Rule 4 holds.
  A backfill still writes no events (rule 5).

## Consequence

A statement with parameters takes one round trip instead of three, and a batch of bills shares
one begin and one commit. A failed bill now costs its batch a second write. The retry tests
inject their failures in `pipeline.commit._write`, which both paths reach, and one more try
(the one in the batch) counts against the failing bill. Every other user of
`kestrel_ingest.db.connect` (the live adapters, the alert dispatcher, the text jobs, the
maintenance jobs) also gets one round trip per statement.
`kestrel_ml/db.py` still uses stock pg8000.
