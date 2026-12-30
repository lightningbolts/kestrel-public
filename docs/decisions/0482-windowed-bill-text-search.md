# 0482 Read bill text search in windows of the newest chunks

- Date: 2026-12-03
- Task: K-424. Builds on decision 0448 (the bill text search index).

## Context

On production (Small compute, 128 MB of shared buffers), `searchBillText`'s loose step for a
common search read 41,436 heap pages of `core.bill_text_search`: 13.9 s cold, 4.0 s warm, against
a statement timeout of 5 s. With an uncapped phrase check, the statement took 76.6 s.

### Root cause

1. **The tsvector is not always out of line.** Decision 0448 set `toast_tuple_target = 128`,
   but Postgres only considers moving a row's values to TOAST when the row passes
   `TOAST_TUPLE_THRESHOLD`, about 2,032 bytes. A chunk whose compressed tsvector is smaller stays
   in the heap. On the sample below, 18.6% of rows hold it inline (mean 1,074 bytes, max 1,892),
   and those rows fill 55% of the heap's pages. Lowering `toast_tuple_target` cannot change this.
2. **A common word matches rows on nearly every page.** The query took the GIN index's matches
   (20% to 80% of all chunks for words like "section" or "prior author"), then sorted them by date
   to keep the newest 1,000. That reads each matching row's heap tuple: with about 23 rows a page,
   it is the whole heap. Narrowing the rows (moving every tsvector out of line) would roughly halve
   the heap, but the read would still grow with the table. Bounding the read is the fix.
3. **The phrase check could run through the index.** Written as a filter on the candidates,
   `doc @@ phrase` could be planned as a GIN condition over every chunk holding the words. Then
   every match was rechecked by reading its tsvector, with no cap. With a legislature filter, the
   old query took 25 to 41 s on the sample.

## Decision

1. **Windows.** The loose step reads the newest 2,500 chunks by `version_date`, then the newest
   10,000, 40,000 and 160,000, then the whole index (`WINDOWS` in `textSearch.ts`), with the same
   filters, order and cap each time.
   - It stops at the first window that holds the cap. That window holds every match newer than
     its first date, plus all matches on that date, so its newest `cap` rows are the whole
     index's newest `cap` rows. Results and their order do not change.
   - Chunks with no date sort last and are in no window; when they matter, the last step (the
     whole index) answers.
   - Each step is a materialized CTE gated by a `case` on the earlier steps' counts, so a later
     step never runs.
2. **Two btree indexes**, `bill_text_search_date (version_date)` and
   `bill_text_search_session_date (session_id, version_date)`. The parse round trip reads the
   windows' first dates from them with an index-only backward scan. With a legislature filter it
   reads that legislature's sessions, so its windows hold its own chunks.
   - The dates go to the main statement as constants (`$8::date[]`), not as a subquery. With an
     InitPlan the planner could not estimate the window and chose to read it by date and test
     every tsvector, or to ignore the window.
   - Neither index leads with `latest`. An index on `(latest, version_date)` led the planner to
     bitmap every latest row and test each tsvector: 686,000 buffers and 1.3 s for one search.
3. **Planner settings for the statement** (`set local`, restored afterwards):
   - `cpu_tuple_cost = 1`. The planner does not cost the detoasting of a tsvector it tests as a
     filter. At the default cost, it sometimes read a 40,000-chunk window and tested each row
     (80,000 buffers) instead of ANDing the GIN and date bitmaps.
   - `effective_io_concurrency = 64` prefetches the bitmap heap reads (cold phrase search
     1,178 ms → 772 ms on the sample).
4. **The phrase is checked row by row.** A lateral subquery with `offset 0` checks each capped
   loose candidate in turn. At most 2,000 rows are checked (`PHRASE_CANDIDATES`), and the phrase
   is never an index condition. `test/k424-text-search.test.ts` checks both from the plan.
5. **Unchanged:** the caps (1,000 candidates, 2,000 phrase candidates), the ranking
   (`ts_rank_cd` on each candidate), the index rows and `search_index.py`. The tsvector stays
   where Postgres puts it.

### Production rollout

No row moves. Migration `k424_text_search_speed` builds the two btree indexes with plain
`create index`. On the sample's cold 159 MB heap, under the throttle below, each took 6.7 s. On
production's heap (about 330 MB), each should take well under a minute. Each build blocks writes
to `core.bill_text_search` (the `index_text` jobs) while it runs; reads continue. Neither build
rewrites the table or holds a lock that blocks a search.

## Measurement

### The sample

`services/ingest/tests/k424_sample.py` built the sample in a private Postgres 17 container
(`kestrel-postgres:17`, `shared_buffers=128MB`, `work_mem=4MB`, 1 GB of memory, 2 CPUs).

- **Size:** 464,355 chunks of 380,213 versions of 200,000 bills; 243,970 rows are `latest`
  and 18,361 have no date.
- **Text:** lines drawn at random from the text of the 85 recorded fixture PDFs (7,281 lines,
  101,982 words). Version lengths are log-normal with a median of 660 words, as in production.
- **Parsing:** each chunk is parsed exactly as `search_index._insert` parses it.

