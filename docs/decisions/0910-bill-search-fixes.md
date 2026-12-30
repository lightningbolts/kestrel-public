# 0910. Bill search: four fixes, and one housing-is-not-house rule for every bill search

- Date: 2026-12-23
- Task: K-1040

## Context

Four problems were seen on the public `/bills` search, after K-967 added Best match and search
marks (decision 0866):

1. `/bills?q=hb+1217&sort=best` put the Washington 2025-2026 HB 1217 41st, behind the 2023-2024
   one. A bill-number match ranked by its text title hit and search-vector rank too; for bills
   that already match by number those keys are noise, and they put a newer bill number behind an
   older one.
2. NY A 729 for "rent stabilization" showed no reason for matching. Its two-line clamped title
   cut off the bold matched words, and `searchMarks` returned a title mark (so no `MatchLine`),
   not a match line.
3. On `/bills?q=housing`, choosing Best match when too many bills matched fell back to latest
   action and said so, but the Sort by menu still read "Best match" until a reload. `MenuSelect`
   keeps its own choice and only resets when `defaultValue` changes; here `filters.sort` was
   "latest" before and after the navigation.
4. "housing" found TX HB 1616 through the subject "SPEAKER OF THE HOUSE", because the English
   stemmer turns both "housing" and "house" into `hous`. `searchMarks` also bolded "HOUSE" for
   "housing" and could choose a House-only subject for its match line.

The owner then asked for the same housing-is-not-house rule everywhere bills are searched,
including topic alerts, topic pages and the worker, and for quoted, `or` and `-` searches to
follow the rule too. This decision replaces the first round's narrower plain-search rule.

## Decision

1. **Bill-number matches rank newest first.** In `bestKeys` (`apps/web/lib/data/public.ts`), when
   the bill-number match `num` is true, `hit` is false and `rank` is 0 with stable types
   (`boolean` and `real`). Number matches therefore order by latest action, then id, before any
   text match; the keyset cursor `cur` uses the same expressions as `b`, so pages neither repeat
   nor skip a bill. Best match's other keys are unchanged.
2. **A hidden title match also shows the Full title line.** `SearchMatch.tsx` adds
   `TITLE_VISIBLE_CHARS` and `hiddenTitleSnippet`. When the first marked word in the shown title
   ends past the constant, the bills page shows the existing `MatchLine` with `field: "title"`
   ("Full title") and a short excerpt (at most 8 words, at most 3 before the match) cut from the
   marked title already read, so there is no extra query. Titles whose first match is within the
   limit (including short titles) add no line; React escapes HTML in both the title and the
   excerpt as before. No new wording was added.
   - `TITLE_VISIBLE_CHARS` is 53. Measured in Chrome on `/bills` at 320, 375, 768 and 1440 px:
     the title's text span is 288, 343, 721 and 185 px wide; the narrowest is 185 px at 1440 px
     because the fixed table gives title and Last action equal shares of the remaining width.
     Two lines of the 182-character sample title using NY A 729's "rent stabilization" wording
     held 53 characters at 1440 px; the same title held 78 at 320 px, 95 at 375 px, and all 182
     at 768 px.
3. **Sort by follows the effective sort.** `BillFilters` controls the sort `MenuSelect` with a
   `pickedSort` state that is shown during the pending transition and then falls back to
   `filters.sort` once the transition settles. Choosing Best match that the server answers as
   latest shows Best match while loading and Latest action once settled; a ranked search shows
   Best match. The menu is not remounted, so keyboard focus stays on its button, and the
   no-script form still renders the native select with `filters.sort`.
