# 0343: Kansas skips unchanged bills before the database

- Date: 2026-11-29
- Task: K-264. Builds on decisions 0105 (round trips), 0106 (fewer statements per bill), 0149,
  0150 and 0166 (the Kansas fast adapter).

## Context

The production live run of `ks-kslegislature` on 2026-11-28 took 16.5 minutes for 17 requests.
Its counts were `parsed` 1483, `fetched` 1483, `unchanged` 1483, `bill_pages` 8, `votes_new` 7
and `retry` 7.

- **Every out-of-session run is a sweep.** Out of session the runner starts once a day
  (`fast.is_due`), and the daily sweep is due on each new day, so each run reads all 8
  `bill_status/` pages. In session the sweep runs once a day as well.
- **The time is database round trips, not parsing.** A sweep sent every one of the 1,483 bills
  through `run_refs`. For each bill it stored a raw object (an R2 put, an insert, and a commit)
  holding a copy of a row that was already stored in its list page. It then ran the find
  statement, four relink checks, and a rollback. We profiled an unchanged sweep on the recorded
  fixtures against a local database, using the production one-Sync connection
  (`kestrel_ingest.db.connect`). It took 9.7 seconds locally and 12,994 round trips, about 8.8 a
  bill. At the archbox's 56 ms to the pooler that is about 12.3 minutes, plus 25 seconds of
  request pacing. That matches the 16.5 minutes in production. Parsing all 1,483 rows takes under
  a second.
- **The 7 retries are one bug.** Seven Senate line-item veto roll calls on HB 2315 and HB 2513
  have apns that name files with spaces and parentheses, for example `vote_394_Line Item Veto
  Override 88(m) .odt`. `parse.vote_url` put the apn into the path without encoding it, so
  `http.client` refused the URL ("URL can't contain control characters"). The roll calls sat in
  `vote_retry`, and each run tried them again until `MAX_ATTEMPTS`.
- **The API supports no conditional GET.** Decision 0166 found that the v1 API sends no ETag or
  Last-Modified. Each list page states the bill `count`, so adding a bill changes every page body.

## Decision

1. **One hash query a run.** The first commit of a run reads `source_key, content_hash` from
   `core.bill_source_ids` for every `ks-kslegislature` bill of the biennium, in one statement.
   A bill held from a list page is parsed into its snapshot and hashed (`normalize`, then
   `content_hash`, the same steps `commit._write` uses). When the hash equals the stored one,
   the bill is skipped before `run_refs`: no raw object and no statements. The run counts it in
   `unchanged` and in `hash_skipped`. A bill that is not held from a page, that has no stored
   hash, or that fails to parse still goes to the committer, which decides as before.
2. **Each list page's digest stands in for a conditional GET.** The cursor keeps `pages`, the
   SHA-256 of each `bill_status/` page body, and `last_page`, the offset of the last page that
   the last daily sweep read. A page's digest is kept only when every bill on it was written
   without error. On the daily sweep, a page whose body matches that digest is not stored again
   and not parsed (`bill_pages_unchanged`). The same rule already applies to the events and
   votes lists (decision 0166). A sweep for bills that the change list named reads and parses
   every page, because the change list says something on them changed. The backfill keeps no
   digests, so the first sweep after a backfill parses each page and checks each bill's hash.
3. **Roll call apns are percent-encoded** in `parse.vote_url` (`quote(apn, safe="/")`). On
   2026-11-29 we recorded one of the seven from the live API with the encoded URL, once
   (`vote-senate-vote_394_Line Item Veto Override 88(m) .json.gz`). It answered 200.
4. **Linking unchanged bills to people moves to the imports.** Before this change, an unchanged
   bill's commit also relinked its casts, sponsors and committees, so that people or committees
   added later were picked up. A skipped bill does none of that. The people import relinks
   unlinked casts and sponsors whenever it adds or changes a member
   (`legislators.relink_chambers`). The committees import relinks action committees
   (`committees`, `committee_links`). A changed bill still relinks as before.

## Measured on the recorded fixtures (all 1,483 bills, local database)

| Unchanged run | Local time | Round trips | At 56 ms a trip |
| --- | --- | --- | --- |
| Before (every bill through `run_refs`) | 9.7 s | 12,994 | about 12.3 min |
| First sweep after a backfill (hashes only) | 0.7 s | 56 | about 4 s |
| Next day's sweep (all 8 pages unchanged) | 0.04 s | 29 | about 1.7 s |

Each sweep also makes 10 requests at 2.5 seconds apiece (`parse.PACE`), about 25 seconds. So an
unchanged sweep should take about 30 seconds on the archbox, down from 16.5 minutes. A quiet
in-session poll is still 2 requests.

## Consequence

- Rules 3 to 5 hold. A bill is skipped only when its stored hash proves the committer would write
  nothing (rule 4). A changed bill is stored raw, as its own object, before it is parsed for
  commit (rule 3), and its list page is stored as well. Backfill runs are unchanged (rule 5).
- A bill whose stored hash came from its detail answer and not from its list row still differs
  in hash. It goes to the committer, as it did before this change.
- If `content_hash` or the normalizer changes, the daily sweep does not rewrite bills on a page
  whose body is unchanged. That page waits until its body changes. The adapters that use 304
  answers behave the same way (decision 0150).
- After merge, the seven veto roll calls are written on the next run, as long as they have not
  reached `MAX_ATTEMPTS`. Any that reached it were dropped from `vote_retry`. The next backfill,
  or a one-time cursor edit by the supervising session, picks those up.
