# 0370: The no-host claim index leads with kind

## Context

A text claim with `spread_hosts` (decision 0093) takes a free host's job only when no due job with no host has a higher priority. That check filters on the claim's kinds, but `jobs_hostless_claim` was on `(priority, run_after)` alone. Every fetched text queues summarize, summarize_detail and related_bills jobs, which have no host and which no worker runs yet (the ML service is deferred). On 2026-11-29 there were 1.2 million of them, 890,000 queued in the last day. The check read all of them on every claim, to find none of kind fetch_text. Claims passed 60 seconds, bill-text runs failed on statement timeouts 103 times in 12 hours, and the slow claims held row locks that the text fleet's hourly priority raise waited on.

## Decision

`jobs_hostless_claim` is rebuilt as `(kind, priority, run_after) where status = 'pending' and host is null` (migration `k291_hostless_claim_kind`). The check takes the most urgent priority per kind through a lateral probe over `unnest(kinds)`, then the minimum. A claim's cost no longer grows with the backlog of kinds it does not claim.

## Consequence

The check reads one index entry per kind it claims. The no-host backlog can grow without slowing text claims. Its own size and who should run it is a separate question for when the ML service starts. The rebuild takes a share lock on `ingest.jobs`, so the migration sets the lock and statement timeouts of decision 0063.
