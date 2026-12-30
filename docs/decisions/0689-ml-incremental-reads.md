# 0689: The dashboard and member jobs read and write only what changed

- Date: 2026-12-09
- Task: K-708
- Builds on: decisions 0146, 0373, 0378, 0687 (read-efficiency rules, K-706)

## Context

On 2026-12-09 kestrel.joinclick.co was down for about 9 hours. The production database (Supabase, Small compute) ran out of its disk read budget, and our own ingest and ML jobs read the same rows again and again. The same reads used 247 of the plan's 250 GB monthly egress. The owner will not upgrade compute. Under decision 0687, efficiency is now a requirement alongside correctness.

`pg_stat_statements` since 2026-11-28 (role `kestrel_ml`; pages are 8 KB pages read from disk):

| Statement | Calls | Seconds | Pages read | Rows |
| --- | ---: | ---: | ---: | ---: |
| `select exists (select from ingest.runs r where (r.jurisdiction_id = any($1) or ...` (`changes.changed_since`) | 49,271 | 71,208 | 8,182,640 | |
| `insert into ml.dashboard_figures (...)`, variant 1 | 8,688 | 34,103 | 3.6 M | |
| `insert into ml.dashboard_figures (...)`, variant 2 | 8,685 | 33,332 | 18.8 M | |
| `insert into ml.dashboard_figures (...)`, variant 3 | 1,614 | 23,039 | 192,235,741 (about 1.5 TB) | |
| `with x as materialized (select v.session_id, v.chamber_id, v.voted_on, c.vote_id, ...` (`members.votes.COUNT_SQL`) | 9,552 | 26,760 | 19.8 M | |
| `with f as materialized (select f.chamber_id, f.grp, ...` (`figures.insert_figures`) | 6,073 | 22,215 | 13.8 M | |
| `delete from ml.member_party_breaks where jurisdiction_id = $1` | 2,360 | | | 27,097,233 deleted |

What each one was:

- `changed_since` ran once per scope per job, for about 56 dashboards, every district map, and every legislature's voting records. That is about 200 runs an hour, and each one scanned `ingest.runs`: no index leads with `finished_at`.
- `insert into ml.dashboard_figures (...)` is `insert_figures` as it was before K-453 (2026-12-04); `with f as materialized` is the same function since then. `pg_stat_statements` keeps one entry for each panel query that `insert_figures` wraps, so each variant is one panel. The truncated text does not say which, but only two of them read casts, so only those can read on that scale: party unity (`panels.unity`) and the maps' vote scores (`maps._insert_vote_scores`). Variants 1 and 2, at about 8,700 calls, match about 56 legislatures an hour over the days before decision 0373 took effect. Variant 3, at about 119,000 pages a call, is a whole session of floor casts. Every U.S. House map (one per state) read every House cast to score its own districts. Any event in Congress, which comes nearly every hour, recounted every one of those maps. A legislature's maps and its unity panel read every cast again on any event, a new action included.
- Every recount deleted each panel (its figures went with it) and inserted every figure again, changed or not.
- The voting-record count recounted every session of a legislature on any event, and deleted and rewrote all of its rows: 27 million party-break rows deleted in 2,360 counts.
- `kestrel_ml.members` took one lock for its vote count and another for the directory, so two hourly copies could overlap: one counting votes while the other refreshed the directory.

## Decision

1. **Read the runs once per job.** `kestrel_ml.changes.ChangeLog.load` reads, in one statement, every run that may have changed a count since the oldest count of the last 26 hours. These are backfills and replays that finished since then, and live runs that finished since then or are still going and recorded an event. Each scope is answered from that list, by the rule of decision 0373. A scope counted before that floor asks the database as before (`changed_since`). The log is read when the job starts and is never refreshed. A run that finishes after that is seen by the next hourly job: a scope's `since` moves only when the scope is counted, to the start of that count's transaction, which comes after the load. New index `runs_finished on ingest.runs (finished_at)` (migration `k708_ml_incremental`). The running runs (`finished_at` null) come through the same index. The migration sets `lock_timeout = '10s'`, so a build that would queue the ingest writers fails fast instead, and the deploy can be retried.
2. **Write only the figures that changed.** `start_panel` no longer deletes a panel. It updates the panel row, and the figures stay in place. `insert_figures` upserts by figure id and updates a row only when a column differs. `settle_panel` deletes the panel's figures that this refresh did not write. Every reader of a panel's own figures settles first (`set_sources`, which ends every panel, the people facts, the summary's reasons, the map's reasons, the makeup's control, and the pace cutoffs). So each read sees exactly what a delete and insert would have left. A dashboard deletes only the panels it no longer shows. The summary writes residents per seat before its reasons settle it, so those figures are not deleted and written again.
3. **Keep the vote figures when no vote was recorded.** A scope is still recounted on any event (decision 0373). When only live runs changed it that day, and none of those for the jurisdiction whose votes it counts (or for every jurisdiction) recorded `vote.recorded`, the unity panel and the maps' unity and missed-vote scores are kept. This holds only when the vote session is the same and the map's districts were not rebuilt. `keep_figures` puts each kept figure's bills back in the order every figure lists them (latest action first), because a new action moves a bill. A new day, a first count, `--all`, a backfill or replay, or a change of vote session counts them again. A U.S. House map counts House votes, so a state's own runs never recount its scores.
4. **Recount only the sessions with events, and write only changed rows.** Between daily full counts, a legislature changed only by live runs recounts only the sessions whose bills those runs recorded events on (`changes.event_sessions`, through `bill_events_run`). A count is staged in temporary tables, one transaction long. `SYNC_SQL` then deletes the stored rows the count no longer has, inserts the new ones, and updates only rows whose counts differ (an unchanged `member_session_votes` row keeps its `computed_at`). New column `ml.member_vote_refreshes.full_at` records the last full count. A legislature counts every session when it was never counted, or when its last count or its last full count is more than a day old, or when a backfill or replay for it ended.
5. **One members job at a time.** `python -m kestrel_ml.members` takes a session advisory lock (`JOB_LOCK_KEY`) before anything else, and a copy that finds it taken prints so and exits 0. The lock ends with the job's connection. The crontab is unchanged (it is K-706's file).

## Consequence

- Each job reads `ingest.runs` twice an hour (dashboards and members), through an index, instead of about 200 times.
- In session, a legislature still refreshes within the hour of an event (spec section 7). The heavy cast reads now run only when a vote was recorded or at the day's first count. A run with only new actions no longer reads a chamber's casts. An unchanged figure or vote row is not written again, so the hourly jobs write little WAL and leave few dead rows.
- The stored rows are the same as a count from nothing. `test_k708_dashboard_reads.py` and `test_k708_member_reads.py` check that, along with the existing tests against the live views.
- Members, their parties, and district seats change with no event, and for the vote figures they wait for the next local day's full count. Before, an unrelated event the same day recounted them sooner. Decision 0373 already lets a change with no event wait a day. The same holds for a cast change with no event in a session that had no event, under the voting-record count.
- A U.S. Senate vote still recounts the U.S. House maps' scores, because the check is per jurisdiction, not per chamber. That is safe, and rare enough.
