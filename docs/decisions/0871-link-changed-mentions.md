# 0871 Link federal bill mentions only when something changed

- Date: 2026-12-23
- Task: K-974
- Amends: decision 0324, item 8

## Context

Each page of the hourly LDA job joined every unlinked mention to every federal bill: about 1.1 s
and 990 blocks in production, also when nothing was new.

## Decision

The hourly pass is a fast path: it looks only at what can newly make a link. A daily pass
reconciles.

1. **New filings** are the ones this transaction wrote; the loader passes their ids. A page's
   filings, links and marker commit together, so a failed page is read again whole. The LDA
   runs therefore no longer commit every 200 filings (`Run(commit_every=None)`). No index on
   `lda_filings.changed_at` is needed.
2. **Bills** are the federal ones with `changed_at` at or after the marker, read by the existing
   index `bills_jur_changed`. Every write that sets a federal bill's session, type or base
   number also sets `changed_at = now()`.

**The marker** (`ingest.cursors`, `us-lda-links`) does not depend on commit order. `changed_at`
is the writing transaction's start time. Before reading bills, the pass takes the oldest
`xact_start` among this database's client backends (`pg_stat_activity`), or its own start if
that is older. A bill it cannot see yet belongs to a transaction that was open then or began
later, so its `changed_at` is at or after that time. The marker is that time less 5 minutes.
A fixed overlap alone would not do: load transactions can last hours. PostgreSQL shows
`xact_start` for the reader's own role, which is the only writer of `core` (AGENTS.md rule 2).

The marker is written only when there were bills to look at and it moves forward. A long open
transaction holds it back; the pass then re-reads the bills changed since, and writes nothing.

**The daily pass** tries every unlinked mention. The cursor keeps its time, `full_at` (database
time), and a pass is a full one when `full_at` is missing, 20 hours old or more, or in the
future, when the marker is missing or in the future, or with `--link-all`. It resets both.
The fast path can miss a mention in three ways, and this pass finds each:

- Two passes run at once (the cron lock does not cover a command run by hand): one links the
  mention before the bill commits, the other moves the marker past the bill before the mention
  commits.
- A bill is deleted whose number another bill, already behind the marker, has taken: the foreign
  key empties the mention.
- The database clock moves back, so a new bill's `changed_at` is behind the marker. A stored
  time in the future shows this at once; the daily pass covers a correction between two runs.

No lock and no trigger.

## Consequence

- While the job runs hourly, a mention the fast path missed stays unlinked for at most a day.
- The daily pass reads about 5,000 blocks in production, once; the other 23 passes read under
  10 blocks when idle.
- The same daily pass covers a writer that sets a federal bill's identity without moving
  `changed_at` (today only `merge_carryover`, which works on state terms) or another database
  role. `python -m kestrel_ingest.lobbying.lda --link-all` does it at once.
- `upsert_issue_codes` now reads the stored codes first: the upsert of an unchanged code locked
  its row, about 80 row writes each hour.
