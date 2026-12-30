# 0384: No chamber row lock from the seed upsert, and a committee relink scoped to seated sessions

- Task: K-311
- Date: 2026-11-30
- Builds on: decision 0110 (seat counts), 0005 (importers upsert the seed rows), 0308 (the
  committee relink), 0340 (no session-level SET)

## Context

On 2026-11-30 production cancelled `ca-leginfo` (twice) and `openstates-people-retired` with
"canceling statement due to statement timeout ... while locking tuple (0,75) in relation
chambers" (`ca-upper`; the timeout is 120 s). The statement was the upsert in `seed._chambers`:
`insert ... on conflict (id) do update set seats = excluded.seats where chambers.seats is null
and excluded.seats is not null`. `ON CONFLICT DO UPDATE` locks the conflicting row even when its
`WHERE` is false, and keeps the lock until the transaction ends. The people jobs call
`ensure_state` first and then load the whole state in the same transaction (`commit_every=200`
never fires for a state with fewer people), so run 7719 held `ca-upper` from 20:55 to 22:48 UTC.
About 40 adapters call `ensure_state`, and each waited behind it.

The same day `openstates-people-committees` failed on the first read of
`committee_links.relink_jurisdiction` (161 calls, 17.6 s mean, 107 s max). After each state's
committees, the import relinked every session's bills and committee votes, although it seats
members only in the current sessions (`committee_seats.current_sessions`).

## Decision

1. `seed._chambers` inserts with `on conflict (id) do nothing`. For a chamber that was already
   stored, and only when `SEATS` has a count, it then runs `update core.chambers set seats = %s
   where id = %s and seats is null`. An update whose `where` matches no row locks nothing, so a
   chamber that has its count is never locked. A chamber with no count still gets one, and a
   count already stored stays (decision 0110). `seed.py` has no other `do update ... where`.
2. The three people jobs (`people/openstates.py`, `people/retired.py`, `people/committees.py`)
   commit right after `ensure_state` when the run commits as it goes (tests roll back instead),
   so a chamber row the seed inserts or fills is not held while people load. The run row, raw
   payloads and counts are the same: the commit only moves the first commit earlier.
3. `relink_jurisdiction` takes `sessions`. The committees import passes the sessions it seated
   (none for a state with no current session, which then skips the relink). Both reads, bills
   and committee votes, are limited to those sessions, and the links written there are the
   same as a full relink's. `python -m kestrel_ingest.pipeline.committee_links` passes nothing
   and still reads every session.

## Consequence

- An adapter's `ensure_state` no longer waits on a people run. A people run's role and cast
  rows still take `FOR KEY SHARE` on their chamber rows through their foreign keys, but that
  lock blocks neither `do nothing` nor the seat update (checked in the K-311 tests).
- The task brief said `load_committees` returns nothing for a session with no committees. It
  does not: it returns the jurisdiction's committees, each marked whether it sat in the session.
  So a past session's actions could gain a link when the daily import stores a committee that
  is new to the jurisdiction. Those actions were tried when their session was current, and new
  committees are rare; the catch-up command links them when run by hand
  (`committee_links <state>`). The daily import no longer does.
- No events and no change to `changed_at` (rule 5): these are seed and link writes.
