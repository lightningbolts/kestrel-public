# 0840 Public lobbying pages and how their money is counted

- Date: 2026-12-22
- Task: K-939

## Context

Production holds 349,958 federal and 233,256 Washington `core.lobby_reports` rows, 386,206 LDA filings and 497,773 report-to-bill links (decisions 0324 and 0329), but no public page showed them. Rule 25 forbids a page from adding up rows like these when a reader opens it, and the two sources report money in ways that double count if added naively. The spec does not say how to count, how a lobbyist's page is addressed, or how the bill page shows lobbying.

## Decision

### Rollups

`python -m kestrel_ingest.lobbying.rollups` refreshes six core tables in one transaction, under an advisory lock: `lobby_org_periods`, `lobby_org_summaries`, `lobby_org_bills`, `lobby_filer_periods`, `lobby_filer_summaries` and `lobby_jurisdiction_periods` (migration `k939_lobby_rollups`). The LDA and PDC loaders call it after each run. A failed rollup is printed and rolled back without failing the load; the pages keep the previous rollup.

The loaders call it at most once in 20 hours (`MIN_HOURS`). The federal load runs every hour, and a full pass takes about 2 minutes 20 seconds and writes about 2.4 GB of temp files at production size, while the filings themselves are quarterly and monthly. A call that comes too soon does nothing, read times included, so a page never states a newer as-of time than its figures have. The module run by hand has no such limit.

Every call first records each source's newest finished run in `core.lobby_sources`, so the pages' as-of time moves even when a load finds nothing new. It then compares a fingerprint of its inputs (row counts, newest `changed_at`, and sums over the org columns, including `lobby_employer_years.org_id`, since a relink or a merge moves no `changed_at`) with the last run's, kept in `ingest.cursors` under `lobby-rollups`. When they match it stops, having written only the read times. Otherwise it computes every final row in temp tables from set-based passes over indexed, analyzed temp tables, and writes only the rows that differ to the core tables (`insert ... on conflict do update ... where distinct`, plus deleting rows no longer present). The rollup tables have no foreign keys (decision 0686): derived tables must not hold key-share locks on `core.orgs` or `core.bills` rows until commit. Whether a period is past its filing deadline is worked out from its end date when a page reads it, so it never goes stale.

A period is a federal quarter (the LD-2 period) or a Washington calendar year (the L-1 registration and L-3 year; L-2 reports are monthly). Every row belongs to one jurisdiction. Federal and Washington money are never added together, on any page or in any total, because they measure different things over different periods.

### Counting each dollar once

1. **Amendments.** A federal report key (registrant, client, year, period) is its latest posted filing, as `sync_report` already does; a superseded filing's bill mentions do not count either. A Washington amendment replaces its rows in place, and a source it dropped has `removed_at` and is skipped.
2. **Merged orgs.** Every org id is followed along `merged_into` to its end. A merged org has no rollup rows, and its page redirects (308) to the org it was merged into.
3. **LDA income against expenses.** An organization that files for itself (`self_select`, or the client's org is the registrant's org) reports its whole lobbying spend as expenses, and LDA's guidance has that figure include the fees it paid outside firms. When its own reports give expenses, its spend is that figure alone; its firms' income is shown beside it and not added. When its own reports give no expenses (null, or a no-activity report), its spend is the income its outside firms report for it, as for an organization that does not file for itself. An organization that does not file for itself spends what its firms report as income from it.
4. **Federal subcontracts.** A firm that hires another firm appears as that firm's client. A report is a subcontract when its client is an org that, in the same quarter, reported income from a client other than itself. Its money is already inside the prime firm's income from the real client, so it is not counted as spending, by the prime firm or in the total. It is still listed as a filing.
5. **Washington subcontractors.** When an L-1 registration names a contractor, the prime firm's L-2 compensation already includes what it paid the subcontractor (it reports that as sub-lobbyist payments). The subcontractor's compensation is therefore not added to the employer's spend, in any month it reports. Its own expenses are. Sub-lobbyist payments are never added. A subcontractor's own page still shows the compensation it reported.
6. **Own funds.** An L-2 source that is the lobbyist's own funds counts toward the Washington total and toward the lobbyist, never toward an organization.
7. **Washington L-3.** The employer's own annual report is shown beside the L-2 figure and never added to it. Its `total_exp` already includes compensation (checked against the recorded fixture: compensation plus expenditures equals `total_exp` on every row), so the L-3 total is `total_exp` alone.

`test_k939_lobby_rollups.py` builds each case by hand and checks the sums, and runs the rollup over the recorded LDA and PDC fixtures.

### What changed

Federal: each quarter against the one before. Washington: the year so far against the same months of the year before, so a year in progress is not set against a full one. A period before its filing deadline (20 days after a quarter for LD-2, the 15th of the next month for L-2) says its totals can still grow; the deadline is applied when the page reads the period, not stored in the rollup.

### Addresses

- An organization: `/lobbying/orgs/<core.orgs id>`. Any org Kestrel holds has a page, with its testimony sign-ins even when it has no lobbying, so the names in "Who signed in" can link to it.
- A lobbyist or firm: `/lobbying/lobbyists/<source>-<source id>`, from the source's own id, so it never changes between loads: `pdc-<PDC filer id>`, `lda-registrant-<LDA registrant id>` (a firm, or an organization that files for itself), `lda-lobbyist-<LDA lobbyist id>`.
- `/lobbying?j=us&period=2025-q3&issue=TAX&q=...&page=2` holds every choice; Washington is the default. `/lobbying/csv` takes the same filters and returns at most 1,000 rows.
- **Navigation.** Lobbying sits in the Explore group after Connections and before Civic tools, in the same order in the phone menu, and is linked from the footer, the sitemap, and `PUBLIC_ROUTES`. The three public lobbying pages share the `lobby` loading-skeleton shape at wide width (decision 0201). The bill page's Lobbying section is a seventh band on Washington and Congress bills; bills from other legislatures render no section. The styles live in `app/globals.css`, because `app/styles` takes no new files (decision 0816).

### The bill pages

`/lobbying/bills/[id]` answers JSON from one shared entry. The bill pages' Lobbying section is a client component that asks for it after the page has loaded, behind a fixed-height placeholder, so the first visit's three lookups (decision 0836) are unchanged. Bills outside Washington and Congress get no section. A disclosure names a bill but not a position, so no lobbying view says support or oppose; positions appear only as testimony counts by position, in navy and amber.

"Who signed in" links each organization to its page through an `orgIds` map on each hearing (name to id). The map is optional: a bill-page entry cached before it renders the names as plain text until it refreshes, so `bill-page-1` keeps its number.

### Citation

Washington panels cite the Public Disclosure Commission with the read time. Federal panels say "retrieved from LDA.gov" with the read time, and each page with federal data carries the Office of Public Records' sentence once (decision 0324). No seal.

## Consequence

- Pages read one indexed rollup entry: at most three cache lookups each, and in practice one.
- An unchanged load writes only `core.lobby_sources` and skips the rollup; a changed load computes in temp tables and rewrites only the rows that differ. On production volume it was benchmarked on synthetic rows near production counts; the time and peak temp size are recorded in the K-939 pull request.
- Testimony counts on an organization's page are read live for that one org, following every `merged_into` link through the indexed `orgs_merged_into` index; they are not part of the rollup.
- The federal subcontract rule depends on a firm reporting income that quarter. A subcontract whose prime firm filed nothing is counted as the prime firm's spending.
