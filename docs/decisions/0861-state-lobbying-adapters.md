# 0861: State lobbying through one layer: Colorado, Illinois, Texas

## Context

K-960 (decision 0862) ranked Colorado, Illinois and Texas first. Washington (0329) and Congress
(0324) each have their own loader and tables. More states follow, so they need one.

## Decision

**One layer, one column map per state.** `kestrel_ingest/lobbying/states/base.py` does the work:
raw pages first, org match, changed-rows-only writes, removed rows, bill links and the run log.
`socrata.py` reads grouped pages and `files.py` reads a whole file conditionally. A state is a
list of slices (a year) and a builder of report rows. All rows go to `core.lobby_reports`, which
gains `compensation_low`, `compensation_high`, `filer_state_id`, `client_state_id`, `positions`
and `passed_through` (the three `k959_*` migrations). No table per state.

**No `:updated_at` watermark.** On 2026-12-22 every row of the Colorado and Illinois datasets
carried that day's `:updated_at` and `:created_at`: the portals rewrite them daily. A watermark
would read everything and still miss removed rows. Instead each read is grouped and ordered by
the columns used (`$group`, `$order`), which also drops unused columns and repeated rows, and the
slice's bytes are hashed. An unchanged slice is not parsed and reads no stored row. Pages are
ordered by those columns rather than `:id`, which is reissued with each rewrite.

**What is loaded.** From 1 January of the year the fifth newest regular session in
`core.sessions` (begun by today) started. No year is written in the code. A state with no dated
session loads nothing and says so. Rows from before a later floor stay as they are.

**A year is applied whole or not at all.** Each check below leaves the year as it was, with an error
on the run:

- *Socrata.* Each group also gives how many source rows it stands for. The dataset is asked for its
  own row count and sum under the same filter, and the pages must add up to exactly those. A read
  of more than one page asks again after the last, and no group may come twice, so a dataset
  rewritten between two pages is caught.
- *Colorado.* One of its three datasets empty while another is not is refused, even when the
  dataset's own count is 0. A new fiscal year therefore waits, with an error each day, until income,
  bills and expenses each have a row.
- *Texas.* The zip's checksums catch a cut file, and the sheet's row numbers must run from 1 with no
  gap to its last row (or to the end it states; the real files state none).
- *All.* An answer with no rows, or one that lacks more than a third of the year's stored rows, is
  refused. `--allow-loss` applies the second, by hand, once the source has been checked.

Decision 0908 changes when a row is removed: after two complete reads miss it, 20 hours apart.

**A saved digest is a promise.** It says that the year's stored rows and the bill links equal those
bytes. Before a year's first changed batch commits, one commit clears its digest and conditional
headers and marks the links as due. The digest comes back in the same commit as the links, after
every row and removal. So a load that stops anywhere reads that year whole next time, also when the
source has gone back to its old bytes, and links are written again even if the source then fails. A
stopped run repeats the reading of the years it changed, but writes only rows that differ.

**Colorado** (`co-sos-lobby`, public domain). One row per lobbyist, client and month: income
(summed per month), the bills and positions, and as separate own-funds rows the lobbyist's
expenditures, which name no client.

- A position is normalized from its first word (support, oppose, amend, monitor, else other),
  with the words and dates kept as written. The bill's number as written is kept once, in
  `bills_as_written`, and not again in each position.
- A number states its session (`HB26-1158` is session 2026A, `SB25-B004` is 2025B), so bills link
  by type, number and that session, not by the report's month. A report in 2026 naming an HB24
  bill links the 2024 bill. Numbers that match no bill are kept and counted. `OTHER` and `RULES`
  entries are not numbers and are dropped.
- Months not yet begun are dropped (the file had three 2027 rows on 2026-12-22). The newest month
  begun, capped at the year's end, is in the digest, so the same bytes are read again when a month
  begins.
- **Pay from a lobbying firm is not counted again.** Firm employees and subcontractors report the
  firm as their client, and the firm reports its own clients. Such a row is marked
  `passed_through` when the client's name is a firm that also reports another client that year,
  and the rollup leaves its pay out of spending. On the sample load this is 7,089 rows and $71.7M
  of $380M. It misses a firm written two different ways, and would wrongly mark an employer whose
  own lobbyist also reports outside clients.

