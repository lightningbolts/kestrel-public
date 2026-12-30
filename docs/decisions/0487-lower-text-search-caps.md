# 0487 Rank 100 bill text candidates, in windows sized to the cap

- Date: 2026-12-03
- Task: K-429. Builds on decisions 0448 (the bill text search index) and 0482 (windowed search).

## Context

Decision 0482 bounded the loose step of `searchBillText`, but its throttled run showed that a cold
search could still take more than 1 s in production. Of `prior author`'s 3,348 ms, ranking took
about 2,800 ms: `ts_rank_cd` reads each of the 1,000 candidates' tsvectors (`CANDIDATES`), and a
phrase search also rechecks up to 2,000 rows (`PHRASE_CANDIDATES`). 0482 left the caps to the owner
because a lower cap changes which bills a common search can rank.

**On 2026-12-03 the owner decided to lower the caps so that search stays under 1 s.** The rule for
this task: take the largest round caps at which every query in 0482's set is under 850 ms cold
(1 s less a 150 ms margin) and under 100 ms warm, under 0482's throttle.

## Decision

1. **`CANDIDATES = 100` and `PHRASE_CANDIDATES = 100`** (were 1,000 and 2,000). A search ranks the
   newest 100 matching chunks by version date. A phrase is checked on the newest 100 chunks that
   hold all its words.
   - The cap is four times `MAX_PAGE_SIZE` (25), so a common word fills the first page unless its
     newest 100 chunks fall in fewer than 25 bills (long texts, or "all versions").
     `test/k429-text-search.test.ts` checks a full first page with more matches than the cap.
   - The `more` flag compares with `CANDIDATES` itself, and the bench and tests read both caps
     from the constants. No page shows the cap yet (the interface is K-386). The page should say
     "more than" the `total` it is given, as decision 0448 says.
