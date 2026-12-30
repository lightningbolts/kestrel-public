# 0362 Massachusetts live runs fetch only what changed

- Date: 2026-11-29
- Task: K-284. Builds on decisions 0237 (the Massachusetts bill runner), 0151 (calendar tiers), 0341 (Colorado reads stored pages back) and 0343 (Kansas skips unchanged bills before the committer).

## Context

The `ma-malegislature-bills` runs of the 24 hours before 2026-11-29 averaged about 993 seconds, 215 requests, 211 bills counted as changed and 19 database connects, with `stopped_for_time` set. Those were chunks of the first backfill, not live runs. `fast.run_cycle` gives a backfill run 900 seconds, and only a backfill. The backfill reads about 12,000 histories at one request each, and every bill is new to this source, so each one counts as changed. At about 211 bills a run it needs about 57 runs. Until it ends, no live tier runs at all, which is why changes waited hours.

Measured on the recorded fixtures, with the 9 recorded bills and a 600-bill court built from them:

- **Change detection is sound.** The same history and document parse to the same `content_hash`, and a second run over unchanged payloads writes nothing (`test_k121_ma_bills_db.py`). Nothing unchanged was counted as changed.
- **The backfill's time is the shared committer.** 609 backfill bills: 5.7 of 6.2 seconds locally were in `commit_snapshot`, about 16 statements and 2 commits a bill. At the 56 ms a round trip that decision 0343 measured against production, that is about 1 second a bill on top of its 1 second request. The rest of production's 4.3 seconds a bill is the same round trips, plus the R2 put.
- **A quiet live run before this change**, with the 90 second budget lifted, read 150 active and 20 backstop bills: 175 requests, 530 statements and 529 commits (about 1,059 round trips, about 59 seconds at 56 ms), and 175 raw objects, to find that nothing had changed. Each unchanged bill cost its request, a raw object and R2 put, and four statements and commits in `differs()`. In production the 90 second budget cut the active tier at about 60 bills (about 1.5 seconds each), so a run was about 65 requests and 95 seconds. On a day of hearings, every bill on today's agendas was read again every run (every 2 minutes) all day, on top of that.

The API has no change list. The swagger spec (`/api/swagger/v1/swagger.json`, read on 2026-11-29) has no call for documents changed since a date and no recent actions. History responses carry no `ETag` or `Last-Modified`. The bill search has no sort by action date, and the site has no RSS feed. The cheap signals are those decision 0237 already uses: the floor calendars, hearings, roll calls, and the daily Documents list.

## Decision

1. **A fingerprint per bill.** A new cursor row, `ma-malegislature-bills:prints`, holds the first 16 hex characters of each bill's SHA-256 history, with the court and a `PRINT_VERSION`. A history gets a print when this source committed it or checked it against core without error. The row is saved only in a run where a print moved. A new court, or a raised `PRINT_VERSION`, drops every print.
2. **A matching history ends before the committer.** The runner reads each history itself (`BillsAdapter.prefetch`) before it hands the bill to `run_refs`. When the history matches its print, the bill is done: no raw object, no statement and no document page. Those bytes were stored when they were first read (rule 3), and the committer would write nothing (rule 4), the same argument as decision 0343. A history that does not match goes to the committer as before: it is stored raw, then compared by its rule 8 action keys.
3. **A changed bill reads its stored document page back.** When the history differs from the actions this source stored, the runner reads back the document page this source stored for the bill in the last 7 days (`REUSE_DAYS`). It checks the page against its SHA-256 and does not store it again. The page is fetched only when no stored copy exists, as decision 0341 does for Colorado's vote pages. The title and sponsors on the page are checked once a day by the Documents list. A changed entry queues the bill, and a queued bill always fetches its page fresh.
4. **Smaller, better aimed tiers.** Bills to read each run, in order:
   - **Queued**: new or changed on the daily list (up to 40), and failed bills (up to 10 a run, `RETRY_PER_RUN`, fewest tries first). A failed bill over the cap is read by no tier that run, and is counted in `retries_waiting`.
   - **Hot**, every run: bills on a sitting branch's calendar, bills with a roll call from today or yesterday, and bills on the agendas of hearings first seen this run. Today's hearings are read again every 30 minutes (`AGENDA_EVERY`), not every run. A bill's history names its hearing when the hearing is scheduled, and that is when the hearing is first seen. The history seldom changes on the hearing day itself.
   - **Warm**, 25 a run in rotation: open bills acted on in the last 7 days (`WARM_DAYS`).
   - **Active**, 10 a run in rotation: the other open bills that are past committee or were acted on in the last 45 days.
   - **Backstop**, 15 a run in rotation: every other bill. The backstop ignores the prints and always compares with core. So a print that no longer matches core, for example after a commit that failed late, is corrected when the rotation comes round. About 10,500 such bills at 15 a run take about a day of 2 minute runs in session.

   The 90 second budget, `HOT_PER_RUN`, the backfill and the silent takeover are unchanged (decision 0237). Backfill silence (rule 5) is unchanged: the backfill writes no prints, and the first live read of each bill checks it against core once.

## Consequence

- A quiet in-session run is now 28 to 30 requests: two calendars, the hearings list, and the warm, active and backstop reads. It takes about 30 seconds at one request a second, plus about 10 seconds of round trips, down from about 65 requests and 95 seconds. A bill whose history matches its print costs 1 request and 0 statements. When the whole 338-bill active list was read with prints, a run took 63 statements in all, down from 1,081.
- With the fingerprints, the time of a typical run is the request pacing (rule 12), not our writes.
- **Trade-off.** Before, the active tier read about 60 bills a run, so each of about 1,500 active bills was read about every 50 minutes. Now warm bills are read about every 20 minutes when there are about 250 of them. The other active bills, which have had no action for a week, are read about every 4 hours. Calendar, roll call and new-hearing bills are still read every run. No setting can read 1,500 bills within 5 minutes at one request a second without a change list. If the owner wants more reads, raising `WARM_PER_RUN` or `ACTIVE_PER_RUN` costs only requests now, since unchanged reads no longer write.
- A cursor row of up to about 12,000 prints (about 350 KB) is written only in a run where a print moved.
- **For K-286, the shared write path.** These shared changes would help and are not made here:
  - `pipeline.runs.store_raw` commits even when it gets no parts, one empty round trip each. That is why this runner checks prints before `run_refs`.
  - `commit_snapshot` takes about 16 statements for a new bill. Batching the action, sponsor and version inserts, for example with one `insert ... select from unnest(...)` per table, would cut most of the backfill's 900 second runs, about 1 of their 4.3 seconds a bill.
  - A backfill commits each bill on its own. A chunk of 25 bills in one transaction would remove most commits.