**Illinois** (`il-sos-lobby`, no terms stated; `robots.txt` allows `/resource`). One row per
registered entity, client and year, with no money and no bills. Client id 0 means the entity
lobbies for itself. Individual lobbyists' names are not loaded, and no address, phone or email is
asked for.

**Texas** (`tx-tec-lobby`, no terms stated against reuse; `robots.txt` closes only `/wp-admin/`).
One row per filer, client and start date. Pay codes get their range from the Commission's lobby
page, one table per registration year. A range is stored as low and high, never as
`compensation`. The few exact amounts are stored as low = high for the same reason: otherwise a
state total would be the sum of a handful of rows. `$0` is the range 0 to 0. The itemized zip is
never requested.

- The page publishes tables for 2024 to 2026 only, so **2020 to 2023 carry no pay** (34,845 codes
  counted as unknown). A year that later leaves the page keeps the ranges last read for it.
- The files for 2017 to 2019 answer 404.

**Raw payloads.** The Texas workbook is stored as published (rule 3), so it holds addresses and
phones in private object storage. No stored row holds them. The test fixtures replace them.

**Orgs.** These sources give no stable client id that another source shares, so
`OrgMatcher.resolve_names` matches by normalized name or alias in one read, else creates the org
and queues close names for review, as PDC does.

## How a range and a missing amount are stored

In all of these, null means "not given" and 0 means the source said zero. A range is never turned
into one figure.

**The report rows, `core.lobby_reports`.**

| Column | Null | 0 |
| --- | --- | --- |
| `compensation` | no exact pay was given | the source reported no pay |
| `compensation_low` | no range was given | the range starts at 0 |
| `compensation_high` | beside a `compensation_low`: "or more". Otherwise no range was given | the range ends at 0, so nothing was paid |
| `expenses` | no expenses were given | the source reported none |

A row has an exact pay, or a range, or neither. Neither means "not reported".

**The rollup rows.** One set of columns in three tables:

| Table | Exact sum | Low end | High end | Reports with no amount |
| --- | --- | --- | --- | --- |
| `core.lobby_org_periods` | `spend` | `spend_low` | `spend_high` | `reports_no_amount` |
| `core.lobby_jurisdiction_periods` | `spend` | `spend_low` | `spend_high` | `reports_no_amount` |
| `core.lobby_filer_periods` (pay only) | `compensation` | `compensation_low` | `compensation_high` | `reports_no_amount` |

- **One range makes the whole sum a range.** Then `spend` is null. `spend_low` is the exact amounts
  plus every low end, and `spend_high` the exact amounts plus every high end. `spend_high` is null
  when any range is open ("or more"). Expenses are in both ends of a spend, as they are in `spend`.
- **A missing amount adds nothing** and is counted in `reports_no_amount`: reports with no exact
  pay, no range and no expenses. It is null for federal and Washington rows, where it is not
  counted. Their `*_low` and `*_high` are always null too.
- `spend` and `spend_low` are never both set, and `spend_high` never without `spend_low` (a CHECK on
  each table, `<table>_range`).

**What a page reads:**

| Shown | Test |
| --- | --- |
| An amount | `spend is not null` |
| Nothing spent | `spend = 0`, or `spend_low = 0 and spend_high = 0` |
| A range | `spend_low is not null`; "at least" when `spend_high is null` |
| Not reported | `spend is null and spend_low is null` |
| "n reports gave no amount", beside any of these | `reports_no_amount > 0` |

"Not reported" with `reports_no_amount = 0` means that every amount was pay from a lobbying firm,
already counted in that firm's reports (`sub` is true on each entry of `filer_list`).

The same holds inside the lists. An entry of `lobby_org_periods.filer_list`,
`lobby_filer_periods.client_list` or `lobby_org_summaries.filings` whose `amount` is a range has a
null `amount` and also `low` and `high`; other entries have neither key. `income` and `expenses` in
`lobby_org_periods` and `changes` in `lobby_jurisdiction_periods` hold exact amounts only.
`spend desc nulls last` puts every range after every exact amount; a place with ranges needs its
own order.

## One place at a time

The first rollup of production took 217 s for Washington and 1,947 s for the federal side. The
K-957 rollup (decision 0859) reads and digests every place when any one moved, so each state load
would have cost a federal pass. Now `rollups.refresh` takes one place at a time:

