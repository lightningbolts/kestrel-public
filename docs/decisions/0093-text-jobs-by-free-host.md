# 0093 Text workers take a job whose host is free

## Context

On 2026-11-25 the text queue held about 160,000 `fetch_text` jobs across a dozen sites (GovInfo,
California, New York, Illinois, Massachusetts, New Jersey, and others). A worker took jobs only in
`priority, run_after, id` order, and the jobs of one site sit together in that order: the live
Congress jobs come first, and a backfill queues one state's versions after another. Rule 12 lets
a worker fetch one page a second from a site (decision 0079), so every worker waited on the same
site's next slot. In the 20 minutes measured, 612 jobs finished, all from GovInfo, while the state
sites were idle. At that rate the queue would take about four days.

## Decision

- `ingest.jobs` gets a `host` column. A trigger fills it for each new `fetch_text` job with
  `ingest.url_host(url)` of its version (the URL's host name in lower case, as Python's
  `urlsplit(url).hostname`). Migration 0020 fills it for the open jobs, and a partial index on
  `(host, priority, run_after, id)` for pending jobs finds each host's next job.
- `claim(..., spread_hosts=True)` first takes the next due job of a host whose
  `ingest.host_pacing` slot is free within a second, in the usual order among those hosts. When
  no free host has a job, it falls back to the plain order, which also covers a host never
  fetched (no pacing row yet) and leases that ran out. The text worker claims its fetch jobs this
  way. Other job kinds keep the plain order.
- Priority still decides among free hosts, so live jobs go first wherever they can be fetched now.

## Consequence

N workers fetch from up to N sites at once, each site still at one request a second. The number
of workers is bounded by the Supabase session pooler (15 connections, shared with the web app
through Hyperdrive, the bill load, and the worker server), so the pool size, not the queue order,
now sets the text rate.
