# 0659 Filtered bill lists count from stored facet counts

- Date: 2026-12-08
- Task: K-647. Builds on decisions 0148 and 0390 (stored bill counts plus a live count of uncounted legislatures), 0401 (a session's family), 0624 (appointments left out of the count line), and 0658 (an optional total never fails its page).

## Context

`/bills` counted any list filtered by more than legislature and session live over `core.bills`
(decision 0148 kept only per-session totals). The common filters, chamber, type, and stage, read
hundreds of thousands of bills: `chamber=upper&type=bill` took 5.3 s cold in production on
2026-12-08, past the 2 s web ceiling. Decision 0658 keeps the page up when the count fails, but then
the count line is missing and the page still waits the full 2 s. Rule 25 says a page reads
precomputed tables, and rule 2 says only ML jobs write `ml`.

## Decision

1. Migration `k647_bill_facet_counts` adds `ml.bill_facet_counts`: one row per session, origin
   chamber kind (null with none), whole `classification` array, and stage, with the number of live
   bills (`removed_at is null`). Appointments are not a separate column: the row's classification
   says whether its bills are appointments.
2. The dashboards job (`kestrel_ml.dashboards`, `count_bills`) rewrites a legislature's rows in the
   same transaction as its `ml.bill_counts` rows. A legislature with bills and no rows is recounted
   on the next run, so the first hourly run after the deploy fills the table.
3. `countBills` tries, in order: the per-session totals (decision 0148) for a list chosen only by
   legislature or session; then the facet counts for a list chosen only by legislature, session,
   chamber, bill types, and stages; then the live count, best-effort (decision 0658). The facet
   path applies the list's own rules to the stored rows: a type filter is an overlap with the stored
   classification (`classification && types`, as `billListWhere` does), and appointments are left
   out unless the type filter names them (decision 0624). Each sum is therefore the same set of
   bills the reader pages through, as of the job's last run.
4. As in decision 0390, legislatures with no stored rows (no bills yet, or added since the last run)
   are counted live and added. Their ids are read first, and the live count reads only their bills
   behind an `offset 0` fence, so a chamber or type index never leads Postgres into the other
   legislatures' bills. One session of one legislature is summed only when every session of its
   family (decision 0401) has stored rows; otherwise the list is counted live.
5. Search words, topics, subjects, sponsors, bipartisan, and dates stay live and best-effort: their
   combinations cannot be stored.

## Consequence

- The totals for the common filters come back and cost a sum over a small table instead of a scan
  of `core.bills`. The national `chamber=upper&type=bill` sums every stored row that matches.
- A stored total can lag the live rows by up to one dashboards run, as decision 0148 already accepts
  for the unfiltered total.
- The job reads each legislature's bills once more per run (one grouped scan, as for `bill_counts`).
- Until the first run after the deploy every legislature is uncounted, so these lists count live as
  before, best-effort, for up to an hour.