- **Its own fingerprint, digests and cursor row.** `core.lobby_rollup_digests` gains
  `jurisdiction_id`, first in its key, and a `period` kind; `ingest.cursors` holds one
  `lobby-rollups` row per place. A state's run names no `core.lda_*` table except in the rare
  case below, and a federal run names no state report.
- **Shared rows count only where they are used.** The one `shared` fingerprint is gone. A place's
  own covers the organizations its rows name (where each leads after merges, and that name) and
  the bill links to its own bills. An organization a state adds opens no other place. A merge or a
  new name opens each place the organization appears in, at that place's next run.
- **Totals per period.** Only the periods whose digest moved are rebuilt, and the one after each,
  which states what changed since.
- **Changed rows, not changed periods, are the unit inside a place.** A place that moved has its
  current rows read once, all periods of them: the fingerprint already reads each one, and an
  organization's issue counts span every period. Only keys that moved are recomputed and only rows
  that differ are written.
- **Summaries.** An organization has one summary for all places. It is rebuilt from its stored
  period and bill rows, the other places' part of the stored summary, and the changed place's new
  part. The list of filings keeps the newest 60 of all places together, so when a place loses a
  filing, one of another place may have to come back that was not stored. Only then are that
  organization's filings elsewhere read, through the indexes on its id.
- **A place no longer in `core.lobby_sources`** has its rows removed by the next call.
- **One place's failure** is reported after the others have run.

**A version per kind of place.** `KIND_VERSIONS` adds to `ROLLUP_VERSION` for Washington and for
the other states. The federal part is empty, so the federal digests stored now stay valid. Change
the kind whose output changes, never `ROLLUP_VERSION`.

**The digests stored now (59,762 rows).** The migration adds the column with a constant default
and builds the primary key again; it rewrites no row. It also gives each place with stored rollup
rows its own cursor row, so a place whose source is removed before its first scoped run is still
found and cleaned. An old digest of an organization active in
both places mixes both, so the next federal run computes the old formula once over the federal and
Washington rows. A stored digest that equals it proves the federal rows current, and becomes the
federal digest with no key recomputed. The others are deleted: Washington's, which its new version
recomputes once anyway, and those of keys that changed since. That run also builds each quarter's
totals again, as every run did before.

**One issue, one name.** PDC changed the capitals of its issue words, so Washington listed "Health
Care" and "Health care" apart. A state's issue words that differ only in case or spacing are one
issue, and a report counts once. The name shown is the first spelling in byte order that is not
all capitals, among the place's current reports, so more reports never change it.
`core.lobby_reports.subjects` keeps the words as written.

**Loads in turn.** The three crontab lines share one lock and wait for it without holding a slot. A
first load by hand is the same command, from `flock` on. The module also waits up to an hour on a
database lock for any other state load, then exits 75. It does not cover the PDC or LDA loads,
whose own schedules are unchanged.

**A load that finds a rollup running** loses nothing. Its finished run is newer than the place's
`core.lobby_sources.read_at`, and that is the mark. The running rollup looks for such states before
it ends and takes them; if it has already looked, or stops, the next load of any source does,
at the latest the hourly federal one. `MIN_HOURS` (20) now counts per place.

## What the pages show, and when the schedule went on

The rollup handles these states (basis `state-reports`). Money is null, never 0, where a source
gives ranges or registrations. Until K-978 the public pages knew only `us` and `wa`. Since K-978
(decision 0875) every page, search, Connections, Ask and the MCP tools name the state and its source,
show Texas's pay as ranges, say "Registrations only" for Illinois, and show Colorado's positions as
reported. A bill page has a Lobbying section only where the state's source names bills.

The three crontab lines went on after each state's first load was run by hand, one at a time, and
checked on the public pages on 2026-12-23. Production starts at each state's first session year:

| State | Run | Reports | New organizations | Bill links | Load |
| --- | --- | --- | --- | --- | --- |
| Illinois | 737850 | 15,554 | 2,707 | none in the source | 8 min |
| Texas | 738320 | 19,700 | 2,965 | none in the source | 9 min |
| Colorado | 738776 | 89,830 | 1,889 | 210,827 | 14 min |

