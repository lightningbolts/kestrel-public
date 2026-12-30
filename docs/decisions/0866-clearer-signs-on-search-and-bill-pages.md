# 0866. Clearer signs on search and the public bill page

- Date: 2026-12-22
- Task: K-967

## Context

Five small gaps were found on the live public site on 2026-12-22. On `/bills?q=prescription`, no
matched word was marked, so a bill matched only in its description or subjects showed no visible
reason for matching. Best match was not offered, although `topicBills` already defines a ranking.
The public bill page (WA SB 6228 is about 11 screens long) had no section links. Signed out, Save
and Track were not visibly distinguished. A topic alert could open an untracked workspace bill
without the "Changed since your last visit" box.

On 2026-12-22 a scope change limited this task to items 1, 2 and 3, because K-946 and K-964 were
changing the workspace bill page and controls. Items 4 and 5 stay open in the task file.

A review of the first version found four problems, fixed in the same branch: the shared list cache
entry gained `marks` and `order` without a new key, a pre-deploy entry could crash `/bills`; the
matched line for a description or subjects did not wrap and could show the whole subject list; a
bill-number search matched by key ranked last and showed no bold word; and the search mark query
and Best match cursor were more expensive than needed. The fix round also added page-render tests
and seeded bill-page and Best match screenshots.

## Decision

1. **Search marks.** After a search page is read, one extra query (`searchMarks`) reads only that
   page's bills by id. Postgres's `websearch_to_tsquery` and `querytree` build the positive query,
   and `ts_headline` marks the words it matches, with its own stems, using private-use start and
   stop marks stripped from the source text first. The title uses the same shown title as the list
   (`coalesce(short_title, title)`). When the shown title has no match, one short line names where
   the match is: the full title behind a short title, the description, or the subjects. For
   subjects only the subjects containing a matched word are kept. The text given to `ts_headline`
   is bounded (1,000 characters per title, 4,000 for a description, 300 per subject and 600 for
   the joined matching subjects), with one fragment of at most 8 words (at least 3) so the excerpt
   starts only a few words before the match and the bold word fits inside the two-line clamp at
   320, 375, 768 and 1440 px. The matched line wraps and clamps to two lines at every width, with
   `overflow-wrap: anywhere`, so a long description or subject list cannot widen the table at 320
   or 375 px. Matched words are bold by weight only; `--hl` stays reserved for "new since you last
   looked". React escapes all text, including a title holding HTML. A word the search excludes
   (`-word`) is not marked.
2. **Bill-number marks.** A search that names a bill number ("ESSB 5001") marks the bill number in
   bold on the result row. `searchMarks` tests the compact identifier and the bill key with the
   same rules as `billListWhere`; it reads the legislature only for a bill-number-shaped search.
3. **Best match.** "Best match" appears in Sort by only when the list has search words, and a
   `sort=best` address without words falls back to latest action. It uses the same keys as
   `topicBills`, with a bill-number match first: a bill matching by key or identifier, then a match
   in the shown title, then `ts_rank(b.search, query, 1)`, then latest action, then the id. The
   keyset cursor follows those keys. Best match ranks only a search with at most `SORT_LIMIT`
   (2,000) matches, counted before the page cursor so every page agrees; a broader search reads
   latest action first and says so in one line, keeping the existing capped plan. The count before
   the cursor runs only for Best match. A default latest-action list runs exactly the one query it
   ran unfiltered, and the same capped count (with the cursor in its conditions) then rows pair it
   ran when filtered; the emitted SQL and parameters for latest action did not change. The Best
   match cursor is one `cur as materialized` row cross-joined into the materialized matches, not a
   correlated subselect evaluated for every row. When a search falls back to latest action because
   it is too large to rank, the filter panel receives that effective latest-action sort, so Sort by
   shows "Latest action" as the current choice while still offering Best match and keeping the
   note; a ranked search still shows "Best match" chosen.
4. **Shared list cache.** The `/bills` list cache key is versioned as `bills-v2`, so an entry from
   before this deploy is not read. The page also defaults a missing `marks` to `{}` and a missing
   `order` to the current order, so an old-shaped entry is safe even if it reaches the page. The
   unfiltered and other cached lists carry the same version change; the separate total key is
   unchanged.
5. **Bill page section links.** One `<nav class="jump-links bill-jump">` sits directly under the
   stage track, in plain flow and never sticky. It links only to sections rendered on that page,
   using the ids already present (`#does-h`, `#stands-h`, `#history-h`, and the existing section
   ids), so no new ids were needed. Sections that depend on stored data (code changes, summary,
   Ask AI, detailed summary, policy spread, connections, hearings) or on the bill's kind (fiscal
   note, who signed in, lobbying) appear only when present. The dynamically loaded Rules section
   is left out because it is not on the first HTML and may find nothing. Every link lands with its
   heading 16 px clear of the 57 px sticky header, measured in Chrome on a bill with 16 links and
   one with 10.
6. **Phone section disclosure.** Below 901 px, where the stage track stacks vertically, the section
   links sit inside a native `<details class="bill-jump-fold">` disclosure, closed at first, with
   the summary "Sections on this page" styled as the site's own disclosure (K-964, decision 0863):
   no stock marker, a 44 px row, a site caret and focus ring. It opens with the site's `drop` and
   closes at once, and a link inside it works without scripts. Wide screens show an open row, a
   second copy of the same links. CSS shows one of the two at any width with `display: none`, so a
   reader, or a screen reader, never meets both. No rule styles `::details-content`: decision 0525
   rules it out, and `test/k473-highlights-motion.test.ts` checks that.

## Measurements

