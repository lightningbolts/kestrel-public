# 0716 Three whole-table reads fixed (K-753)

## Context
`pg_stat_statements` on production, 2026-11-28 to 2026-12-10, showed three readers of whole tables (generic plans, as pg8000 and Supavisor run them; decision 0687):

| Statement | Calls | Pages read | Cause |
| --- | ---: | ---: | --- |
| text backlog (`text/backfill.py`, `cur` CTE) | 87 + 30 | 9.9M + 3.4M | A `not exists` on `ingest.jobs` with `status in (pending, running) or (dead and ...)` matches neither partial index, so the plan hashed all 580,000 `fetch_text` jobs (880 MB). The per-host open count read the same table again. |
| unity panel (`dashboards/panels.py`) | 53 + 32 | 7.5M + 5.4M | The generic plan joined `vote_casts` to the session's votes with a hash join over a sequential scan of all 22 million casts (2.6 GB). |
| source list of the unity panel | 84 | 1.9M | `core.votes` has no index on `session_id` alone, so a sequential scan of 188 MB. |

## Decision
1. The backlog's anti-join is two `not exists`, one per status set, each matching `jobs_open_dedupe` or `jobs_dead_dedupe`. Generic plan cost: 466,651 before, 235,618 after, and no scan of the jobs table for the anti-join. New index `jobs_open_text_host (host)` for the per-host open count (the plan scans the jobs table for it until the index exists).
2. The unity panel reads `vote_casts` through a lateral subquery per vote, with `offset 0` so the planner cannot flatten it. The plan becomes a nested loop on `vote_casts_vote`. The planner's cost for it is higher (3.1M against 0.68M) because it does not know casts are stored together by vote; the pages read are a few thousand for a typical session against the 340,000 of the full scan.
3. New index `votes_session_kind_run (session_id, record_kind) include (last_run_id)` serves the source list from the index.

## Consequence
Check `pg_stat_statements` after deploy: pages read per call of the three statements should fall by an order of magnitude. `maps.py` reads `vote_casts` the same way (lines 525 and 756); it is not among the heavy statements and is left alone.