2. **The windows follow the cap.** `WINDOWS` is now 2 × `CANDIDATES`, doubling ten times:
   200, 400, 800, ..., 102,400 chunks, then the whole index. It was 2,500, 10,000, 40,000 and
   160,000.
   - The window logic of 0482 is unchanged, so each window set still gives the whole index's
     answer. The k424 window test still compares them, with its small windows now tied to
     `CANDIDATES`.
   - Lowering only the caps was not enough. With 0482's windows, even caps of 100 and 200 left
     `section` at 2.5 s and `section, all versions` at 3.9 s cold (table 1 below). The cause was
     the first window, not the ranking.
     - For a word in most chunks, the planner reads a window by date and tests each row's
       tsvector as a filter (decision 0482's point about uncosted detoasting). The 2,500-chunk
       window, sized for a cap of 1,000, read about 4,900 pages to find 200 matches.
     - Windows of twice and four times the cap hold the cap for such a word, the second one with
       "latest only" (about half of all chunks), so only a few hundred tsvectors are read.
   - The steps double, not quadruple. A stage filter has no index, so each window row costs a heap
     page, and a stage keeps about 1 chunk in 13. With ×4 steps or ×10 steps, either
     `section, enacted` or `section` passed 1 s (table 2).
3. **Unchanged:** the ranking (`ts_rank_cd(doc, query, 1)`), the planner settings, the index rows,
   `search_index.py` and the indexes. No migration.
4. **The bench** (`test/k424-bench.test.ts`) takes `K424_BENCH_CAPS`, `K424_BENCH_WINDOWS` and
   `K424_BENCH_SETTINGS`. `searchSql` takes the caps as an optional third argument (default: the
   constants), so the bench can time other caps. Only the bench passes other caps.

## Measurement

### Method

- **Sample:** rebuilt with `services/ingest/tests/k424_sample.py --bills 200000 --procs 6`, as in
  0482.
  - It has 464,187 chunks of 380,213 versions of 200,000 bills. 244,368 chunks are `latest` and
    18,457 have no date. 0482's build had 464,355 chunks; the fixture text has changed slightly
    since then.
  - Heap 159 MB (20,344 pages), TOAST 3,683 MB. The freshly built GIN index is 627 MB (883 MB in
    0482's build).
  - Built in a private `kestrel-postgres:17` container (`k429-build`) on the archbox's NVMe, then
    vacuumed and analyzed.
- **Throttle, as in 0482:** the timed container ran on the same data directory with
  `--memory=1g --cpus=2 --device-read-bps /dev/nvme0n1:24mb --device-read-iops /dev/nvme0n1:3000`,
  `shared_buffers=128MB` and `work_mem=4MB`.
  - Checked with `dd`: a buffered read ran at 25.0 MB/s. 6,000 direct 8 kB reads took 2.0 s
    (3,000 a second).
  - The kernel applies the throttle in 100 ms slices, so the cold times bunch near multiples of
    100 ms.
- **Cold run, for each query:**
  - Restart the container.
  - Drop every data file from the page cache (`dd iflag=nocache count=0` on each file under
    `base/`). This was checked: a 200 MB read after the drop ran at the throttled rate.
  - Run 0482's warm-up search for a word no text holds.
  - Time the statement once with `explain (analyze, buffers)`. That is the cold time and its
    shared reads.
  - Run it three more times warm.
- **Query set:** decision 0482's 13 queries, the same `QUERIES` in the bench. Times in ms; pages
  read in parentheses.

### 1. Lower caps with 0482's windows

| Query | 1,000 / 2,000 | 200 / 400 | 100 / 200 |
| --- | --- | --- | --- |
| `section` | 2,882 (5,698) | 2,699 (5,136) | 2,510 (5,064) |
| `prior author` | 3,492 (5,776) | 795 (1,485) | 503 (1,094) |
| `state department` | 3,711 (8,381) | 1,008 (2,436) | 795 (2,090) |
| `"public health"` | 5,817 (10,885) | 1,484 (2,819) | 913 (2,132) |
| `"prior author"` | 7,394 (13,232) | 1,711 (3,411) | 711 (1,391) |
| `ferguson` | 3,695 (6,484) | 799 (1,522) | 489 (1,081) |
| `experiment ferguson` | 1,695 (2,620) | 999 (1,782) | 611 (1,304) |
| `section`, all versions | 4,206 (8,084) | 3,994 (7,560) | 3,921 (7,484) |
| `prior author`, one legislature | 3,401 (5,641) | 799 (1,424) | 492 (1,029) |
| `"public health"`, one legislature | 5,697 (10,457) | 1,402 (2,704) | 893 (1,990) |
| `section`, enacted | 6,300 (16,668) | 2,289 (6,437) | 1,006 (2,672) |
| `prior author`, one legislature, enacted | 4,794 (10,247) | 1,185 (2,586) | 889 (2,196) |
| `experiment ferguson`, one legislature, enacted | 287 (772) | 284 (772) | 282 (772) |
| **Slowest cold** | **7,394** | **3,994** | **3,921** |
| Slowest warm | 148 | 45 | 44 |

The first column reproduces 0482's throttled run (2.7 to 7.3 s there). No cap passes. Even at
100 / 200, `section` reads about 5,000 pages, nearly all of them in the 2,500-chunk first window.

### 2. Windows sized to the cap

"×4 from 500" means windows of 500, 2,000, 8,000, ..., four times larger each step, then the whole
index. Each list ends at 640 to 1,024 times the cap (0482's ended at 160 times).


| Query | 200 / 400, ×4 from 500 | 150 / 200, ×4 from 375 | 100 / 200, ×4 from 250 | 100 / 100, ×2 from 250 | 100 / 100, ×2 from 150 | 150 / 150, ×2 from 300 | 100 / 100, ×2 from 200 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `section` | 1,004 (1,582) | 600 (1,172) | 704 (1,138) | 600 (1,138) | 600 (1,138) | 672 (1,172) | 598 (1,138) |
| `prior author` | 977 (1,402) | 600 (1,119) | 500 (828) | 408 (828) | 602 (1,171) | 669 (1,046) | 588 (1,109) |
| `state department` | 886 (1,584) | 603 (1,172) | 601 (1,131) | 596 (1,131) | 605 (1,131) | 671 (1,172) | 597 (1,131) |
| `"public health"` | 1,683 (3,020) | 991 (2,042) | 909 (1,769) | 596 (1,125) | 547 (1,125) | 670 (1,167) | 594 (1,125) |
| `"prior author"` | 1,777 (3,132) | 697 (1,232) | 895 (1,682) | 392 (735) | 586 (1,078) | 586 (955) | 578 (1,016) |
| `ferguson` | 791 (1,432) | 597 (1,104) | 397 (788) | 397 (788) | 398 (818) | 685 (1,288) | 475 (903) |
| `experiment ferguson` | 1,090 (1,782) | 882 (1,540) | 685 (1,304) | 687 (1,304) | 693 (1,304) | 888 (1,540) | 683 (1,304) |
| `section`, all versions | 1,377 (2,228) | 906 (1,582) | 894 (1,539) | 903 (1,539) | 509 (809) | 975 (1,582) | 499 (809) |
| `prior author`, one legislature | 796 (1,341) | 593 (1,070) | 485 (783) | 484 (783) | 488 (814) | 692 (1,219) | 496 (889) |
| `"public health"`, one legislature | 1,481 (2,786) | 882 (1,827) | 798 (1,589) | 584 (1,121) | 685 (1,325) | 694 (1,365) | 486 (958) |
| `section`, enacted | 2,090 (5,589) | 2,183 (5,497) | 1,501 (3,997) | 878 (2,224) | 1,078 (2,672) | 1,157 (2,715) | 702 (1,829) |
| `prior author`, one legislature, enacted | 1,073 (2,295) | 1,690 (4,360) | 587 (1,281) | 590 (1,281) | 601 (1,393) | 995 (2,349) | 691 (1,647) |
| `experiment ferguson`, one legislature, enacted | 283 (772) | 281 (772) | 293 (773) | 277 (773) | 270 (774) | 293 (774) | 281 (773) |
| **Slowest cold** | **2,090** | **2,183** | **1,501** | **903** | **1,078** | **1,157** | **702** |
| Slowest warm | 59 | 44 | 52 | 63 | 63 | 60 | 56 |

- **Each candidate costs about 3 ms cold under the throttle.** Ranking `prior author`'s 200
  candidates (200 / 400, ×4 from 500) read 833 pages in 607 ms, about four pages a row: the
  primary key, the heap and the TOAST pages. A phrase check costs the same for each row it
  checks. The phrase rows are then ranked from cache.
- **Cap 150 fails.** With 150 / 150 and ×2 steps from 300, `section, enacted` took 1,157 ms and
  `section, all versions` 975 ms.
- **A phrase cap of 150 with `CANDIDATES` at 100 fails.** With ×2 steps from 200, the phrase
  queries ran 605, 786 and 697 ms on the first run. On reruns `"prior author"` ran 777 and 783 ms,
  and `"public health"`, one legislature, ran 690 and **894** ms; one warm run took 101 ms.
- **Steps of ×10** (100 / 100; 150, 1,500, 15,000, 150,000): `section, enacted` dropped to
  699 ms, but `section` rose to 1,709 ms and `state department` to 1,780 ms. With "latest only",
  150 chunks hold about 62 matches. The next window, 1,500 chunks, then has each row's tsvector
  tested.
- **Steering the planner to the GIN and date bitmaps** with `cpu_operator_cost` at 0.25 or 1
  (×10 steps) made it worse. Building the GIN bitmap for a word in 83% of chunks takes about
  270 ms even warm; `section` ran 1.8 to 2.4 s cold and 290 ms warm.

### 3. The chosen caps: 100 / 100, ×2 steps from 200

Three cold runs: two with the windows passed through `K424_BENCH_WINDOWS`, then one with the code
as committed, with no overrides. Warm is the slowest of the nine warm runs.

| Query | Cold, three runs | Warm, slowest of nine | Pages read | At 3,000 pages a second |
| --- | --- | --- | --- | --- |
| `section` | 598 / 587 / 597 | 36 | 1,138 | 1,138 / 3,000 = 0.38 s |
| `prior author` | 588 / 591 / 596 | 56 | 1,109 | 1,109 / 3,000 = 0.37 s |
| `state department` | 597 / 592 / 598 | 37 | 1,131 | 1,131 / 3,000 = 0.38 s |
| `"public health"` | 594 / 599 / 598 | 40 | 1,125 | 1,125 / 3,000 = 0.38 s |
| `"prior author"` | 578 / 585 / 575 | 58 | 1,016 | 1,016 / 3,000 = 0.34 s |
| `ferguson` | 475 / 489 / 486 | 13 | 903 | 903 / 3,000 = 0.30 s |
| `experiment ferguson` | 683 / 697 / 683 | 12 | 1,304 | 1,304 / 3,000 = 0.43 s |
| `section`, all versions | 499 / 499 / 711 | 46 | 809 | 809 / 3,000 = 0.27 s |
| `prior author`, one legislature | 496 / 492 / 490 | 38 | 889 | 889 / 3,000 = 0.30 s |
| `"public health"`, one legislature | 486 / 489 / 455 | 41 | 958 | 958 / 3,000 = 0.32 s |
| `section`, enacted | 702 / 718 / 699 | 40 | 1,829 | 1,829 / 3,000 = 0.61 s |
| `prior author`, one legislature, enacted | 691 / 684 / 694 | 59 | 1,647 | 1,647 / 3,000 = 0.55 s |
| `experiment ferguson`, one legislature, enacted | 281 / 275 / 290 | 10 | 773 | 773 / 3,000 = 0.26 s |

Every query is under 850 ms cold (slowest 718 ms) and under 100 ms warm (slowest 59 ms).

**Production at 3,000 pages a second.** Pages read ÷ 3,000 gives 0.26 to 0.61 s, the most for
`section, enacted` (1,829 pages).

- 0482 derived 3,000 pages a second from production's in-order heap read. This search's reads are
  random, one at a time. Under the throttle they ran at about 1,900 pages a second (1,138 pages
  in 597 ms for `section`). If production's random reads are slower than 3,000 a second, the
  throttled times above are the better guide.
- Production's heap is about twice the sample's. The pages read here do not grow with the heap:
  each is a window row, a candidate or an index page.
- The parse round trip now reads at most 102,400 dates from `bill_text_search_date` (before:
  160,000). The warm-up loaded those pages here, as any earlier search does in production.

## Consequence

- A common search ranks the newest 100 matching chunks, not the newest 1,000. That is at most 100
  bills, four full pages. A bill whose best passage is in an older chunk does not appear, and `more`
  says there are more matches.
  - With "all versions", several chunks of one bill's versions can share the 100.
  - A phrase is found only among the newest 100 chunks holding its words. A rare phrase made of
    common words can find nothing (`more` false) even though an older text holds it. This was
    already true at 2,000; it is now more likely.
- `more` stays false when a phrase check reaches `PHRASE_CANDIDATES` but finds fewer than
  `CANDIDATES` phrases, as it was before; the K-424 test expects that.
- A future cap change must be measured with the bench as above. The windows follow `CANDIDATES`
  only, so a `PHRASE_CANDIDATES` above it makes a phrase search need larger windows.
- The search stays bounded by the stage filter's heap reads. If a stage-filtered search across all
  legislatures is too slow in production, the next step is an index that serves the stage, for
  example `(stage, version_date)`. That needs a migration and was out of scope here.
