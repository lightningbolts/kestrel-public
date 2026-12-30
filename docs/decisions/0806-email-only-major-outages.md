# 0806 Email only for major ingestion outages

- Date: 2026-12-20
- Task: K-903

## Context

After K-901 went live, the owner received about 20 emails in 11 hours. Almost all
reported a single failing source and its recovery 5 to 15 minutes later. None
required intervention. The owner asked for email only during a major outage.

In the 14 days ending 2026-12-20, 588 of 676 source incidents lasted under 30
minutes, 53 lasted 30 minutes to 2 hours and 35 lasted over 2 hours. Of the 29
still open, most reflected chronic conditions such as no new legislative action
outside a session.

Using the sustained failure definition below, ordinary days peaked at four down
sources. Five-minute buckets recorded one down 748 times, two down 369 times,
three down 55 times and four down twice. During the December 9 outage from
09:43 to 10:48 UTC, the count rose from 7 to 9 to 11 and stayed high for about
an hour. Across roughly 29,700 successful live runs per day, the longest gap
between successes was two minutes.

## Decision

This amends decisions 0019 and 0804. It also amends decision 0497 to make
worker-deploy incidents page-only. The person shipping checks each deployment.
It amends spec section 12 so an adapter that misses its freshness target twice
in a row shows an incident on the health page instead of sending email or Discord.
All individual source incidents are page-only. No channel
sends an alert or recovery for one, even if a previous alert was recorded.

Open one shared incident with adapter `major-outage`, empty jurisdiction and
reason `outage` when either or both conditions hold.

- **Pipeline stopped.** No successful live run finished within 15 minutes.
  Worker deployment checks do not count.
- **Broad failure.** At least five sources and at least 10% of eligible sources
  are down. Round the percentage up and record the resulting threshold in detail.
  Eligible adapter and jurisdiction pairs exclude bill-data, worker-deploy and
  no_target rows. Include pairs with a target of at most one hour or a current
  failing status. Count an eligible pair as down when its incident has been open
  for at least 15 minutes and its current status is stale or failing, regardless
  of the opening reason.

Alert again only for a new cause during the same outage. Name it in the subject
and give the original start time and cause in the body. Record successful causes
in sorted notified_kinds and track each channel's deliveries by cause set.
Include the sorted new causes in the email key so retries keep the same key.

Refresh the total and first 25 sorted labels while the outage continues. Start
the recovery clock at the first clear check. Either condition returning resets
the clock. Close after 15 continuous minutes clear. Keep decision 0804's channel
selection, fallback, retries and email idempotency. Send recovery only to channels
that received the alert.

## Consequences

The thresholds separate the observed outage from ordinary source failures.
Individual failures still appear on `/health` and in `health.log` and affect the
exit code as before. Operators must use those records to investigate isolated
failures. The check runs on the worker and needs database access, so it cannot
report a dead host or an unreachable database. K-905 tracks the outside heartbeat.
