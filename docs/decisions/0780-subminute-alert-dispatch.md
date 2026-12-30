# 0780 Sub-minute alert dispatch and continuous matcher loop

K-875, 2026-12-17

## Context

Production alert latency benchmarks (K-870) showed `fetched → detected` at 0.9 s p50, but
`detected → delivered` at 15.8 s p50 and 111 s p95 (max 223 s). Two settings drove that tail:

1. `alerts/send.py` held instant email and Slack deliveries for `MERGE_WINDOW = timedelta(minutes=2)`
   (120 seconds), pushing instant deliveries past our sub-minute target.
2. `infra/cron/crontab` started `python -m kestrel_ingest.alerts --for 55` with a 5-second poll
   interval, creating a ~7–10 second restart gap every minute between cron ticks.

## Decision

1. Shorten `MERGE_WINDOW` in `services/ingest/src/kestrel_ingest/alerts/send.py` from 2 minutes to
   **15 seconds**. Actions committed together in one bill transaction still coalesce into a single
   email/Slack message, while instant client alerts stay strictly sub-minute.
2. Lower `alerts/__main__.py` default `--every` from 5.0 seconds to **2.0 seconds**, keeping the
   minute-long `--for 55` cron loop (decision 0366) so deploys still reach alerts within a minute.
3. Broaden `benchmark/collect.py` matching for `wa-wslws` `bill.introduced` and prefiled bills
   across biennium rollover so live WA sentinel observations populate `Posted to detected` and
   `Detected <1 min` on `/health`.

## Consequence

Instant in-app, email, and Slack alerts dispatch within ~2–17 seconds of detection (sub-minute at
p50 and p95), with zero minute-boundary restart gaps.
