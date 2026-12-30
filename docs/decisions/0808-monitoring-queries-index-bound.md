# 0808 Bound health checks and latency collection by index

K-907, 2026-12-20

## Context

Supabase Small has 2 GB of RAM for about 40 GB of data. Over 11 days
pg_stat_statements recorded 6.3 TB of reads. With the disk I/O budget
exhausted, page requests waited on DataFileRead. The runs heap alone held
549,000 rows in 199 MB.

| Query | Calls | 8 KB blocks read per call | Share of reads |
| --- | ---: | ---: | ---: |
| Health snapshot | 2,486 | 15,453 | 4.6% |
| Bill data | 2,441 | 14,902 | 4.4% |
| Snapshot variant | 707 | 5,935 | 0.5% |
| Latency collection | 227 | 191,041 (1.5 GB) | 5.2% |

## Decision

Every five minutes, seek to each successive distinct adapter and jurisdiction
in runs_live_health and union those keys with freshness targets. Read the
latest start from runs_live_health and the latest success from
runs_succeeded_jurisdiction, filtering successes to live runs. Count only
the past 24 hours of failures.

For bill data, pair each jurisdiction with its primary adapter, including
BILLSTATUS for Congress. Add Open States for each bill-data target.
Seek the latest start in runs_adapter_started for primary feeds and in
runs_live_health for Open States so bulk dumps are skipped. Take the
latest qualifying finish separately, excluding future finishes (0303).
The only new index, runs_bill_fetch, serves BILL_DATA_SQL's finish lookup.
It includes partial successes and first loads except Open States dumps.
The live-only index misses first loads and the success index misses partials.
Limit migration lock waits to 10 seconds and statements to 10 minutes.

Collect two overlapping days every 15 minutes and 14 days daily at 04:11
under the same lock. Log a skipped daily pass after a 300-second lock wait.
Both refresh the 30-day report (0778). Decode the
event's hex prefix to seek by bill and action hash in the existing unique
index on 3.9 million actions. Match the occurrence suffix exactly.

## Consequence

Even a dormant source without a target remains visible. The new index
costs storage and adds work on qualifying writes. Evidence arriving after two days can wait
until the daily pass and must still fall within its 14-day window.
After deployment, compare production blocks read per call against the
baseline above and verify the query plans with EXPLAIN (ANALYZE, BUFFERS).

## Measured before merge

`EXPLAIN (ANALYZE, BUFFERS)` of the new snapshot query on production (2026-12-20, existing indexes
only): 2,505 shared blocks read and 9,130 hit, 1.6 s, 233 rows, every runs lookup an index scan
(runs_live_health, runs_succeeded_jurisdiction, runs_live_failures). The old query averaged 15,453
blocks read a call over 2,486 calls. The bill-data and benchmark reads are measured from
pg_stat_statements after deploy.