| Relation | Size | Pages |
| --- | --- | --- |
| heap | 159 MB | 20,346 |
| TOAST | 3,682 MB | 471,352 |
| GIN `bill_text_search_doc` | 883 MB | 112,988 |
| `bill_text_search_pkey` | 23 MB | 2,990 |
| `bill_text_search_bill` | 11 MB | 1,471 |
| `bill_text_search_date` (new) | 3.3 MB | 407 |
| `bill_text_search_session_date` (new) | 5.7 MB | 715 |

The bench is `apps/web/test/k424-bench.test.ts`. It is skipped unless `K424_BENCH_URL` is set.

- **Before/after:** the old side is the file before this change. The old side ran without the
  new indexes.
- **Cold run:** restart Postgres, drop every data file from the page cache, search for a word no
  text holds (to load the catalogs), then the timed search.
- **Warm:** three more runs.
- **Pages read:** the cold run's `explain (analyze, buffers)` shared reads, counting every
  relation.
- **Same answers:** the old and new statements returned the same rows for every query.

### Results on local NVMe

Times in ms.

| Query | Share of chunks | Before: cold / warm | After: cold / warm | Pages read before → after |
| --- | --- | --- | --- | --- |
| one word, `section` | 83% | 402 / 56–76 | 314 / 38–41 | 23,919 → 5,754 |
| two words, `prior author` | 24% | 436 / 50–60 | 537 / 49–54 | 24,111 → 5,700 |
| two common words, `state department` | 75% | 424 / 60–64 | 490 / 46–49 | 24,158 → 4,975 |
| phrase, `"public health"` | 17.5% | 721 / 75–81 | 868 / 77–78 | 27,806 → 10,742 |
| phrase never present, `"prior author"` | 0% | 1,000 / 67–80 | 963 / 72–75 | 27,997 → 13,310 |
| `ferguson` | 1.5% | 464 / 13–14 | 561 / 18–19 | 9,943 → 6,490 |
| `experiment ferguson` | 0.16% | 236 / 6–7 | 264 / 8–9 | 2,715 → 2,719 |
| `section`, all versions | 83% | 388 / 56–72 | 401 / 37–38 | 23,850 → 8,063 |
| `prior author`, one legislature | | 434 / 51–63 | 531 / 48–49 | 24,143 → 5,614 |
| `"public health"`, one legislature | | 768 / 74–77 | 893 / 76–78 | 27,851 → 10,442 |
| `section`, enacted | | 392 / 53–61 | 481 / 84–90 | 23,967 → 16,864 |
| `prior author`, one legislature, enacted | | 405 / 45–73 | 504 / 58–59 | 23,811 → 10,148 |
| `experiment ferguson`, one legislature, enacted | | 14 / 2–3 | 27 / 4 | 809 → 813 |

On the sample, every search now answers in under 1 s cold and under 100 ms warm. That includes
the task's three: a common two-word search, a common phrase, and a one-word search.

### What the sample does not show

1. **The old query is also fast here.** The sample's 20,346-page heap is half of production's
   41,436 pages, and on local NVMe the old query's heap reads are cheap. They are a bitmap scan in
   block order, which the kernel reads ahead. Its cold times here (0.4 to 1.0 s) are far from
   production's 13.9 s. On this disk, the change shows as pages read: 4 to 5 times fewer for a
   common search, and the heap part of the read drops from the whole heap to about 1,000 to
   2,000 pages.
   - Production's 13.9 s for 41,436 pages is about 3,000 pages a second, the rate of a disk
     limited to roughly 24 MB/s. At that rate the new loose step's 500 to 2,000 pages take
     0.2 to 0.7 s.
2. **A throttle did not reproduce production.** I also ran every query with the container's
   reads limited to 24 MB/s and 3,000 operations a second.
   - The old query's in-order heap read still ran far faster than production's (1.9 to 5.3 s
     cold). The new query's cold times were 2.7 to 7.3 s.
   - In the new plan for `prior author`, 3,348 ms in total, the window step took 523 ms
     (1,779 pages). Ranking took about 2,800 ms (3,800 pages). These are the 1,000 candidates'
     own TOAST and heap pages, which `ts_rank_cd` must read.
   - The old query ranks the same 1,000 candidates, so that cost is the same before and after.
     It shows more in the new plan only because the new plan's other reads are random, where
     the old plan read in order.
3. **What remains in production's cold time** is the ranking read: about 1,000 candidates'
   tsvectors, plus up to 2,000 phrase rechecks, each a few random TOAST pages.
   - It does not grow with the table, but on a cold cache it may still take a second or more.
   - Cutting it means fewer candidates (`CANDIDATES`, `PHRASE_CANDIDATES`). That changes which
     bills a search can find, so it is the owner's call and is not part of this change.

## Consequence

- A search's loose step reads a bounded number of pages, whatever the table's size. Before, it
  read the whole heap for any common word.
- The legislature filter gets its own windows, and the phrase check is capped.
- Writes keep two more small btree indexes current: 9 MB on the sample, about 20 MB in production.
- A future change to the order (`version_date desc nulls last, version_id desc, chunk`) must keep
  the windows exact. The window test compares each window set with the whole index.
- If production's cold time stays over 1 s after this change, the next step is the ranking read
  (point 3 above), not the loose step.
