# 0509 A Bill type choice on every dashboard, with every figure counted for each group

- Date: 2026-12-04
- Task: K-453. Changes decision 0391 for "All"; keeps decisions 0270, 0489 and 0505.

## Context

On 2026-12-04 the owner wrote: "Resolutions should count (or even better add bill type
filterability). Make dashboards very granular." Decision 0391 had kept simple and concurrent
resolutions (and every non-bill) out of time to passage, so a same-day resolution would not pull
the median to zero. Every other figure counted every measure. A reader could not see bills alone,
or resolutions alone, on any figure.

## Decision

- **Groups.** The dashboard job counts every bill figure for seven groups, in this menu order:
  `all`, `bills`, `resolutions`, `joint-resolutions`, `concurrent-resolutions`,
  `simple-resolutions`, `memorials` (`kestrel_ml.dashboards.figures.BILL_TYPES`, and the same list
  in `apps/web/lib/map/billTypes.ts`).
  - "All" counts every measure in every figure, time to passage included. This replaces 0391's
    exclusion for "All".
  - "Bills" is a measure classified `bill`, or not classified at all, with no resolution or
    memorial kind. Washington's fast adapter and several seeds leave the classification empty, and
    those are bills. Under 0391, a joint resolution counted in time to passage. Under "Bills" it
    does not: it is a resolution.
  - "Resolutions" is any resolution or memorial kind: resolution, joint, concurrent, memorial,
    joint memorial, concurrent memorial. Each finer group is one kind ("Simple resolutions" is
    `resolution`; "Memorials" is the three memorial kinds).
  - A nomination, appointment or other class counts only in "All".
- **One query for every group.** Each figure's query expands a bill into its groups
  (`cross join lateral unnest(groups) ty(bill_type)`) and groups by `bill_type` in the same pass
  (`GROUPING SETS` where a figure already had them). There is never one pass per group. One
  data-modifying statement writes the rows: "All" goes to `ml.dashboard_figures` with the ids it
  had before, and the others go to `ml.dashboard_type_figures`.
- **A sibling table, not a new column.** `ml.dashboard_type_figures` (migration
  `k453_bill_type_figures`) holds the six other groups. It has the same key plus `bill_type`, and
  only the bill measures. Seats, votes, unity, missed votes, district shape and residents per seat
  count no bills, so they stay only under "All", and every group reads them from there. Every
  existing reader, the national payload (`ml.national_legislatures()`), and every figure id and
  link stay as they were. An id for another group adds the group to the key, so it is distinct and
  stable. A partial index on `bill_type` where `panel = 'summary'` serves the national map's one
  read per group. `ml.district_shapes.type_figures` holds each district's figures by group, as
  `figures` does for "All".
- **Facts.** Each panel the job counts by group gets `typeBillCounts` (the bills behind each
  figure, by group) and `billTypes` (the groups the legislature has, "all" first). The summary and
  the district map get `typeReasons` when a group lacks a figure. The web swaps these in for
  `billCounts` and `reasons`, so the 20-bill rule (decision 0505, the whole map) and the blank
  reasons are the group's.
- **One definition of time to passage.** The summary median, the passage time panel and the
  district median share `PASSAGE_DAYS`: the first passage in the origin chamber, else the first
  `reading-3` in a one-chamber legislature. Before this, the district median had no fallback, and
  D.C.'s wards had no median.
- **The control.** The choice is "Bill type" with the URL parameter `type`. "All" is the default
  and stays out of the address.
  - The menu offers All, Bills and Resolutions always, and a finer kind only when a legislature
    (or the map) has it.
  - The national map (States and Districts) and the district map pages put it in the map's
    control row (`MenuSelect`). A choice asks the server for the page again with the new
    `type`. The Districts view loads each layer once for each group (`/dashboards/layers/<layer>?type=`).
  - Each legislature's dashboard has a GET form beside the Legislature menu.
  - The parameter carries across views as `mode` and `scale` do: the map's address, the table
    links to each dashboard, the dashboard's district map links, the figure page's way back, and
    the Legislature menu (as one of its hidden fields, K-450's `hidden`).
- **Links.** Every number still links to `/dashboards/figures/<id>`, now the group's own figure. A
  `/bills` link (the topic list) adds the group's kinds as `type` values (`billListTypes`).

## Consequence

On the test fixtures (the K-11, K-51, K-59, K-318 and K-453 seeds, `refresh_all` with
`everything`, five runs):

- "All" rows go from 368 to 369. The new one is the D.C. ward median the shared definition now
  finds.
- 414 rows are added for the other groups (76 of them district figures). That is about 2.1 times
  the figure rows in all.
- The districts' `type_figures` take about 7.8 KB against 9.4 KB for `figures`.
- The median run goes from 0.83 s to 1.07 s (+29%).

In production the growth depends on how many legislatures load resolutions; a legislature with
only bills writes one more group. Once the job runs, the "All" medians for Oklahoma, Ohio, South
Carolina and Congress (0391's examples) include same-day resolutions, as the owner asked. The old
bills-only figure is under "Bills".

`/bills` has no "unclassified" type, so a Bills link to `/bills?type=bill` leaves out a measure
with no classification, which the Bills figure counts. The figure's own link
(`/dashboards/figures/<id>`) lists exactly the bills behind it.
