# 0797 The related-bills rebuild runner takes a live-lane slot

- Date: 2026-12-19
- Task: K-894
- Builds on decisions 0796, 0388 and 0340

## Context

K-893 (decision 0796) added `text.worker --related-only` as its own cron line. On the worker
server it never ran a job. `slot.sh` keys a job on its module, and `kestrel_ingest.text.worker`
matches the catch-up lane (`KC_CATCHUP_RE`), which has two slots (`KC_LONG_SLOTS`). On
2026-12-19 the main text worker held one slot for over three hours and the dashboards job held
the other, so the rebuild runner waited its full `KC_WAIT` (50 minutes) and skipped each start.
`ingest.jobs` showed no priority-9 `related_bills` job finished after the deploy.

## Decision

- Add `kestrel_ingest.text.related_runner`, which only calls `text.worker.main` with
  `--related-only` and passes its own arguments through. The crontab line runs it in place of
  `text.worker --related-only`, with the same lock, `slot.sh`, limit and log.
- Its module name matches neither `KC_CATCHUP_RE` nor `KC_FREE_RE`, so it takes one of the live
  lane's slots. That fits the job: a `related_bills` job holds a connection for about a second
  and commits each job, so it has none of the long transactions the catch-up lane exists to
  contain. It is still one process (its flock), so it takes at most one live slot.
- No slot counts, lane sizes or pool settings change.

## Consequence

- The drain decision 0796 expected (about 3,000 jobs an hour) can start. Watch
  `/var/log/kestrel/related.log` for "kc-slot: no free" lines and the v1 and v2 counts in
  `core.bill_minhash`.
- `text.worker --related-only` still works by hand (for example a second process on the archbox
  during the drain).
