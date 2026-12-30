# 0690 Store each statute node's child count at load

- Date: 2026-12-09
- Task: K-709
- Builds on: rule 25, decision 0686, decision 0687 (read-efficiency rules, K-706)

## Context

On 2026-12-09 kestrel.joinclick.co was down for about 9 hours: the production Postgres (Supabase,
Small compute) ran out of disk read budget, and the same reads used 247 of the 250 GB monthly
egress. The owner will not upgrade compute, so reads have to get cheaper.

The `/law/<code>` pages counted each listed node's children on every open, with one correlated
subquery per row (`select count(*) from core.statute_nodes c where c.parent_cite = n.cite ...`) in
`statuteChildren` (both paths) and `statuteChildrenBatch`. Measured in production
(pg_stat_statements since 2026-11-28):

- Kentucky's 540 top-level chapters: 3.3 s cold (6,087 pages read from disk), 78 ms warm.
- California and Texas passed the web role's 2 s statement timeout.
- `core.statute_nodes` is 1.2 GB and grows with every state added.
- The two `with recursive subtree` queries in `statuteBills` ran 371,189 and 372,025 times, for
  33,120 s and 30,681 s in all.

## Decision

- `core.statute_nodes.child_count integer not null default 0`: the node's direct children that
  are not removed. Migration `k709_statute_child_counts` only adds the column. With a constant
  default that is a catalog change in Postgres 17, with no rewrite. There is no CHECK constraint,
  because adding one would scan the 1.2 GB table under the lock to validate it. The `alter` tries
  for at most 5 s for its lock (`lock_timeout`), then waits 10 s and tries again, up to 30 times,
  so page reads never queue for long behind it. There is no fill in the migration (decision 0686).
- The loader sets the counts with `store.refresh_child_counts`. It is one set-based `update` per
  jurisdiction that counts children with `removed_at is null` and writes only the counts that
  differ. It runs at the end of every load (`_finish_state`, `load_rcw`, `load_us_code`), after
  the removal pass and in the same transaction. Every load recounts, not only one that changed
  nodes, so a load whose finish failed is put right by the next. `changed_at` does not move: the
  count is derived from the tree and is not source content (rule 4). It writes no events
  (rule 5).
- `python -m kestrel_ingest.statutes child-counts [--only ab,cd]` fills the codes already loaded,
  one jurisdiction per transaction with a commit after each. It runs every registered code (plus
  `wa` and `us`) from the loaders' registry, not from a scan of the nodes table. Run it once after
  the deploy.
- The web reads `child_count`. One shared SQL piece (`withChildCounts` in `lib/data/statutes.ts`)
  decides once per query whether the code is filled. It is filled when any root
  (`parent_cite is null`) has a count above 0, which is an index probe on the code's few roots.
  The finish counts a whole code in one statement, so one root with a count means every node has
  its count. A code that is not filled yet is counted live, as before, so its pages stay correct.
  That count is one grouped index scan (`parent_cite = any(array(...))` on
  `statute_nodes_children`) behind a one-time filter, never one subquery per row, and it never
  runs for a filled code. Under `force_generic_plan` the children plan has no `SubPlan`.

### The `with recursive subtree` queries

These are the count and list of `statuteBills` for one node. They cannot read
`core.statute_activity` or `core.statute_code_bills` without changing results:

- `statute_activity.bills` rolls up only links whose cite is a stored node. The page also counts a
  link to an unstored cite under the node's cite prefix (`RCW 49.99.999` under `RCW 49`).
- The activity rollup includes removed nodes and removed bills. The page leaves both out.
- The page also serves every session (`sessionId` null) and "every session but this one"
  (`excludeSessionId`). The activity table holds one row per session.
- The list needs the bill ids, not a count. `statute_code_bills` holds them only for the whole
  code, not for each node.

Making them precomputed needs a per-node bill table (node, bill, session) written with the links,
and the rules above chosen on purpose. That is a separate task. K-709 leaves `statuteBills`
unchanged.

## Consequence

- A law page reads each node's count from its own row. The children query for Kentucky's 540
  chapters reads those 540 rows and no others.
- During a state load, units commit one by one before the finish. New nodes can show on a page
  with their parent's old count until the finish runs, minutes to hours later. Before K-709 the
  page counted them at once. The finish brings the counts in line in the same transaction as the
  removal pass.
- Until `child-counts` runs after the deploy, every code is counted live, as before, through the
  index and never one subquery per row.
- The `statuteBills` subtree queries stay the largest statute read and need a follow-up task.
