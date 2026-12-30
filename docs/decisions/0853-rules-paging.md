# 0853 Rules page: true totals, paging, cut lists, and first-load read times

- Date: 2026-12-22
- Task: K-954. Builds on decision 0842 (rules pages) and 0839/0843 (the rules loaders).

## Context

The rules index printed the length of its 200-row query as the number of filings on file (200
while `core.rule_filings` held 525), and no link reached filing 201. Other rule lists also ended
at a silent SQL limit. While a source's first load was running, `readTimes` found no finished run
and every panel said "last read time not recorded" even though filings had been stored. A source
that was never loaded (the Federal Register with no stored filings) rendered empty states such as
"No open comment periods for United States", which reads as a fact about the world.

## Decision

- **True totals.** Separate indexed count queries give the true total for the current filters on
  `/rules` (open comment periods, upcoming hearings, new filings), the agency page, and the bill's
  Rules section. Head counts and the count sentence use those totals, never a page length.
- **New filings pages 50 at a time.** `queryFilings` takes a 50-row page and offset from the
  address's `page` (with `rule_filings_filed_order` matching its `order by`). The page uses the
  shared `Pager` under the table with `rangeSummary`, keeping every filter and search in the link
  (`rulesQuery` plus `withQuery`) and resetting the page when a filter changes. A page number past
  the last is clamped to the last page inside `loadRulesIndex`, so it never errors. The cache key
  includes the page (already did) and an `all` view flag.
- **No silent cuts.** Open comment periods, upcoming hearings, and agency lists keep their 200-row
  query cap, and section/chapter statute refs (100), section changes (200), statute-page rule
  sections and filings (100), and a bill's rule filings (50) keep their caps. Each page prints the
  true total and, when rows are cut, says "Showing the first N of TOTAL ..." with a link to the
  rest: `?all=1` on `/rules`, the agency page, and a rule node page, or the paged `/rules` view
  filtered by agency or bill. The agency filter menu's 400-agency cap is removed rather than left
  silent. `RulesForBill`'s API returns `total` for the same disclosure.
- **Read times during a first load.** `readTimes` still reads the newest finished run
  (`succeeded`/`partial`) of each adapter; when a successful read exists, nothing changes. When
  none exists but stored filings do, the filings read uses the newest filing's `changed_at` for
  that jurisdiction and sets `loadingOlder`. `RuleSourceLine` renders the usual source phrase and
  adds "Still loading older filings."; the bill rules API appends the same phrase to its source
  text. A jurisdiction whose register adapter is not in the `REGISTER_SOURCES` map yet takes the
  adapter from its stored filings' `last_run_id`, so the fallback still names a source.
- **Never loaded.** When no finished run exists and no filing is stored, `reads.filings.asOf` is
  null; `/rules`, the state, agency, node, and statute Rules panels say the source's filings are
  not loaded yet instead of "No open comment periods/hearings/filings ...".
- **Indexes and speed.** No table or migration is added. The count is a plain `count(*)` per
  jurisdiction/filter and the page keeps its `order by ... limit 50 offset` on
  `rule_filings_filed_order`. On 20,000 seeded filings (local `kestrel_954`), the page plans as an
  Index Scan on `rule_filings_filed_order` in 0.068 ms (page 2, 0.063 ms); the count is 7.2 ms
  before vacuum (sequential scan of the fresh rows) and 2.1 ms after `VACUUM ANALYZE` as an Index
  Only Scan, both well under the 50 ms threshold. Filtered count and page plans stay under 0.1 ms
  on the indexed page scan.

## Consequences

- Existing rules tests k941, k198, stable-layout, and the public route list pass unchanged. One
  new test file, `k954-rules-paging.test.tsx`, seeds an isolated jurisdiction with 225 filings,
  open comments, hearings, and section changes to cover paging, filters with paging, page past the
  end, cut disclosures, first-load fallback, and never-loaded messages.
- The page parameter still belongs to "New filings"; open comments and hearings disclose their cap
  with a `?all=1` link rather than a second pager, and their `all` view is cached under its own key.
- `loadRulesIndex`, `loadRuleAgency`, and `loadRuleNode` gained optional `all` options; their
  existing callers and defaults are unchanged.
