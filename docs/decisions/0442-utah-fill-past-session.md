# 0442 Utah's committee casts fill takes a session

- Date: 2026-12-01
- Task: K-372. Builds on decisions 0167 (the Utah fast adapter), 0356 (Utah's incremental
  reads) and 0428 (Utah and Florida committee casts).

## Context

Decision 0428 added `--fill-casts`, scoped to the session the Utah cursor names. The cursor
follows `general_session(today)`, which names the next general session from December, so by
the time the fill was run in production (2026-12-02) the cursor named `2027GS` and the fill read
0 bills. The 2026 General Session (`2026GS`, core session `2026`) still had 2,141 committee roll
calls of this source with no casts (House 1,160, Senate 981). The fill's whole run context (bill
URLs, raw keys, validators, bill hints) used the cursor's session, so it could not be pointed at
another session without moving the live cursor.

## Decision

1. `--fill-casts [--session <id>] [--dry-run]`. `--session` takes a le.utah.gov session id
   (`2026GS`, `2025S1`); without it the fill reads the cursor's session, as before. The fill is
   still a `backfill` run (no events, no deliveries, rule 5) through the same polite client
   (10-second Crawl-delay), raw store (rule 3) and parse path.
2. A fill of a session other than the cursor's reads that session's bill JSON and minutes only.
   It leaves the live cursor's `session`, `validators`, `bills`, `listing`, `queue`, `retry` and
   `silent` as they were, so the live poll is not disturbed. Minutes it stores are added to the
   cursor's `minutes` (keyed by path, which carries the year), so a resumed fill reads them back
   instead of fetching them again.
3. Fill progress is kept per session: `filled` is now `{session id: [bills]}`. A cursor written
   before this decision holds a flat list, which is read as its own session's. A new session's
   first live run, which starts a fresh cursor, keeps `filled`, so a past session filled before
   the move is not read again.
4. The fill still requires the adapter's first backfill to have finished.

Other fast adapters' `--fill-casts`, checked for the same scoping (not changed here):

- `wi_legis`: scoped to the cursor's biennium (`fill_todo` binds `state.year`). The cursor names
  2025 until the first live run on or after 2027-01-01, which resets the cursor, `filled`
  included. The 2025-2026 fill must finish before then, or it will need the same change.
- `nh_gencourt`: selects every session's castless roll calls, but rebuilds bills only from the
  dump files the cursor names, which hold one session year. Once gc.nh.gov serves the 2027 dump
  and a poll stores it, the fill can no longer give 2026 roll calls their casts.
- `ct_cga` and `md_mgaleg`: every session (they re-parse stored pages; no session filter).
  `md_mgaleg`'s cursor moved to `2027RS` on 2026-12-01, which does not affect its fill.
- `fl_flhouse`: a fixed BillId range from `FILL_START` (82500, the 2026 Regular Session) to the
  frontier; not tied to a session.

## Consequence

- After deploy, `--fill-casts --session 2026GS` gives the 2,141 stored 2026 committee roll
  calls their members where the minutes print a matching motion: about 1,000 bills and some 300
  minutes pages at 10 seconds, about 3.6 hours, under the adapter's lock.
- The live poll of 2027GS skips its starts while the fill holds the lock (`flock -n`), then
  resumes with its validators, bill hints and listing as it left them.
- Wisconsin's and New Hampshire's fills have a deadline (above); they are listed in the K-372
  pull request's follow-up.
