# 0616 The /law hub reads precomputed bill and enacted counts

- Date: 2026-12-06
- Task: K-587 (finding from the post-merge check of the 2026-12-05 performance audit).

## Context

K-585 added `loadLawHub` (`apps/web/lib/data/lawHub.ts`) to `/law` and `/dashboards`. On a cache
miss it counted every live bill, and every live enacted bill, in `core.bills`. On production
(about 501,000 bills, Small compute) that took 14 s, and the enacted count alone took 4.6 s with
a warm cache. Both are past the web app's read ceiling, so the read never finished, the shared
cache was never filled, and both pages returned 500 on every request. AGENTS.md rule 25 says
pages read precomputed tables.

## Decision

`ml.bill_counts` gains `enacted integer not null default 0`. The dashboards job fills it in the
same per-session aggregate that already writes `bills`. `loadLawHub` sums `bills` and `enacted`
and counts the jurisdictions that have bills, all from `ml.bill_counts`. The hearings and orders
counts stay live: they read 48,000 and 12,000 rows in about 0.1 to 0.2 s.

## Consequence

The hub's bill figures are as fresh as the dashboards job's last recount, the same freshness the
public bill list's totals already have (decision 0148). Until the job next recounts a
legislature after the migration, that legislature's enacted count reads 0. The constant default
makes the column a catalog-only change.