Local Postgres 17 (`kestrel_k967_perf`), one state with 20,000 seeded bills (20,000 matching
"health", 100 matching "prescription", 20 with long descriptions), one run of `EXPLAIN (ANALYZE,
BUFFERS)` before and after the fix round on the same seed. The box is shared, so timings vary;
the plan shapes and shared-buffer counts are the changes.

| Query | Before | After |
| --- | --- | --- |
| Default latest list, unfiltered | 1 query (rows), 25.888 ms, 1,316 shared buffers | 1 query, identical SQL and parameters, 44.458 ms, 1,316 shared buffers |
| Default latest search "health", page 1 | 2 queries (count 0.667 ms / 135 buffers; rows 60.001 ms / 21,327 buffers) | 2 queries, identical SQL and parameters (count 0.746 ms / 135 buffers; rows 74.312 ms / 21,327 buffers) |
| Best match "prescription", page 2 cursor | Rows 14.806 ms; 1,712 buffers; `SubPlan 3` index scan on `bills cur` ran **100 loops** and read 298 buffers | Rows 8.286 ms; 1,415 buffers; `CTE cur` index scan ran **1 loop** (1 hit + 2 read), then the materialized 1-row `CTE Scan on cur` was compared per row; 297 fewer buffers |
| Best match "health coverage" (<=2,000), page 2 cursor | Rows 12.343 ms; 1,712 buffers; `SubPlan 3` loops=100, 300 buffers | Rows 8.353 ms; 1,415 buffers; `CTE cur` loops=1 (3 hit), 297 fewer buffers |
| Search marks on 51 bills | Rows 1.229 ms; 19 shared buffers; `ts_headline` over unbounded description/subject text | Rows 1.308 ms; 19 shared buffers; same 51-id `bills_pkey` scan; bounded inputs and only matching subjects |

### Near the ceiling (fix round 3, 2026-12-23)

Local Postgres 17 (`kestrel_k967`), one jurisdiction seeded with 1,950 bills matching "prescription"
in realistic titles, descriptions, and subjects (the generated `bills.search` vector), analyzed,
then `EXPLAIN (ANALYZE, BUFFERS)` of the count and rows statements `listBillsInOrder` emits for Best
match on a warm database. Page 1 used `limit 51`; the deep page used the id of the 1,000th bill as
its cursor. Both runs are shown for the warm second run; the first runs were 12.847 ms and 16.708 ms.

| Statement | Page 1 (warm) | Deep page (warm) | Buffers | Plan |
| --- | --- | --- | --- | --- |
| Capped count | 0.695 ms | 0.604 ms | shared hit=558 in both | Seq Scan on `bills` stopping at the 2,001 limit; 1,950 rows |
| Rows | 13.383 ms | 17.736 ms | shared hit=4,510 / 614 | top-N heapsort of 1,950 rows (`m`), hash join `sessions`, 1,950 jurisdiction index loops, 51 action SubPlan loops; deep page adds one materialized `cur` index scan (3 buffers) and removes 1,000 rows by the join filter |

The rows statement kept the same plan keys: page 1 planned at 0.274 ms and ran in 13.383 ms;
the deep page planned at 0.378 ms and ran in 17.736 ms. Both are well under 300 ms, so
`SORT_LIMIT` stays 2,000 for Best match; no limit was lowered. All 1,950 seeded bills were deleted
after measuring, and the test database held zero bills.

The search with "health" (more than `SORT_LIMIT` matches) still takes the capped count first and
then the same latest-action rows query; the "health coverage" count was 100 matches, so Best match
ranked it. Query counts recorded in `k967-search-match.test.tsx`: latest action with one legislature
sends 1 query, filtered latest sends 2 (capped count then rows), and Best match sends 2 (count
before the cursor, then rows with `cur as materialized`).

## Consequence

- A search with no matches still shows the empty state; a broad search that falls back says why
  with the line "Too many bills match to rank by best match, so they are shown with latest action
  first. Add a word or filter to rank them."
- Clearing the search words clears Best match from the address too.
- The K-967 wording in `~/kestrel-runs/briefs/K-967-copy.json` was applied word for word: "Best
  match", the fallback line, "Sections on this page" and "Code sections". All copy is final;
  no copy-needed markers remain in the code, decision, task, or pull request.
- The search match copy uses the existing labels "Full title", "Description" and "Subjects".
- The earlier session's uncommitted work on items 1 and 2 was reviewed, fixed and completed; the
  review findings were fixed with tests and retaken screenshots.
- Fix round 2 shortened description and subject excerpts to MaxWords=8, MinWords=3 so the bold
  matched word is visible inside the two-line clamp at every width, checked in Chrome by measuring
  each matched line's bold box against the line's visible box on every row; and folded the section
  links into the site's native disclosure below 901 px, captured closed and open on phones. The
  capture script keeps its profile under the screenshot folder and removes it and closes Chrome
  even on failure. No new dependency or client script was added; the K-964 stock-controls guard
  passes unchanged.
- Fix round 3 put the desktop disclosure rules inside `@supports selector(::details-content)` and
  captured 1440 px with that support block removed to show the fallback disclosure still visible
  and usable; measured Best match near `SORT_LIMIT` (1,950 matching bills) on page 1 and a deep
  page, keeping the limit because both stayed under 300 ms; tested every optional section's link
  target on Washington and Congress bills; tested two far-apart description words keep a bold word
  in the visible excerpt; and made the sort menu show "Latest action" when a list is too large to
  rank while keeping the note.
- Items 4 and 5 were built as K-997 (decision 0896).
- After CI (2026-12-23), the `::details-content` rules of fix rounds 2 and 3 were replaced with the
  row and disclosure of item 6.
