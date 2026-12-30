# 0390 List pages keep still while a filter loads, and /bills loads faster

- Date: 2026-11-30
- Task: K-317

## Context

The owner: "when I changed some filter settings, there seems to be weird repositioning of components and flickering". On production `/bills`, choosing the Senate chamber took 5.4 s. While it loaded the list dimmed; when the rows arrived the table laid itself out again (`table-layout: auto`, so each column's width followed the new rows), and the page measured a layout shift of 0.27, with the summary line, the sort menu, and the columns jumping. Unfiltered `/bills` took 2.85 s to first byte against 0.63 s for one state.

In the code:

- The bill, people, and executive order tables had no fixed column widths.
- The summary line's height and its share of the line followed its text, so a longer sentence pushed the table down or moved the sort menu to its own line.
- `/bills` read the legislatures, then every legislature's bill types, then the page, then the reader's session, one after another.
- The source line grouped every succeeded `ingest.runs` row of the page's adapters; `ingest.runs` had only `(adapter, jurisdiction_id, started_at desc)`.
- `countedBills` and `billTypesWithBills` dropped `ml.bill_counts` (decision 0148) and counted or read every bill (505,000+ in production) whenever one legislature had bills but no stored count.
- The chamber filter, `b.origin_chamber_id in (select id from core.chambers where kind = ...)`, had no index on `origin_chamber_id`, so its total read every bill.

## Decision

- **Fixed columns.** Every table in a `.list-panel` has `table-layout: fixed`. The bill list sets the widths of the number (11.5rem), stage (13rem), and Track (10rem) columns; title and last action share the rest. The people table sets Member, District, Chamber or Legislature, In office, and Bills, and Committees takes the rest; the order table sets Order, Issued by, Signed, and Status, and Title takes the rest. A fixed layout reads its widths from the header row, so the people and order pages' header cells gained class names (`col-member`, `col-where`, `col-order`, `col-issuer`, `col-signed`, `col-status`) and their tables `people-list` and `order-list`. Between 641 and 1,024 px the bill list narrows its set columns, and the people and order tables keep a minimum width and scroll sideways in their box, as before. At 640 px and below each bill is a grid of `minmax(0, 1fr) auto` with `padding: 12px 16px`, and the stage name wraps under its pips, so nothing runs past a 375 px screen.
- **A reserved summary.** The summary line has `flex: 1 1 20rem` and a minimum height of two lines, so its text changing length neither pushes the table nor moves the sort menu.
- **Old rows in place.** The panels already move to a new address inside a transition with `scroll: false`, so React keeps the old rows on screen, dimmed to 0.55, until the new ones replace them; and `PageLoading` shows no skeleton for a move to the same path. A test renders each panel while pending and finds the old rows in it.
- **Parallel reads on /bills.** The reader's session, the legislatures, and (with no legislature named) the bill types start together.
- **Source line.** One `max(finished_at)` probe per distinct adapter of the page's bills, served by a new partial index `ingest.runs (adapter, finished_at desc) where status = 'succeeded'` (`runs_succeeded_finished`).
- **Counts.** `countedBills` sums `ml.bill_counts` for the counted legislatures and adds a live count of only those with no stored count (`uncountedJurisdiction` now returns an array of their ids). One session with no stored count is still counted live. `billTypesWithBills` likewise unions the stored types with the live types of the uncounted legislatures. A legislature whose bills were counted before has its stored count read even while another is uncounted, so a total can lag a counted legislature's newest bills by up to a dashboards run, as it already did with no uncounted legislature.
- **Chamber index.** A partial index `core.bills (origin_chamber_id) where removed_at is null` (`bills_origin_chamber`), in the same migration `k317_runs_finished_idx`. The chamber filter's total and its capped match count (decision 0284) become index-only scans.

On 400,000 seeded bills in 20 legislatures and 300,000 runs (local Postgres 17):

| Query | Before | After |
| --- | --- | --- |
| Chamber total (`countBills`, chamber only) | Parallel Seq Scan on bills, 145 ms | Index Only Scan using bills_origin_chamber, 17 ms |
| Chamber match count, capped at 2,001 (`listBills`) | Seq Scan on bills, 62 ms | Index Only Scan using bills_origin_chamber, 1.1 ms |
| Source line, 50 bills | Parallel Seq Scan on runs, 27 ms | Index Only Scan using runs_succeeded_finished, 0.9 ms |
| Total with 1 of 20 legislatures uncounted | every bill (400,000 rows) | stored sum + Index Only Scan of the one legislature's 20,000 |

## Consequence

- A new list table in a `.list-panel` gets a fixed layout and needs widths on its header cells, or its columns share the width equally.
- The summary line always takes two lines of height, leaving a blank line under a one-line sentence.
- The two indexes cost a little on every bill and run write. `bills_origin_chamber` is about the size of `bills_identifier_compact`.
