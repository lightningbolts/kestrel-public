# 0366 Continuous pollers: readers' text requests stay up and open a run only for work

- Date: 2026-11-29
- Task: K-288
- Builds on: decisions 0221 (readers' text requests), 0310 (leased connections), 0312 (the text
  fleet), 0340 (the transaction pooler and the two kc-slot lanes), 0352 (Idaho incremental)

## Context

Bill text was the largest measured load on 2026-11-29: 994 `bill-text` runs a day and 63.7 of
about 160 slot-hours a day. Most of the runs came from `text.requests`. Cron started it every
minute with `--for 55`. Each start launched `uv` and `schema_guard` (two connections), opened an
`ingest.runs` row, and then ran a full pass every 5 seconds whether or not a reader had asked for
anything. On the archbox it ran under `kc-slot` in the live lane, so it held one of the 20 live
slots for about 57 seconds of every minute.

Measured on the recorded HB 1128 fixtures against the local database (statements and commits
counted on the connection; a commit is a round trip):

| Step | Statements | Commits | Round trips |
| --- | --- | --- | --- |
| One idle pass (`run_pass`: two claims, each with its lease expiry) | 7 | 2 | 9 |
| Open and close a run (`start_run`, `finish_run`) | 5 | 3 | 8 |
| `has_work` (new: one `exists` query) | 1 | 1 | 2 |

The text worker (`text.worker`) used a raw connection for its whole run, through PDF downloads,
robots.txt reads and model calls that take 10 seconds or more.

## Decision

1. **`text.requests --hours 1` is a long-running poller.** Every 5 seconds (`--every`) it runs
   `has_work`: one statement, two probes of `jobs_kind_claim`, that asks whether a
   `text_request` job, or a priority-1 `fetch_text` or `diff_versions` job, is due. It opens an
   `ingest.runs` row only when one is, runs passes in that row (at once while a pass finds work,
   every 5 seconds while work is due but its sites are paced), and closes the row when nothing is
   due. It also opens one row an hour with nothing due. That heartbeat pass runs the claims, so a
   priority-1 job whose runner died goes back to pending even if no reader asks again (the fleet
   does this too). After an hour it closes any open row and exits, and the one-minute cron line
   and its flock start it again, as for the text fleet, so new code is picked up within an hour.
   Latency is unchanged. A request is seen within 5 seconds, as before, and is fetched in the same
   way. `--for` keeps its old meaning for manual runs and the tests.
2. **The text runners hold a `LeasedConnection`.** `text.worker` and `text.requests` open
   `worker.leased(url)`, a lease with a 5-second grace. The fetcher (`LeasedFetcher`: `get`,
   `allowed`, and every other call) and the summary model (`LeasedModel`) run inside the lease's
   `waiting()`. A wait that outlasts the grace with no transaction open gives the connection back,
   and the next statement opens it again. 5 seconds is longer than a usual PDF download, so most
   fetches keep their connection, while a slow site or a model call does not hold one. On the
   transaction pooler an idle client holds no server connection anyway. The release matters on a
   session-mode connection, such as Kestrel-1's if it comes back.
3. **Reports stay up for 59 minutes (`--for 3540`).** The loop and its 5-second passes are
   unchanged, so a report someone asks for starts as fast as before. It starts 24 times a day, not
   1,440. The cost is that a deploy reaches it within an hour, not a minute.
4. **Alerts keep the minute loop.** Alerts are the product's critical path (spec section 10:
   within 60 seconds). A fix to alert code must reach production within a minute of a deploy, and
   `deploy.sh` does not restart running pollers. On the archbox the alerts unit already runs
   outside `kc-slot`, so it holds no slot. What it still costs is 1,440 process starts and about
   2,880 connections a day. That can move to an hourly loop once the deploy restarts the pollers.
5. **Idaho runs every 5 minutes in session** (`infra/cron/crontab`, still commented out until the
   owner turns it on). Decision 0352 made a quiet poll about 11 requests and about 1.5 seconds of
   database time. The 3.5 MB status list has no validators, so this is 288 list reads a day in
   session (about 1 GB). That is one request every 5 minutes to the host, well within rule 12. The
   registry target stays at 15 minutes. It must match the adapter's `ingest.freshness_targets` row
   (the K-105 test), and changing it needs a data migration, which this task does not make. A
   15-minute target over a 5-minute poll gives the health check two missed polls of slack before
   it alerts.
6. **`kc-slot`** (the archbox wrapper, outside the repo): the patch in
   `~/kestrel-runs/patches/kc-slot-K-288.patch` adds a slot-free class, `KC_FREE_RE`. The class
   covers `alerts`, `reports`, `text.requests`, `text.fleet` (long-running singletons, one each by
   their own flock) and `warm` (no database connection). It adds `text.worker`, `lobbying.*` and
   `orders` to the catch-up lane. It also names each queue entry by module and a hash of the whole
   command, so commands that share a module no longer overwrite each other's place in line. The
   lane still comes from the module.

## Estimates: bill-text polling (`text.requests`), per day

From the crontab and the counts above. R is the number of bursts of readers' requests a day; each
burst is one run.

| | Before (`--for 55` each minute) | After (`--hours 1`) |
| --- | --- | --- |
| Process starts | 1,440 | 24 |
| Connections (job and `schema_guard`) | 2,880 | 48 |
| `ingest.runs` rows | 1,440 | 24 + R |
| Idle round trips | 15,840 passes x 9 + 1,440 runs x 8 = about 154,000 | 17,280 checks x 2 + 24 heartbeats x 17 = about 35,000 |
| Idle database wait at 56 ms a round trip | about 2.4 hours | about 0.5 hours |
| Slot-seconds (archbox live lane) | about 1,440 x 57 = 82,000 (22.8 slot-hours) | 0 with the kc-slot patch; 86,400 (one slot held all day) without it |

All `bill-text` runs a day, from the crontab: up to 1,440 (requests) + 288 (worker) + 24 (fleet)
before, of which 994 were measured. After: 24 + R + 288 + 24, so about 340 plus readers' bursts.
The fleet's 24 slot-hours were never in a slot on the archbox (its unit runs outside `kc-slot`),
and they are not changed here.

## Consequence

- Rules 3, 4 and 12 hold. Fetches go through the same `fetch_text`, which stores the payload
  before parsing and cites the run that fetched it. A run is open whenever a fetch happens, because
  passes run only inside one. Host pacing is the same `PoliteClient` and shared pacing.
- **`text.requests --hours 1` must not run under `kc-slot` without the patch.** It would hold a
  live slot all day. The owner's deploy changes the archbox unit (below) and installs the patch.
- A reader's request that arrives while the poller restarts waits at most the gap to the next
  minute, as before.
- Archbox deploy (owner's session): in `~/.config/systemd/user/kc-text-requests.service`, change
  `--for 55` to `--hours 1` and drop the `kc-slot` wrapper, as `kc-text-fleet.service` has it. In
  `kc-reports.service`, change `--for 55` to `--for 3540`. In `kc-id-legislature.timer`, change
  `OnCalendar` to `*-*-* *:00/5:00 UTC`. Run `systemctl --user daemon-reload`, then apply the
  kc-slot patch. The running minute processes finish on their own; the next timer tick starts the
  new form. On Kestrel-1, `deploy.sh` installs the crontab.