## Measured

Full window, not a sample, on the archbox on 2026-12-22 into a local database. Bills were seeded
for every number Colorado names, so links are the largest they can be.

| State | Report rows | Orgs | Requests | First load | Unchanged run | `lobby_reports` with indexes (about) |
| --- | --- | --- | --- | --- | --- | --- |
| Colorado (from 2022) | 140,503 | 3,216 | 31 | 393 s | 175 s, mostly download | 150 MB |
| Illinois (from 2022) | 18,998 | 4,012 | 11 | 41 s | 12 s | 13 MB |
| Texas (from 2020) | 63,771 | 8,391 | 12 | 251 s | 12 s | 47 MB |

On 2026-12-23, with the totals asked for, Colorado made 54 requests (170 s unchanged), Illinois 22
and Texas 12, and every dataset added up.

After `vacuum full`: `lobby_reports` 215 MB (146 table, 68 indexes); `lobby_bill_links` 335,528
rows, 105 MB; `lobby_org_bills` 76,095 rows, 83 MB; `lobby_org_periods` 32 MB;
`lobby_filer_periods` 19 MB; `lobby_org_summaries` 16 MB. About 470 MB in all, most of it
Colorado. Raw payloads are 11 MB for a first load. Links stay one per organization, bill and
month, because `find_lobbying` matches on the month.

Colorado's current year changes daily. That year's write then costs one read of its stored hashes,
the changed rows, and a relink (7 s with nothing to change).

**The migration's locks**, on 806,486 reports with a page query running: exclusive on the four
tables pages read, 9 ms (578 ms on `lobby_reports` as one revision); share on `lobby_reports` for
the index build, 444 ms, while loaders wait and pages do not. The index has its own revision
because Alembic commits each one and no revision here uses `concurrently` (decision 0614). The
exclusive locks are taken together, 200 ms each with a retry: locked one after another, they
deadlocked with a page that joins the tables, and Postgres ended the page's query.

**The rollup, one place at a time.** On 2026-12-22 on the archbox (default Postgres settings, load
average 2), with synthetic federal and Washington rows at production counts (583,214 reports,
386,206 filings) and the full loads above for the three states, 806,486 reports in all. Buffers are
8 kB pages found in memory or read into it. "Rows written" includes digests.

| Run | Time | Keys recomputed | Rows written | Buffers hit | Buffers read |
| --- | --- | --- | --- | --- | --- |
| Colorado, 300 changed reports | 9.8 s | 343 | 978 | 1,597,710 | 925,869 |
| Illinois, 300 changed reports | 0.8 s | 465 | 1,286 | 16,833 | 38,892 |
| Texas, 300 changed reports | 1.5 s | 285 | 727 | 45,184 | 105,194 |
| Washington, 300 changed reports | 9.3 s | 586 | 1,641 | 595,124 | 413,409 |
| Federal, 200 new filings | 9.5 s | 1,595 | 1,986 | 2,701,845 | 1,036,056 |
| Nothing changed, any one place | 0.1 to 0.5 s | 0 | 0 | 1,770 to 50,987 | 8,894 to 77,163 |
| Nothing changed, all five | 1.2 s | 0 | 0 | 121,228 | 273,643 |
| Washington's one recompute | 32 s | 26,864 | 26,866 | 15,682,975 | 5,429,818 |
| The first federal run after the merge | 17 s | 0 | 9, and the digests kept | 3,447,541 | 1,057,708 |

Colorado's time goes to its 690,354 report-to-bill rows, which are read whole to find what moved.
The first rollups took 43 s (Colorado), 7 s (Illinois) and 10 s (Texas) under a load average near
30. Production is slower: its first federal run took 1,947 s where this machine takes 164 s, so
expect roughly ten times these figures there.

Two faults showed only at this size. A place too new for the table statistics seems to have no
rows, and the planner then compared every new row with every stored one: Washington's first rollup
passed the 5-minute limit. Each batch now finds its stored rows key by key through the index,
whatever the statistics say, and the rollup's session costs index reads for an SSD.

## Consequence

New York, Connecticut, Maryland, North Carolina, Ohio and Nevada each add a module with its
columns and period rule, and a line in `live.STATES`. Loading Colorado adds about half a gigabyte.
