# 0367 Bill text: parse once, fetch once

- Date: 2026-11-29
- Task: K-289. Follows decisions 0077 (PDFs with no margin numbers), 0313 (fleet batches), 0314 (robots.txt by RFC 9309), 0319 (directory listings) and 0364 (fast bill writes).

## Context

On 2026-11-29 Neon reviewed the ingest service for repeated work. Four of its leads were in the bill text code, and all four held when we read the code:

1. `fetch.read_text` called `pdf_lines.extract`, which read every page of the PDF. When the PDF had no margin numbers, it threw those pages away, and then `extract_plain` read the whole PDF again.
2. `fetch.fetch_text` and `fleet.Fleet.fetch` asked `allowed()` (robots.txt) before they checked the hard-coded disallowed documents (`_DISALLOWED_DOCUMENTS`, SUTRA's `/SutraFiles`). So each process paid one robots.txt request to a host it never reads from.
3. `listings.list_state` stored every listing in R2 and in `ingest.raw_objects` on every run, even when the bytes were the same as last time. Hawaii's listing alone is 2.4 MB.
4. When two `core.bill_versions` rows had the same URL, each one was fetched and parsed on its own. This happens when Open States and a fast adapter list the same file, or when a source lists one file under two labels.

## Decision

1. **One parse per PDF.** `pdf_lines.extract_text` reads the pages once. It returns the margin-numbered text when there is one, and otherwise the plain text from the same pages. `read_text` calls it. `extract` and `extract_plain` stay for their other callers, and they return what they returned before. The test checks that the text is the same, byte for byte, as the old two-step path on numbered and unnumbered fixtures.
2. **Disallowed documents first.** Both the job worker and the fleet now check `disallowed_document(url)` before `allowed()`. A SUTRA file fails for good with no robots.txt request. Rule 12 still holds: we send no request to a disallowed path, and every other URL still asks robots.txt first.
3. **Listings: SHA-skip, no conditional GET.**
   - The listing servers send no validators. On 2026-11-29 we sent one GET each, with the recording User-Agent, to the Washington, Michigan and Hawaii IIS listings. None of them answered with an ETag or a Last-Modified header. Connecticut's listing is an FTP LIST, which has no validators either. So there is no conditional GET to send.
   - Instead, `list_state` reads the SHA-256 and status of each folder's newest stored listing, all in one statement on the `raw_objects (url, fetched_at)` index. When a new listing has the same bytes, it is parsed, but it is not stored again. The earlier row and its R2 object are the raw payload behind the parse. Rule 4 holds because an unchanged fetch writes nothing. Rule 3 holds because a changed listing is still stored before it is parsed. The run counts these listings as `listings_unchanged`.
4. **Reuse text read from the same URL** (`text/reuse.py`).
   - Before a fetch, the job worker and the fleet's claimer look for another version that has text whose payload was fetched from the same URL. When they find one, they publish that version's text, line map and payload key (`pdf_object_key`) for this version, through the usual `publish_texts`. That write also covers the sections, the diffs and the follow-up jobs.
   - The job worker folds this lookup into the version read it already did, so it adds no round trip. The fleet's claimer makes one lookup for each claimed block. For each reused text, the writers make one read of the line maps and one R2 read.
   - A URL can serve a new file later (a "current version" link). So a donor counts only when its payload was fetched from this URL no more than `REUSE_WINDOW` (1 day) before this version appeared. The time this version appeared comes from its uuid_v7 id. Postgres 17's `uuid_extract_timestamp` reads only version 1 ids, so the SQL reads the first 48 bits itself. A version whose id is not a v7 id is always fetched.
   - Nothing is fetched, so there is no payload to store (rule 3). The text is not part of a bill snapshot, so publishing it moves no `content_hash` or `changed_at` (rule 4) and records no event (rule 5).
   - Without an index, the lookup would read the whole of `core.bill_versions`. Revision `k289_version_url_index` adds `bill_versions_url`, a hash index on `url`. It is a hash index because the lookup needs only equality, and because a btree entry fails above about 2,700 bytes, which a URL can exceed. The URL rarely changes after a version is written, so a text update stays a heap-only update. We checked the plan locally: the lookup uses `bill_versions_url` and then `raw_objects_url`.

## Measured on fixtures (2026-11-29, archbox)

**CPU per PDF in `read_text`** (`time.process_time`, the best of 3 runs, 23 bill-text PDF fixtures from WA, OR, Congress, IL and MA):

| PDFs | Parses per PDF, before → after | CPU per PDF, before → after |
| --- | --- | --- |
| 16 with margin numbers | 1 → 1 | 48.3 ms → 48.6 ms (no change) |
| 7 without margin numbers | 2 → 1 | 130.0 ms → 67.3 ms (−48%) |
| Largest unnumbered (MA 194_HD4641, 713 KB) | 2 → 1 | 760.5 ms → 373.9 ms |

**Requests and writes per listing pass** (Washington HB 1128 fixtures, 3 folders, 393,641 bytes of listings; `test_k289_text_once.py`):

| Pass | Listing GETs | raw_objects rows and R2 puts, before → after | Database statements for listings, before → after |
| --- | --- | --- | --- |
| First (all new) | 3 → 3 | 3 → 3 | 6 (3 inserts, 3 commits) → 7 (+1 read) |
| Unchanged | 3 → 3 | 3 → 0 | 6 → 1 |
| One listing changed | 3 → 3 | 3 → 1 | 6 → 3 |

The GET count does not move, because no server sends validators. For Hawaii, an unchanged pass no longer stores the 2.4 MB listing again.

**Other requests per job:**
- A SUTRA document: before, 1 robots.txt request per process (and per fleet site thread); after, 0.
- A version whose URL another version's text was just read from: before, 1 paced GET (at least 1 second of the host's slot), 1 R2 put, 1 `raw_objects` row and 1 parse; after, 0 GETs and 0 parses. The cost is one line-map read and one R2 get, plus one lookup statement per claimed block in the fleet (none in the job worker). On the fixtures this is 1 → 0 requests in both `test_the_job_worker_reuses_text_fetched_from_the_same_url` and `test_the_fleet_reuses_text_fetched_from_the_same_url`.

We could not measure how often production versions share a URL, because the task allows no production database access. The parent session can count it there:

```sql
select count(*) from (select url from core.bill_versions group by url having count(*) > 1) s;
```

## Consequence

- A PDF with no margin numbers costs half the CPU it did. Numbered PDFs cost the same as before.
- Unchanged listings add no rows to `ingest.raw_objects`. If a listing server ever starts sending validators, conditional GETs would need somewhere to keep them between runs. Today nothing stores them, because no server sends them.
- A version that shares a URL with one fetched within the last day costs no request. A URL fetched longer ago than that is fetched again.
- The new index makes each insert into `core.bill_versions` slightly more expensive. Building it takes a short write lock on that table while the migration runs.
