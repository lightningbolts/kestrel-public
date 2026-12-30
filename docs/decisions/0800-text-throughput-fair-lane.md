# 0800 Text fetching throughput and a fair catch-up lane

- Date: 2026-12-19
- Task: K-897
- Technical spec section 5, decisions 0281, 0312, 0366, 0687, 0796 and 0797

## Context

Measured by the coordinating session with production SQL at 21:35 UTC on 2026-12-19 (the brief's theory, a fleet that claimed nothing, did not hold): 9,345 fetch_text jobs pending, 2,085 of them due, and every
due one on one host, `www.azleg.gov`. Its robots.txt sets `Crawl-delay: 120`, which `PoliteClient`
obeys (AGENTS.md rule 12; decision 0545), so the host takes one PDF every two minutes, at most 720 a
day. The median fetch_text job was locked 236 seconds: the worker that claimed it waited out the
host's booked slot (`ingest.host_pacing.next_at` about 300 seconds ahead). Every other site's queue
was empty. The text fleet was not broken: its log line `backlog raised 0 open jobs` counts newly
enqueued jobs, and it was fetching Arizona at the same pace.

The main text worker (every 5 minutes, catch-up lane) also claimed Arizona fetches and slept through
the Crawl-delay while it held one of the lane's two slots: one run held it 3.5 hours using 9 seconds
of CPU. Daily catch-up jobs (orders, people, members, lda, fiscal, statutes links, the Open States
all-state runner) then waited their 3,000 seconds and skipped; executive orders last ran 2026-12-15.

## Decision

Leave scheduled backlog fetching to the slot-free fleet. Its site threads can
wait independently without a connection (0281, 0366). Cron passes --no-fetch
to the main worker, superseding the shared fetching part of 0312. Reader requests
and manual fetches still work. A budget alone would still spend catch-up time
waiting on sites.

The fleet's claim counts a site against its limit only when it has a due job, so sites whose
jobs all wait for a later run_after cannot crowd out one with due work (no such case in
production today: three hosts held every pending job). Its site thread's wait for a booked slot now checks for a stop
every second, so a fleet stopping at the end of its hour returns an unstarted job at once instead
of sleeping out a 120-second Crawl-delay. Keep one claimer, two writers and the existing lease
rules. Arizona's backlog still moves at its Crawl-delay; no rule allows faster.

The fleet claims by host, so a fetch_text job with no host key (its version was missing when it
was queued) is never the fleet's. The scheduled worker still settles those, and only those,
through fetch_text's own checks (`claim(hostless=True)`, index `jobs_hostless_claim`). None were
pending on 2026-12-19; the pass keeps them from waiting forever.

Cron also passes `--no-related`: the live-lane related runner (decisions 0796, 0797) drains the
related_bills rebuild, and 301,622 of those jobs would otherwise fill every 15-minute budget
before the compare, detail and direction passes. The K-68 due-date recording runs on every run,
budget or not; it is one query and a few writes.

Limit the main worker's entire run to 15 minutes by default (--budget-minutes).
Finish an active job and return a claim that crosses the deadline without charging
an attempt. The live-lane related-only runner keeps its job limit. Both commands
print counts every five minutes even during a blocked call.

The three state text loaders (Texas, Illinois, Massachusetts; K-248) leave the catch-up lane for
the live lane under one shared lock, `/tmp/kestrel-state-text.lock`, 17 minutes each at :12, :32
and :52 (Texas `flock -n`; Illinois and Massachusetts `flock -w 300`, so a late finish delays
the next by minutes instead of skipping it). Before, each asked for 55 minutes an hour and, with the bulk listings (50 minutes), they
asked for 215 slot-minutes an hour of a lane with 120, so slot.sh's queue (9 waiting on
2026-12-19) never reached the daily jobs. One loader writes through `publish_texts` at a time,
which is no more than shared the catch-up lane before (decision 0687): one extra connection at
most, inside the live lane's 20-slot cap. Each loader gets about a third of the hour it was
scheduled for; in practice they were skipping most hours. The bulk listings, embeddings,
dashboards, members and every daily job stay in the catch-up lane, whose demand is then about
50 minutes of listings plus the daily jobs. No slot or pool size changes.

Readers' compare_bills jobs (at most COMPARE_RUN_LIMIT a run) run before the main pass, so a
long summarize backlog cannot spend the budget before them; detailed summaries and policy
direction run after the main pass while budget is left.

## Consequence

On exit slot.sh can admit the longest waiting catch-up jobs. A slow job may
overrun the deadline and later passes may wait for another invocation. No slot
or pool sizes change. Compare fleet claimed, in-flight and done counts with due
jobs by host and check daily job logs for skips after deployment.
