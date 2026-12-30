# 0063: Migrations wait for ingest writers

## Context

Production runs migrations with a 2 minute statement timeout and an 8 s lock timeout. Revisions
0006 and 0008 raised the lock timeout to 60 s. On 2026-11-23 two deploys of revision 0007 (K-49)
failed and rolled back, so revisions 0007 and 0008 never reached production:

1. The first ran past the 2 minute statement timeout. The revision rewrites the `core.bills`
   search column and builds 13 indexes on 37,000 bills.
2. The second gave up after 60 s waiting for its lock on `core.bills`. The 50-state Open States
   load (K-03) keeps a write transaction open on `core.bills` and `core.bill_sponsors` for up to
   about 6 minutes.

When revision 0006 hit the same problem, the ingest job was stopped for the deploy (decision
0050). The K-03 load has no stop job, and on restart it re-reads every state from the start.
Once K-03 finishes, the hourly all-state runs will write just as often.

## Decision

- A revision that locks a table the ingest jobs write sets `lock_timeout = '15min'` and a
  `statement_timeout` long enough for the wait plus the work (0007 and 0008 use 20 minutes).
- The deploy workflow's migrate job may run for 60 minutes, so two such revisions fit.
- Ingest jobs are not stopped for a deploy.

## Consequence

- While a revision waits for its lock, writers and readers that arrive after it wait too. Bill
  pages that are not cached may stall or time out for several minutes during such a deploy. The
  cache serves the rest.
- A revision that only adds an index could use `create index concurrently` instead, which blocks
  no one. But it must run outside a transaction and waits for every open writer once per phase,
  which takes too long while the load runs. Revisit after the pilot.