4. **One housing-is-not-house rule for every bill search.** The rule is active only when the
   query contains the word `housing` and not `house`, `houses` or `housed` (whole words, case
   insensitive, on the trimmed first 200 characters). Quotes, `or` and `-` no longer turn it off.
   When active, a bill matches when `b.search @@ q` (which keeps the search index) AND:

   ```sql
   case when concat_ws(' ', b.title, b.description, core.subjects_text(b.subjects)) ~* '\mhouse[sd]?\M'
        then to_tsvector('english', regexp_replace(concat_ws(' ', b.identifier, b.title, b.description,
               core.subjects_text(b.subjects)), '\mhouse[sd]?\M', 'xhousex', 'gi')) @@ q
        else true end
   ```

   The check stays inside a `case`, never as plain conditions: as plain conditions Postgres read
   all 18,544 stem matches in production (2.5 s) instead of walking the list (12 ms). A bill found
   by its number still matches without the check. When the rule is not active, every query and its
   parameters are byte for byte what `origin/main` sends.

   The shared implementation is `apps/web/lib/data/stemCollision.ts`: `STEM_COLLISIONS`,
   `collides(q)` and `stemCollisionCondition(alias, query)`. The first round's `plainSearch`,
   `collisionPattern` and regex-of-words form are removed. It is used in:

   - `public.ts`: `billListWhere` (bill lists and lookup tools) and `billSearchSql` (floor votes,
     the voting record and MCP tools), plus the `short_title` arm in `voteRecord.ts`, which tests the short title's
     own words (`shortTitleMatch`), because `bills.search` leaves the short title out.
   - `topicCompare.ts`: every `b.search @@ ...` filter in `topicCube`, `topicBills` and both
     filters in `topicStateSide` (cells and top bills), so counts, rows, exports and side panels
     agree. `topicFulltext` keeps leaving out every bill whose own row matches by stem: its hits come
     from the stem-only text index, so a House-only bill would otherwise leave the table and come
     back as a false text mention.
   - `startTopics.ts`: `validateStartBills`, so it agrees with `topicBills`.
   - `topicAlerts.ts`: the preview (`TOPIC_PREVIEW_SQL`), on the bill's own row.
   - `services/ingest/src/kestrel_ingest/alerts/match.py`: `topic_hits`, the same rule for the
     bill's own row, decided per query with a boolean array beside `q` and `t`, in the same one
     statement. The module docstring's `filter` paragraph is updated.

   `searchMarks` goes back to the single `ts_headline` query on `origin/main`; the second query
   and `markCollisionRuns` are gone. When the rule is active, each source text handed to
   `ts_headline` first has its marks stripped, then inserts the private-use character `MARK_GUARD`
   (`U+E002`) after the `h` in `house`, `houses` and `housed` with
   `regexp_replace(txt, '\m(h)(ouse[sd]?)\M', '\1' || <char> || '\2', 'gi')`, and the character is
   stripped again in TypeScript. "HOUSE" is therefore never bolded, never chosen for the match
   line, and shows unchanged; `housing's` and `low-income housing` still match and mark.

   The newest-text search arms are left as they are because `core.bill_text_search` stores only
   stems: the worker's `x.t` arm (`core.bill_text_search`), the preview's `$4` text arm, and
   `topicFulltext`'s text hits (`searchBillText`). A new topic alert has `text` **off** by
   default (`startAlertDraft` sets `text: false`; `readTopicSentence` turns it on only when the
   sentence asks for the bill's text, wording or mentions). Header search (`apps/web/lib/data/search.ts`)
   is untouched: it already adds its own unstemmed-word check. `lookups.ts` reaches the fixed
   `billListWhere`, so its results change with it.

## Measurements

### Title cutoff

In headless Chrome (156) on `/bills` with the production stylesheet, the title text span at
320, 375, 768 and 1440 px measured 288, 343, 721 and 185 px. A 182-character title with the
first matched words after character 100 was checked by walking its character range rects inside
the two-line clamp: 78, 95, 182 and 53 characters were inside the visible box at those widths.
The narrowest column is 1440 px, so the constant is 53.

### Search speed

Local Postgres 17 (`kestrel_k967`), one test jurisdiction seeded with 20,000 bills: 18,000 with
"SPEAKER OF THE HOUSE" as their subject and 2,000 with housing in the title, description and
subject. A second run updated 19,980 to house-only, leaving 20 housing bills, for the bad case
where "house" is common and "housing" is rare. `ANALYZE` ran after each seed. These first-round
local runs used the earlier filter form; the final exact `case` form is the one below measured in
production, so read the two local tables as first-round numbers. The rare case (20 housing bills among 20,000) was measured only on this local seed,
not on production, and no production under-300-ms claim is made for it.

| Query (20,000 seeded bills, 2,000 housing) | Before | After |
| --- | --- | --- |
| "housing" capped count (`limit 2001`) | 0.398 ms, shared hit=106; Seq Scan stops at 2,001 rows | 20.350 ms, shared hit=1,099; Parallel Seq Scan over 20,000, returns 2,000 |
| "housing" latest page (`limit 51`) | 0.101 ms, shared hit=56; `bills_list_latest` index scan stops at 51 | 21.247 ms, shared hit=1,098; materializes the 2,000 matches, top-N heapsort |
| "housing" deep page (cursor at offset 1,000) | 0.117 ms, shared hit=94; index scan after cursor | 38.627 ms, shared hit=1,232; Bitmap Heap Scan of the matches with cursor keys |
| "hb 1217" Best match count / rows | 6.487 ms / 6.388 ms; shared hit=1,092 / 1,094 | 6.525 ms / 6.519 ms; shared hit=1,092 / 1,094 |

| Bad case: 20,000 bills, 20 housing | Before | After |
| --- | --- | --- |
| "housing" capped count | 0.415 ms, shared hit=106; Seq Scan stops at 2,001 | 20.943 ms, shared hit=1,196; Parallel Seq Scan over 20,000, returns 20 |
| "housing" latest page | 0.100 ms, shared hit=56; index scan stops at 51 | 21.593 ms, shared hit=1,214; materializes 20 matches, quicksort |
| "housing" deep page | 0.121 ms, shared hit=100; index scan after cursor | 36.453 ms, shared hit=1,355; Bitmap Heap Scan of 20 matches |

Production was queried for the timings below; they were read-only `EXPLAIN` runs on 2026-12-23
(no writes, no migration, and the production database is unchanged). The database held 18,544
bills with the stem and about 11,000 with the word:

| Production, read-only EXPLAIN, 2026-12-23 | Time | Plan |
| --- | --- | --- |
| "housing" first page before this change | 10 ms, warm | Walks `bills_list_latest`, stops at 51 |
| Check written as plain conditions | 2,499 ms | Expects 384 rows, reads all 18,544 and sorts |
| Check inside a `case` (this change) | 12 ms, warm | Walks `bills_list_latest`, stops at 51 |
| "housing" capped count, plain conditions | 180 ms | Bitmap scan, stops at 2,001 |
| "housing" first page, exact form, partly from disk | 342 ms | The same walk |
| "housing" capped count, exact form, mostly from disk | 442 ms | Bitmap scan, stops at 2,001 |
| "housing" count in Texas, exact form, mostly from disk | 132 ms | Bitmap scan of 604 stem matches, 319 kept |
| Topic counts over all legislatures, before | 84 ms, warm | Bitmap scan of all 18,544 stem matches |
| Topic counts over all legislatures, exact form | 1.0 s, warm; 3.4 s cold | Under that query's 8 s statement limit |

Postgres has no estimate for a `case`, so it assumes half the rows pass, which is close to the
truth. The seeded rows were deleted after measuring; the test database held zero bills. Queries
where the rule does not apply send byte-for-byte the same SQL and parameters as `origin/main`,
checked by the inactive snapshots for `house` in `k1040-stem-collision.test.ts`.

## Other searches

- **Global search:** `apps/web/lib/data/search.ts` already adds `unstemmedWords(q)` (words of
  5+ letters ending in "ing") as `ilike '%word%'` checks on title, description and
  `core.subjects_text(subjects)`, so "housing" cannot match only "house". Left alone.
- **Text search arms:** `core.bill_text_search` stores only stems, so the worker's newest-text
  arm, the preview's text arm and `topicFulltext`'s text hits still match stems. They are left as
  they are, as the rule says.
- **Topic counts, rows, exports, side panels, start validation, previews and the worker:** all
  now use the same rule for the bill's own row.

## Consequence

- A bill-number Best match list now lists the newest HB 1217 first, before text matches.
- A long shown title whose match is cut off by the two-line clamp gains one "Full title:" line
  with the matched words bold; short titles and visible matches do not change.
- The Sort by menu shows the effective order after a fallback without a reload, keeps focus, and
  leaves the no-script form alone.
- A search containing the word `housing` and not `house`, `houses` or `housed` no longer returns
  bills that only say "house", including quoted, `or` and `-` searches. "house", "houses",
  "housed", "house or housing", and bill-number searches keep their results.
- Topic alert previews and dispatches, topic page counts/rows/side panels/exports, start
  suggestions and the lookup tools all follow the same rule, so they agree.
- The search costs a per-match filter over the search's matches; on production's common case the
  `case` form keeps the list plan at 12 ms and topic counts under their 8 s limit (1.0 s warm,
  3.4 s cold). The rare-word case was only measured locally at 20,000 bills.
- `searchMarks` never bolds "HOUSE" for "housing"; `housing's` and `low-income housing` mark
  correctly, and the source text shows unchanged. Header search and the stem-only text search
  arms are unchanged.
