# 0388 Kestrel-1 runs the archbox's full job set, behind the archbox's slot limiter

- Date: 2026-11-30
- Task: K-315
- Builds on: decisions 0043 (remote worker jobs), 0079 (shared host pacing), 0281 (the text fleet
  and the pooled connections), 0288 (the cache warmer every 30 minutes), 0310 (runs give their
  slot back), 0340 (the transaction pooler and the two `kc-slot` lanes), 0366 (K-288, slot-free
  pollers) and 0369 (free sources approved in advance)

## Context

The Kestrel-1 worker server has been down since 2026-11-26 (Azure billing). Since then the
archbox has run the worker's jobs as `kc-*` systemd timers. On the owner's word it also ran every
fast adapter that `infra/cron/crontab` had switched off, plus a few jobs added by hand: 63 lines
in `~/.config/kestrel/cron-extra.txt` on 2026-11-30, about 94 timers in all. Billing comes back
on 2026-12-01, and the owner chose to move the jobs back to Kestrel-1.

The crontab had 45 active job lines and 55 commented-out ones. Installed as it stood, it would
have stopped live tracking for about 50 legislatures. The archbox also gates every job behind a
two-lane connection limiter, `~/.local/bin/kc-slot`, which the repo did not have. On 2026-11-27,
turning about 50 adapters on without it filled the normalizer's connection pool.

## Decision

1. **Every archbox job has its line in the crontab, at the archbox's schedule.** Each commented
   line the archbox runs is on, with its own `flock -n` lock and log. Its "OFF until the owner
   turns it on" note is now one sentence saying it is on, and why. The Congress votes runner
   moves from every 15 minutes to every 5 (`2-59/5`, the K-106 line). The text fleet takes
   `--writers 4`, as on the archbox. The House floor's 30-second timer (`*:*:00,30`) is the
   existing pair of lines: one at the minute and one after `sleep 30`, on one lock. The
   archbox's `committees`, `congress-committees` and four `fiscal-*` jobs already had active
   lines at the same times. The crontab now has 98 active job lines and 1 commented one.
2. **Two schedules follow their decisions, not the archbox's timers.** Idaho stays at every
   5 minutes (decision 0366; the archbox timer was still at 15) and the cache warmer at `4,34`
   (decision 0288; the archbox timer was still at 15 minutes). In both cases the decision was
   made later than the timer was written, and the timer was never brought up to date.
   `test_k315_crontab.py` lists both cases.
3. **Hawaii is on.** Its line had also waited for the Hawaii LRB to answer about the
   `data.capitol.hawaii.gov` host (decision 0173). That host's `robots.txt` allows every path and
   the data is free, so decision 0369 approves it in advance. The archbox has run it since
   2026-11-27.
4. **`infra/worker/slot.sh` is a port of `kc-slot`.** It keeps the same job key (the module
   after `-m`, else `cmd-<md5>`) and the same lanes: a catch-up lane of `KC_LONG_SLOTS` (7) and a
   live lane of `KC_LIVE_SLOTS` (20). It keeps the same catch-up and free patterns, and the same
   first-come queue per lane, keyed by module and command hash. Entries are dropped after
   `KC_QUEUE_LIVE` (600) seconds untouched. A job retries every `KC_RETRY` (15) seconds for up to
   `KC_WAIT` (3000) seconds. The skip line reads `kc-slot: no free <lane>-lane database slot
   after <n>s (<k> waiting longer), skipped`. There are three differences:
   - Slots and the queue live in `/var/lib/kestrel/slot` (`KC_SLOT_STATE`, `KC_SLOT_PREFIX`),
     not a user's `/tmp`. `bootstrap.sh` already gives the deploy user `/var/lib/kestrel`, and
     `deploy.sh` creates the directory before it installs the crontab. A slot is a `flock` on its
     file, so a reboot frees every slot, and stale queue entries age out.
   - A skip exits 75 by default (`KC_SKIP_EXIT`). On the archbox only the daily units set 75, so
     that systemd could retry them; cron ignores the code.
   - The disabled check below.
5. **Every crontab job but the free keys runs through it.** The form is `flock -n <lock>
   /srv/kestrel/infra/worker/slot.sh /srv/kestrel/infra/worker/run.sh python -m ...`. Lines
   that had no `flock` keep none (maintenance, backup, members, the Washington sessions and
   cutoffs). The free keys keep their direct lines: `alerts`, `reports`, `warm`,
   `text.requests` and `text.fleet`. The Open States dispatcher (`scheduled-all.sh`) runs
   through it as a `cmd-` key in the catch-up lane. Its per-state runs do not inherit the slot,
   so a run that outlasts its pass does not keep it.
   - A few jobs ran outside `kc-slot` on the archbox: `text.worker`, `kestrel_ml.dashboards`,
     `kestrel_ml.members` and `districts.tiles`. They now take a catch-up slot, as their keys
     say. Each is one connection at a time, and the catch-up lane has 7 slots.
6. **Only one host runs the jobs.** When `/etc/kestrel/worker.disabled` exists
   (`KESTREL_WORKER_DISABLED_FILE`), `slot.sh` and `run.sh` log `worker disabled on this host`
   and exit 0. They do this before they queue, read a secret, or connect. `run.sh` covers the
   free pollers, which skip `slot.sh`, and the manual worker-job commands.

## Switching over (owner, 2026-12-01)

Shared pacing (decision 0079) keeps two workers polite to each host. It does not stop two
workers from running the same backfill or polling the same feed twice, so only one host may run
the jobs at a time.

1. On Kestrel-1, before its first deploy after billing returns, run
   `sudo touch /etc/kestrel/worker.disabled`. Then deploy (`deploy.sh` installs this crontab and
   `/var/lib/kestrel/slot`). Every cron start now logs `worker disabled on this host` and exits.
2. On the archbox, stop the jobs: `systemctl --user stop 'kc-*.timer'`, then
   `systemctl --user disable 'kc-*.timer'`. The archbox's `run.sh` checkout follows main, so
   `touch /etc/kestrel/worker.disabled` there as well (as root) to stop any start that is still
   due. Wait for the running `kc-*` services to finish (`systemctl --user list-units 'kc-*'`).
3. On Kestrel-1, `sudo rm /etc/kestrel/worker.disabled`. The next minute's cron starts run.
4. To move back, do the same in the other direction: create the file on the host that stops
   before the other host starts.

## Consequence

- About 50 more legislatures stay live after the move, as they are today on the archbox. Each
  fast adapter's first run is already behind it, because the archbox ran the silent backfills, so
  no line starts a new multi-hour backfill.
- The limiter's pool budget is unchanged: 27 slots across both lanes, on the transaction pooler
  (decision 0340). If Kestrel-1 runs on the session pooler (`KESTREL_POOL_MODE=session`), each
  slot is a server connection, and 27 is more than the normalizer's pool. Keep transaction mode.
- A daily job that finds its lane full for 50 minutes loses its day on cron. On the archbox,
  systemd retried it 10 minutes later. The catch-up lane has 7 slots, and the daily jobs are
  spread from 03:17 to 13:23 UTC, so this should be rare. A skip is logged in the job's own log.
- `test_k315_slot.py` runs the script with its own slot directory and checks the lanes, the
  free keys, the wait and skip, the queue order and the disabled file. `test_k315_crontab.py`
  checks the archbox job set, the modules, the locks and the `slot.sh` wrapping.
