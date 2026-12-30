# 0051 Congress history events: silent new bills before the K-04 backfill, and no alerts for runs 2 and 96

- Date: 2026-11-22
- Follows: decision 0033 (the first BILLSTATUS run is a backfill unless a backfill has run)

## Context

Rule 5 says alerts never fire on history. Spec section 6 says the first load of BILLSTATUS writes
no events.

On production, the cron runners started before any K-04 BILLSTATUS backfill finished:

| Run | Started (UTC) | Kind | What happened |
| --- | --- | --- | --- |
| 2 | 2026-11-21 19:10 | live | No cursor, no backfill. It ran before decision 0033 was deployed (merged 22:09 UTC), so it was live. 25,039 events, all history of 1,383 bills new to core. It saved a cursor with 1,097 failed URLs to retry, none marked quiet. |
| 96 | 2026-11-22 00:40 | live | Decision 0033 was deployed, but run 2's cursor made the run live. Its retries and new feed items were bills core did not hold, so it recorded their history too: 19,108 events (592 `bill.introduced`, 2,490 `action.added` back to 2025-01-03, 15,170 `sponsor.changed`). The process is gone; the run row still says `running`. |
| 150, 180 | 2026-11-22 03:52, 05:36 | backfill | K-04 `backfill billstatus --congress 118 119`, logged with no jurisdiction. 150 is gone and still says `running`; 180 is running. |

Decision 0033 only covered a run with no cursor. The gap that is left: a live run records the
whole history of a bill that core does not hold yet. The feed lists a bill when anything in it
changes, and its BILLSTATUS file holds every action since it was introduced. Until the K-04 bulk
backfill has loaded the Congress, almost every such bill is an old bill, not a new one. The
runner's own first run (decision 0033) loads only the bills in the feed, so it does not close the
gap.

On 2026-11-22 at 06:33 UTC, `ingest.jobs` held 26,684 pending `match_event` jobs: 7,576 for run 2
and 19,108 for run 96. 17,463 jobs for run 2 were already done. `app.alert_rules` had no rows
and `app.deliveries` had no rows, so no history alert has gone out. But the matcher reads the
rules when it runs a job, so a rule created before the queue drains would match history.

## Decision

1. **Silent new bills before the K-04 backfill.** Until a K-04 bulk backfill run (adapter
   `govinfo-billstatus`, kind `backfill`, no jurisdiction, status succeeded or partial) has
   finished, a live BILLSTATUS run writes each bill that core does not hold yet
   (`core.bill_source_ids` for the source) the way a backfill does, with no events. Bills core
   already holds stay live, so a change to one of them is still news. The run's counts show
   `new_bills_silent`. After the K-04 backfill, a bill core does not hold is a new bill and
   records its events as before. `run_refs` takes an optional `kind_of` to pick the run kind
   for each snapshot. A bill written this way still gets a `fetch_text` job for each of its
   versions with no text, at the text backfill's priority 8, behind live jobs. Otherwise its
   text would wait for someone to run `kestrel_ingest.text.backfill` again.
2. **No alerts for the history already recorded.** Alembic revision `0005` is a data migration.
   It closes as `done` every pending `match_event` job whose event came from a live
   `govinfo-billstatus` run that started before any K-04 bulk backfill finished, and whose bill
   that same run introduced (it recorded the bill's `bill.introduced`). A change such a run
   found on a bill an earlier run had already written is news, so its job stays pending. Each
   closed job
   gets the reason in `last_error`. This is what the matcher itself does for a backfill event:
   done, with no deliveries. The deploy workflow runs it, so no one edits production by hand.
   A fresh database has no such rows, so the migration changes nothing there. Schema.sql does
   not change.
3. **The events stay.** `core.bill_events` rows from runs 2 and 96 stay. Removing them would
   be a delete on production, and their keys in `core.event_keys`, which `core.record_event()`
   writes first, would then point at nothing. The actions, sponsors, and stages behind them are
   the same rows a backfill would have written. The run rows keep `kind = 'live'`, because
   rewriting the run log would make it wrong about what ran.

The test `test_the_first_run_without_a_backfill_is_silent` asserted that the second run records
events, and its only events were the history of three new bills: the bug itself. It now loads
an older HR 9613 first, so the second run's events are a real change. That change is in its own
commit.

## Consequence

- Real changes to new Congress bills are silent until the K-04 backfill finishes. Bills core
  already holds still raise events. If K-04 never finishes, Congress never alerts on new bills.
  That breaks no rule, and the run counts show it.
- Bills that the K-04 run logged as failed are not in core. They load silently only while no
  K-04 run has finished. After that, a live run that finds one records its history. A
  partial K-04 run should be rerun for the bills that failed.
- An old-code BILLSTATUS run that is still running when this deploys can add more history jobs
  after the migration. Today no BILLSTATUS live run is running (run 96's process is gone). This
  read-only query shows any that are left:
  `select count(*) from ingest.jobs j join core.bill_events e on e.event_id = (j.payload->>'event_id')::bigint join ingest.runs r on r.id = e.run_id where j.kind = 'match_event' and j.status = 'pending' and r.adapter = 'govinfo-billstatus' and r.kind = 'live'`.
- Workspace insights and client reports read events from runs that are not backfills, for the
  last 7 days. Until 2026-11-29 they could show run 2 and run 96 events for watched bills. No
  workspace watches a bill today.
- Open States has the same gap in one case. Under decision 0043, a state's first live run is
  live when that state has no finished Open States backfill run. Oregon's first production run
  (run 35) recorded 6,195 history events this way. Their jobs are done and made no deliveries.
  A state whose K-03 backfill run fails, like Alaska's run 142, would do the same on its first
  live run. This decision does not change that. The owner should decide whether a first run
  with no cursor is always a baseline.
