# 0303 Bill data freshness per legislature, and a health job that fails loudly

- Date: 2026-11-28
- Task: K-222

## Context

On 2026-11-28 the newest stored action for most states was dated October 26 to 30, 2026, though Ohio, Pennsylvania, New Jersey, Michigan, and Massachusetts held floor sessions in November. Nothing alerted. The causes:

1. The Open States scrapers (`infra/openstates/scheduled-all.sh`) ran for Oregon only. The other states wait for the K-03 `k03-done` marker on the worker server. The K-03 load finished on the archbox on 2026-11-27, and Kestrel-1 has been down since 2026-11-26, so no other state was ever scraped into `os` (it holds 304 Oregon bills). Every other state's bills came from the Open States monthly bulk file (2026-11, current to about October 30), which the K-03 backfill loads with `kind = 'backfill'`.
2. The fast adapters written to replace those scrapers (OH, PA, NC, SC, NV, MT, NE, WI, VA, MO, MS, and others) are scheduled only on the archbox stand-in, and none had finished a first run: the database slot gate gave the long lane to the jobs on short timers.
3. The health check (decision 0019) checks each adapter's live runs, and a target marked "only in session" is not checked out of session. An adapter that never ran showed "Out of session" for a state between sessions. A state fed only by the bulk file had no adapter row that could go stale. No alert channel is set on the archbox, and the job exited 0 with stale adapters, so the health log was the only trace.

## Decision

1. **One `bill-data` row per legislature.** Migration `k222_bill_data_freshness` adds an `ingest.freshness_targets` row `('bill-data', <jurisdiction>, 2 days, in_session_only false)` for each of the 50 states, DC, Puerto Rico, and Congress. The health check writes an `ingest.adapter_health` row for each, so `/health` shows it with the adapters.
2. **What counts as a fetch.** The finish time of a `succeeded` or `partial` run of one of the jurisdiction's bill sources: its primary fast adapter (`fast.registry.primary_sources`), Open States `live` runs, and BILLSTATUS for Congress. A fast adapter's first load (`kind = 'backfill'`) reads the legislature, so it counts. An Open States backfill reads the bulk file, so it does not.
3. **When it is stale.** At a check where either holds:
   - no fetch within 2 days, in session or not (fast adapters check daily out of session, so 2 days is a missed day plus slack); a source that never fetched is stale;
   - the jurisdiction is in session (same rule as decision 0019) and its newest action dated on or before its own today (`core.bills.last_action_on`, decision 0108) is more than 14 days old, or there is none.
   A future date (an effective date such as Georgia's 2028-07-01, a scheduled hearing) is legitimate data and stays as stored; it never counts as a new action. The lag is the larger overrun. Alerts and recoveries follow decision 0019 (twice in a row, one notice per channel). The notice adds the newest action date.
4. **The job fails loudly.** `python -m kestrel_ingest.health` exits 1 at every check while any source with a target would alert (stale twice in a row, or failing), and names each on stderr, so `health.log` and the systemd unit on the archbox (or cron mail on Kestrel-1) show it even with no alert channel.
5. Per-adapter rows are unchanged.

## Consequence

- On the day it ships, 34 legislatures are stale (no fetch in 2 days) and California is stale as in session with no new action since September 30. The health job exits 1 until they recover. That is the intent.
- Fourteen days in session with no action can be a real break (a holiday recess). The alert then says so, and it closes by itself when the next action is stored.
- A new fast adapter shows its state as stale until its first load finishes.
