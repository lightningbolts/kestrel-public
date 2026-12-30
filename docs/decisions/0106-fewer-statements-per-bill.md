# 0106: Fewer statements per bill, and sessions of one state at once

## Context

After decision 0105 each statement costs one round trip, and the K-03 load waits on nothing
else: from the archbox, 56 ms from the pooler, a Texas bill took 1.37 s against 22.4
statements at 56 ms (1.25 s). The only ways left to go faster in code are to send fewer
statements, or to have more of them in flight. The owner chose code changes only (no machine
near the database) and 12 loaders within the normalizer's pool of 15 connections.

Where a bill's statements went: about 4.2 inserting sponsors one row at a time, 2 inserting
versions one row at a time, 3 or 4 finding the session, the bill (by key, then by identity),
and the owner source, and 1 per vote deleting casts before writing them again.

A state loads in one process, so the largest state runs one bill at a time however many
loaders there are, and ends the load alone.

## Decision

- `pipeline.commit` finds the session, the stored bill (locked for update, by this source's
  key, else by identity), and the owner source in one statement (`_FIND_BILL`). A missing
  session still raises `LookupError`.
- A bill's new sponsors are inserted in one statement, and its new versions in one statement
  that returns their ids by ordinal. Rows go in, and text jobs are queued, in the order they
  did before. Events are unchanged.
- `write_vote` clears a vote's stored casts in the statement that upserts the vote (a
  data-modifying `with`); the casts insert after it sees them gone.
- `backfill --session-workers M` writes M sessions of each state at once, each thread on a
  target connection of its own: the state's first connection and up to M - 1 more, since in
  session mode an idle connection still holds a pooler slot. A state still has one run, with
  its counts merged from the sessions. Sessions hold different bills, so they rarely wait on each other. A shared row
  they both lock (a committee upsert) can deadlock; that batch is replayed one bill at a time
  with retries, as for any other transient error. The default is 1.

## Consequence

Every source that writes through `pipeline.commit` (the live runner and the fast adapters too)
sends about a third fewer statements per bill. Measured on 200 Texas bills through a proxy
that adds the archbox's 56 ms round trip: 14.5 statements per bill instead of 22.4, and
179.6 s instead of 274.3 s after decision 0105 (835 s before it), with the same rows written. A load holds up to `--jobs` times
`--session-workers` target connections. The archbox load runs with 4 jobs and 3 session
workers: 12 writers, as with 12 jobs, but the last large state keeps 3 of them.
