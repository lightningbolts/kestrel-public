# 0448 A full-text index of bill text

- Date: 2026-12-02
- Task: K-385. Builds on decisions 0041 (search), 0046 (text in R2), 0050 (versions and line
  maps), 0065 (related bills, the `text_object_key` reader), 0221 (the text backlog), 0366 (the
  leased connection), 0388 (the slot limiter) and 0392 (the version order).

## Context

The owner approved full-text search of bill text on 2026-12-02 and approved spending database
storage on the index. Search matched only `core.bills.search` (number, title, description and
subjects). Bill text lives in R2 (`core.bill_versions.text_object_key`). On 2026-12-02 production
had 835,664 live versions with text across 432,508 bills, and 5.9 million pages on the 711,612
versions with a page count (median 3 pages), in a 28 GB database on Small compute (2 GB of RAM).
The interface (K-386) offers a Bill text mode with a "Latest version" or "All versions" filter
and the matching passage under each result, so the index covers every live version.

Postgres limits a `tsvector` to 1 MB and a word position to 16,383; a position past that is
stored as 16,383, which breaks a phrase match in the rest of the text, and each word keeps at most
256 positions per value.

## Decision

1. **`core.bill_text_search`, one row per chunk, no text.** Each live version's text is cut into
   chunks of at most 4,000 words; the next chunk starts 40 words before the end of the one before,
   so a phrase across a cut still matches. Each row holds the chunk's `to_tsvector('english', ...)`
   with positions (lz4, out of line once a row passes 128 bytes) and its character range in the
   clean text, with the bill, its session and stage, the version's date and ordinal, `latest`
   and the text's SHA-256 copied in. A GIN index on the tsvector and a btree on the bill serve
   it. The normalizer writes it (rule 2); the web role reads it, like every `core` table.
   - **Why chunks, not a cut:** in the 85 recorded PDFs under `services/ingest/tests/fixtures`
     the parser makes 1.01 positions per word, 6.6 characters per position, and about 1,470
     characters per page, so a version passes 16,383 positions at about 73 pages. No bill PDF
     there does, but four of the 85 documents (Louisiana daily digests of 10,000 to 13,000
     words) need three or four chunks, and the production mean of 8.3 pages against a median of
     3 means a long tail of budget bills and codes running to hundreds of pages. Indexing only the
     first part would lose those bills' later sections, where amendments to them land. Chunks
     index the whole text, and 4,000 words keeps every chunk at about a quarter of the position
     limit and its tsvector near 20 KB, far under 1 MB. A text past 250 chunks (a million words,
     about 4,400 pages) is indexed up to there; no recorded text comes close.
   - **`latest`** is the bill's newest version with text in the bill page's order (decision 0392,
     `orderVersions`), ported to Python as `search_index.order_versions` with the same test cases.
2. **Triggers keep it honest.** A trigger on `core.bill_versions` deletes a version's rows in
   the same transaction that removes the version, clears or replaces its text, or moves it to
   another bill, and queues an `index_text` job for the bill; a new text, or a new label, date or
   ordinal (which can move `latest`), queues one too. The job key names the version's state
   (`index_text:<bill>:<version>:<sha>:live`), so a change never waits behind a job already
   running for an older state. A trigger on `core.bills` copies a new stage or session into the
   rows, drops a removed bill's rows, and queues the job when the bill comes back. A trigger was
   chosen over a hook in `publish_texts` because text also changes through `clear_version_text`,
   the commit's version removal, `reuse`, `reread` and the carryover merge; every path is caught.
3. **The job.** `python -m kestrel_ingest.text.search_index` (`text/search_index.py`):
   - `index_bills` reads a batch of bills' live versions and index rows, reads from R2 (through
     the text worker's store, 8 threads) only the texts whose hash or chunker differs, then in
     one transaction takes each bill's `bill-text:` advisory lock (the one a text publish holds),
     checks the bill's versions are still the ones read (a bill that changed is skipped; its
     change queued a job; a bill removed meanwhile gets no rows), copies the bill's stage and session
     as they are at that moment, and deletes, inserts and updates only what differs. The text goes to
     Postgres as a statement parameter for `to_tsvector`, up to 8 MB a statement, and is never
     stored. The same texts again write nothing.
   - `--jobs` runs the pending `index_text` jobs; its cron line (every 5 minutes, through
     `slot.sh`) is commented out until the owner turns it on after the first backfill. Until
     then the triggers' jobs wait; the backfill indexes the same bills, so they then finish as
     no-ops.
   - `--backfill` walks every bill with live text or index rows in bill id order, 200 bills a
     round, on one leased connection (decision 0366), with `--pause` seconds between rounds;
     `--dry-run` counts what it would index, update and drop, reading no text;
     `--jurisdiction` limits it to one legislature.
   - It writes no event, no delivery and no other job (rule 5): the index is not part of a bill's
     snapshot. The tests check both counts.
