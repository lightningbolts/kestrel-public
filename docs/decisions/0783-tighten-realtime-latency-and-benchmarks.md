# 0783 Tighten real-time alert dispatch, poll intervals, and latency reporting

K-878, 2026-12-18

## Context

Production alert latency benchmarks on `/health` surfaced three issues:

1. Instant deliveries sat at 20–22 s (`detected → delivered` p50) because `alerts/send.py` still
   held instant email and Slack groups for `MERGE_WINDOW = 15 s` with a 2 s dispatcher poll loop.
2. Long-running pollers across Congress and fast-adapter states defaulted to `DEFAULT_EVERY = 15 s`
   and `SWEEP = 300 s`, pushing Washington `posted → detected` to 70 s p50 (96 s p95) and leaving
   wider gaps when a probe missed a change.
3. The `/health` latency table hid per-hop observation counts (`n=`) and did not distinguish
   future-dated actions (negative calendar lag, e.g. IN −25 d, ME −7 d, WV −1 d) or historical
   actions ingested on live runs (>14 d, e.g. KS +310 d, CT +309 d, VA +23 d) from normal
   live-day calendar lag.

## Decision

1. Shorten `MERGE_WINDOW` in `services/ingest/src/kestrel_ingest/alerts/send.py` (shared by
   `alerts/slack_send.py`) from 15 seconds to **5 seconds**, and lower the default `--every`
   interval in `alerts/__main__.py` from 2.0 seconds to **1.0 second**.
2. Lower `DEFAULT_EVERY` in `services/ingest/src/kestrel_ingest/fast/live.py` from 15.0 seconds to
   **10.0 seconds** (matching `MIN_EVERY`) and `SWEEP` from 300.0 seconds to **120.0 seconds** for
   all in-session long-running pollers (Congress and fast-adapter states).
3. Add `date_lag_future_count` (`date_lag_days < 0`) and `date_lag_historical_count`
   (`date_lag_days > 14`) per jurisdiction group in `benchmark/report.py` without altering the
   raw `date_lag_days` distribution.
4. Display per-hop `n=` observation counts and non-zero future/`>14d` calendar-lag anomaly counts
   in `apps/web/app/health/LatencyBenchmarksTable.tsx`.

## Consequence

- Instant email and Slack alerts dispatch roughly 5–6 seconds after detection instead of 17–22
  seconds, while still merging bursts from a single bill commit.
- Every in-session long-running poller probes 50% faster (10 s) and runs safety sweeps 2.5x more
  often (2 min), while honoring the existing `MIN_EVERY = 10 s` politeness floor.
- Small probe samples (such as `n=2` for Congress) and calendar-lag anomalies are immediately
  visible on `/health` without masking raw metrics.
