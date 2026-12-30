# 0687 Read efficiency rules, and the text jobs' whole-table reads

- Date: 2026-12-09
- Task: K-706
- Builds on: decisions 0063, 0313, 0375, 0385 and 0686

## Context

On 2026-12-09 kestrel.joinclick.co was down for about 9 hours. The production database (Supabase,
Small compute) ran out of its disk read budget, because our own ingest and ML jobs read the same
data again and again. The same reads used 247 of the plan's 250 GB monthly egress. The owner will
not buy more compute, so how much a job reads is now a requirement, like correctness.

pg_stat_statements on production since 2026-11-28 showed these text-job statements among the
largest readers. `blks_read` is 8 KB pages read from disk; rows are rows sent to the client
(egress).

| Statement | Calls | Rows sent | Seconds | Pages read |
| --- | ---: | ---: | ---: | ---: |
| `text/fetch.py` `DROP_NEIGHBOUR_DIFFS` (delete with `using unnest(...)`) | 30,297 | 43,771 deleted | 101,084 | 356,559,428 (about 2.7 TB) |
| `text/related.py` candidates (`m.bands && ...` join `core.bills`) | 483,516 | 24,105,773 | 51,907 | 39,474,066 |
| `text/backfill.py` `raise_open` (`select id from core.bills where session_id = %s`) | 13,784 | 46,720,999 | 26,828 | |
| `text/bulk.py` `seen` (`... where source = %s and path like %s`) | 1,821 | 27,417,990 | | |

`core.bill_version_diffs` is 2 GB, with primary key (from_version_id, to_version_id);
`core.bill_minhash` is 973 MB.

## Decision

### Standing rules for every task

1. **No per-item query may scan a large table.** A statement that runs once per bill, version,
   job or file reads through an index. Check its plan as a generic plan
   (`set plan_cache_mode = force_generic_plan`, then `prepare` and `explain execute`), because
   pg8000 and Supavisor reuse prepared statements and run the generic plan. Prefer a statement the
   planner cannot get wrong: equality on a whole key and no join, over a join whose method depends
   on statistics.
2. **Read only what you need.** Filter in SQL. Never fetch a whole table, or every candidate, to
   filter it in Python.
3. **Read once per run.** Cache a stable lookup for the run. Scope the cache to one run, or to one
   jurisdiction and session, and say in a comment when it is refreshed. A cache never serves data
   across a commit that changes what it holds.
4. **Read deltas.** Use a cursor or `changed_at`, not a full re-read every few minutes.
5. **Bound concurrency** of jobs that read or write a lot.
6. **State the cost.** Every pull request that adds a periodic job or a per-item query states its
   expected rows and pages per run.

### The fixes

1. **Neighbour diffs.** The delete joined `unnest(from[], to[])` to the 2 GB table. Locally the
   generic plan uses the key; but once the planner prefers a hash join (shown locally with
   `enable_nestloop = off`), the same statement reads the whole table and every `diff_versions`
   job, which matches production's 11,800 pages a call. It is now one statement a pair,
   `delete ... where from_version_id = %s and to_version_id = %s and not exists (... j.dedupe_key
   = %s)`, with no join, so every plan reads the primary key and `jobs_diff_versions`. A round
   publishes one text per bill, so it sends at most one such statement per text.
   Expected: one statement per text that lands between two neighbours, about 6 pages each.
2. **Related bills.** The candidate read sent every bill that shared a band (up to 5,000), each
   with its 126-value signature, and looked up each one's bill row; Python kept those at 0.25 or
   more. Common bands match many bills, so most of what it read and sent was thrown away. Now the
   database counts each candidate's equal signature values and sends only the candidates with at
   least `MIN_SAME` (32 of 126, the least count whose share is 0.25 or more by the same float
   division), with no signature, and joins `core.bills` only for those. The `limit 5000` stays
   inside, on the band read, so the same candidates are compared and the same matches qualify;
   the ranking is unchanged. As before, when more than 5,000 bills share a band, which 5,000 are
   compared is the plan's choice.
   A bill's own job (notify on: a text publish, the `--related` backfill) whose signature is the
   stored one now stops after reading it, with no candidate read. A recheck (notify off), which a
   new signature queues for the bills it matched so they list it back, always runs; it now has its
   own dedupe key (`related_bills:<bill>:recheck`), so a bill's own waiting job, which may skip,
   can no longer swallow it. Before, the bill's own job would have recomputed instead.
   Expected per job: own job, unchanged: 2 statements, about 6 pages, 0 candidate rows. Otherwise
   one candidate read sending only the matches (at most 20 kept).
3. **raise_open.** It read the current sessions, then every bill of each, one statement a
   session, and sent every id back to raise the pending jobs of a few. It now reads, in one
   statement a run, only the current-session bills that have a pending `fetch_text` job whose
   priority is above its tier, then raises them as before, a thousand bills a statement.
   Expected: one read a run sending the bills to raise (usually none to a few hundred).
4. **bulk.seen.** It read every remembered marker under a prefix, a whole session's for Texas and
   Illinois, by a `like` that no generic plan can turn into an index range, so it also filtered
   all of the source's rows. `seen` now returns a `Markers` map that reads a folder's markers when
   one of its files is first looked up, once a run, through a new index
   `bulk_text_files_path_c (source, path collate "C")`: in byte order the paths under a prefix are
   one range. Iterating, counting or comparing the map reads the whole prefix once, so a caller
   that needs every marker gets the same dict. The map lives for one run and is refreshed by the
   next. Expected: the markers of the folders a run walks (Texas walks only changed groups).
   The text listings job (`text/listings.py`, owned by another task) still needs every marker of
   its state once a run; narrowing it needs a change in that file.
5. **Cron.** The text fleet runs with 2 writers instead of 4. The heavy hourly jobs start 15
   minutes apart: the text listings at :11 (was :40), `kestrel_ml.members` at :26 (was :47, now
   under its own `flock`), `kestrel_ml.dashboards` at :41, none on a minute of the search index's
   every-5-minutes start (:03, :08, ...).

## Consequence

- Each fix has a test that failed before it (`services/ingest/tests/test_k706_read_efficiency.py`):
  a generic-plan `EXPLAIN` under each planner preference for the diff delete, and counts of the
  statements and rows each read sends for the others, with the old candidate read run beside the
  new one to show the same matches.
- Skipping an unchanged bill's own job means a bill no longer catches up on changes elsewhere
  that never queue a recheck for it (another bill's text drifting away from it). Before, that
  only happened by chance, when one of the bill's own older versions got text.
- A recheck and a bill's own job can now both wait for one bill; both write the same rows, and
  their deletes run in one order, so they do not deadlock.
- Migration `k706_bulk_text_path_c` builds an index on `ingest.bulk_text_files` (one row per
  remembered file) with `lock_timeout = '10s'`, so it gives up instead of queueing the bulk runs'
  writes behind a long lock wait.