4. **The query** (`apps/web/lib/data/textSearch.ts`, `searchBillText`) reads the reader's words
   with `websearch_to_tsquery('english', ...)`: every word must appear, a quoted phrase in order,
   `or` and a leading `-` as on a web search engine; a query of stop words alone finds nothing.
   - **Candidates.** The GIN index finds the matching chunks, filtered by legislature (through its
     sessions), session, stage and `latest` on the index row alone, and the newest 1,000 by
     version date are taken. A phrase first takes the newest 2,000 chunks holding all its words
     (the index answers that with no recheck), then keeps those holding the phrase (each such
     check reads the stored tsvector). The candidates are ranked with
     `ts_rank_cd(doc, query, 1)`, which rewards words close together; each bill keeps its best
     chunk; the page is ordered by rank, then bill id, so a page never moves between requests.
     The total is the bills among the candidates, and `more` says the cap was reached, so the
     page says "more than" instead of a count it did not make. Below the cap the ranking and the
     count are exact; above it they cover the newest matches.
   - **No sequential scan.** For a word in a fifth of the chunks the planner chose a sequential
     scan, which reads every stored tsvector (500 ms on the sample below, growing with the
     table), over the GIN index, which reads only the matching rows' narrow columns (15 to
     45 ms). The search sets `enable_seqscan = off` and `statement_timeout = '5s'` with `set
     local` for its statement and turns the scan back on after it (rule 15 allows `set local`).
   - **Measured** on a local sample of 131,681 chunks (62,000 bills: 120,012 synthetic versions
     drawn from the recorded fixtures' lines with a median of about 700 words, and 2,000 versions
     of the fixture texts themselves; heap 48 MB, table with toast 968 MB, GIN index 128 MB),
     Postgres 17 on the archbox, page of 20, timings warm with the first (colder) run in brackets:
     - common word `section` (in 21% of chunks), latest only: 15 ms (46 ms), reading all 6,730
       heap pages; all versions: 16 ms (23 ms); two stages: 16 ms (37 ms); one legislature:
       16 ms (29 ms); `fuel -section`: 14 ms (33 ms);
     - two common words `provides department`: 26 ms (38 ms); `provides or department`: 33 ms
       (43 ms);
     - rare word `exaggeratedly` (71 bills): 1.4 to 2.5 ms (5 ms);
     - phrase `"metric tons"`: 21 to 26 ms (49 ms); `"relative to the department"`: 30 to 40 ms
       (44 ms); a phrase whose words are common but never adjacent (`"section provides"`, the
       worst case: all 2,000 loose candidates rechecked, none kept): 23 ms (35 ms). At 4,000
       loose candidates that case took 170 to 200 ms, so the cap is 2,000.
     A common word reads the heap pages of every matching chunk. Production will have about 8
     times the sample's rows (about 1.1 million chunks, so about 400 MB of heap), so a word in
     nearly every text reads about that much: well under the 5-second limit when cached, slower
     when cold on Small compute. The filters do not shrink that read (they are checked on the
     heap row). This is the one cost to watch after the backfill; the owner should time a
     one-word search in production before K-386 ships.
5. **Passages** (`textPassages`) are cut at request time for the bills on the page only (at most
   25), from the text the bill text page already prints (`core.bill_version_sections`, the clean
   text by character range), not from R2: the web app has no R2 reader for text, and the
   sections hold the same characters. Each window is the hit's best chunk, at most 40,000
   characters; `ts_headline` marks each matched word between `\u0002` and `\u0003`, one fragment
   of 12 to 30 words, and the passage is cut at a word to at most 400 UTF-8 bytes. A window with
   no match gives no passage. `ts_headline` parsed 2 MB in 135 ms locally, so a full page costs
   at most about 70 ms of database time.

## Consequence

- **Storage.** In the fixtures the stored row (lz4 tsvector and copies) is 0.69 bytes per byte of
  text, and on the sample the GIN index is 13% of the table. Production holds about 9 GB of text
  (5.9 million pages at about 1,470 characters, plus the 124,000 versions with no page count),
  so the index adds about **6 to 7 GB of table and 1 GB of GIN index**, 7 to 8 GB in all, to the
  28 GB database. If bill pages average more characters than the fixtures (which include
  journals), it grows in proportion.
- **Time.** Locally the backfill indexed 2,000 versions of real fixture text (16 MB) in 2.6 s
  (764 versions and 6.2 MB a second) on one connection; a second run read nothing and took
  0.1 s. In production the R2 reads dominate: 835,664 objects at 8 at a time, at 50 to 100 ms
  each, is about 2.5 to 5 hours; Postgres parses about 9 GB at a few MB a second on one
  connection, about an hour of database CPU spread over the run.
- Every text change now also writes one `ingest.jobs` row, as a summary does.
- The interface (K-386) calls `searchBillText` and `textPassages` through `readPublic`.
