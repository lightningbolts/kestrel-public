# 0160 California daily adapter

- Date: 2026-11-26
- Task: K-109. Builds on decisions 0043, 0149 (section 1, the CA row), 0150 and 0153.

## Context

California has no live source today (decision 0043). The Legislature posts its whole database for the current session at `downloads.leginfo.legislature.ca.gov`, with no key and free of charge.

- **Nightly incrementals.** `pubinfo_Mon.zip` through `pubinfo_Sat.zip` hold the rows that changed that day. There is no Sunday file. A day's file is rewritten only on a day with changes, at about 9:20 PM Pacific.
- **Full dump.** `pubinfo_daily_<Day>.zip` (about 1.1 GB) is written each night at about 9:23 PM Pacific. The 2025-26 session has 5,041 regular and 24 Special Session 1 measures.

Each zip holds MySQL load files: tab-separated `.dat` files with backtick-quoted text and a bare `NULL`, plus `.lob` files holding bill text. The host has no robots.txt (it answers 404), so every path is allowed. It answers 304 to both If-None-Match and If-Modified-Since. `leginfo.legislature.ca.gov` sits behind a Cloudflare challenge and is never fetched.

The owner approved the order of decision 0149 on 2026-11-26. The owner chose to build every adapter in that order in parallel, and K-109 is one of them.

## Decision

1. **Source and schedule.** The `ca_leginfo` adapter (`ca-leginfo` in `ingest.runs`) runs on the K-105 framework (decision 0150).
   - It runs every cron start in session and once a day out of session (decision 0149, section 1).
   - Each run makes conditional GETs of the six incrementals.
   - Once every 7 days (less the framework's slack), it also reads the full dump of the Pacific day 22 hours earlier. That dump has always finished writing.
   - Every zip goes to raw storage with its `ingest.raw_objects` row before it is read (rule 3).
   - The freshness target is 1 day in session (spec section 5, `ingest.freshness_targets`).
2. **A mirror of the rows.** An incremental holds only changed rows, but a snapshot is a whole bill. So the adapter keeps one JSON document per bill in `ingest.ca_pubinfo_bills`, and the lookup rows (motions, locations, agendas) in `ingest.ca_pubinfo_codes`. Both are new `ingest` tables, written only by the ingest and normalizer roles. The per-table rules come from the recorded incrementals:
   - The bill row is replaced.
   - The history is replaced wholesale. Every recorded incremental resends a bill's whole history, with the same ids as the full dump.
   - Versions, roll calls, member votes and hearings are added or replaced, never removed.
   - A version's authors are replaced together.
   - An agenda change re-commits every bill heard that committee day.
3. **Order by Last-Modified.** The cursor keeps `loaded_through`, the Last-Modified time of the newest zip applied.
   - Fresh zips are applied oldest first.
   - A zip no newer than `loaded_through` is stored but not applied. On the first run, that is every incremental older than the dump.
   - A zip without Last-Modified fails the run.
4. **The first run is a backfill** of the newest full dump (rule 5).
   - The bills still to commit are kept in the cursor (`pending`, with each bill's raw object), so a stopped run resumes without reading the dump again.
   - A bill that fails to commit stays pending and is retried on the next run.
   - The run stays a backfill until nothing is pending.
5. **The weekly full check.**
   - Every bill is rebuilt from the dump.
   - Each bill whose normalized snapshot differs from the mirror's is counted in `full_check_differences` and committed. Those are the changes the incrementals missed, and they record events like any change.
   - Bills in the mirror but missing from the dump are counted in `full_check_absent`.
   - A dump older than `loaded_through` is not read over newer rows (`full_older`).
   - The Done-when check "the weekly full dump finds no difference" is this count read on the live worker.
6. **Identity follows Open States**, so the two sources merge:
   - The regular session is `20252026`. A special session is `20252026 Special Session 1`, with bill types such as `ABX1`.
   - The chambers are `ca-lower` and `ca-upper`.
   - HR and SR are simple resolutions.
   - The GRP measure type is not a bill and is skipped.
   - The FastAdapter registry makes `ca-leginfo` the primary source for California (decision 0014).
   - A missing California session is created: a regular session runs from the first Monday of December of the even year to November 30 two years later (California Constitution, article IV, section 3). A special session is created with no dates, because pubinfo holds none.
7. **Votes.**
   - Committee and floor roll calls are kept with their member votes. ABS maps to `not_voting`.
   - The floor threshold comes from the version's `vote_required` (Majority or Two Thirds). A committee vote is `majority_committee`.
   - Committee votes carry no committee link (`committee_source_key` is empty), so they never make committees that duplicate Open States' committees.
   - `not_voting` is reported only when the summary's abstain count is above zero. 2,095 committee summaries print 0 while their member rows list ABS.
   - A roll call whose member rows still disagree with its summary keeps no casts and is marked `count_failed` (78 in the 2025-26 dump).
   - Conference committee votes (`CONFCM`) are skipped.
   - A Senate motion "W/O REF. TO FILE" names how a measure reached the floor, not what the vote was, so its kind is `other`.
8. **Actions and hearings.**
   - Actions are classified by pattern. A floor failure is left unclassed, because a failed vote can be reconsidered and the `failure` class ends a bill.
   - A referral's committee comes from the location table.
   - A hearing needs a clock time from the committee agenda. An untimed agenda ("Upon call of the Chair", about 27% of 2025-26 hearings) is left out rather than given an invented time.
9. **Versions** link to the Legislature's PDF (`billPdf.xhtml`). The `.lob` bill text is not read yet. Text extraction from it is a follow-up.
10. **Memory.** The weekly dump parses in about 7 seconds but needs about 3 GB of memory. The crontab comment says so.
11. **Fixtures** were recorded once on 2026-11-26 with the rule 13 User-Agent at 1 request per second or slower, then cut to 11 bills (`tests/fixtures/ca_leginfo/README.md`). The cut snapshots were checked equal to the whole dump's.

## Consequence

- California gets bills, actions, votes and hearings within a day in session, from an official free source with no key.
- The cron line in `infra/cron/crontab` stays commented out until the owner says to deploy it.
- Still to prove on the live worker:
  - the first production backfill;
  - each night's incremental loaded by the next morning in session (2027-28 convenes on December 7, 2026);
  - the weekly check reporting `full_check_differences` of 0.
- Today is out of session (2025-26 ends November 30, 2026), so most incrementals will answer 304 until then.
- Follow-ups:
  - bill text from the `.lob` files;
  - committee links on committee votes;
  - an end date for special sessions.
