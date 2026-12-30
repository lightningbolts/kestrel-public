# 0720 Store each statute link's ancestor cites and read a part by containment

- Date: 2026-12-10
- Task: K-756
- Builds on: rule 25, decisions 0063, 0686, 0690, 0693, 0694

## Context

`/law/ca/CA-Code` returned 500 on every cold load: the web role's 2 s statement timeout ended a
`with recursive subtree` walk. California's one root, "Cal. Code", holds 29 codes whose cites do
not start with "Cal. Code" ("Cal. Bus. & Prof. Code § 1"), so `statuteBills` found no text-prefix
match and walked all 161,750 California nodes on every request. Every structural part whose
sections are not text-prefixed by its own cite pays in proportion to its size: U.S. Code chapters,
Illinois's "10 ILCS" parts, Pennsylvania's titles. Decision 0690 measured the two `statuteBills`
subtree queries at 371,189 and 372,025 calls, about 33,000 s and 31,000 s in all, and left them for
a follow-up because every precomputed alternative changed the result in some case.

## Decision

- **`core.statute_bill_links.ancestors text[] not null default '{}'`** holds the cite of every
  live node above the link's cite, from its parent up to its root, as `core.statute_nodes` stores
  them. A link to a root, or to a cite with no stored node, gets `'{}'`. The chain stops at a
  removed node, because a walk from a live part follows only live children. Migration
  `k756_link_ancestors` adds the column and a GIN index (`statute_bill_links_ancestors`). Adding a
  column with a constant default is a catalog change in Postgres 17; the `alter` retries under a
  5 s `lock_timeout`, the index takes a 10 s lock wait, and both are run again if the tables are
  busy (decision 0063). No fill in the migration (decision 0686).
- **The loader writes ancestors in one set-based statement per jurisdiction.**
  `store.refresh_link_ancestors` builds the live parent chain with one recursive CTE and updates
  only links whose array differs, so a rebuild that finds nothing changed writes no row and
  `changed_at` does not move (rule 4). `refresh_links` calls it on every path (Washington, the
  U.S. Code, and each state) after its last link statement; the batches a long rebuild commits
  leave their links at `'{}'` until that final statement, which is in the same transaction the
  caller commits. Its count is not added to the run counts, whose keys the loaders and run log
  already carry.
- **`statuteBills` matches a structural node with a union of three selects**, one per arm, so
  each reads its own index. The containment arm, `l.ancestors @> array[$2]` on the GIN index,
  replaces `l.cite in (select cite from subtree)`. The link's own cite and the cite's text prefix
  stay as a second arm, because a link to an unstored cite ("RCW 49.99.999" under "RCW 49") has
  no node to name an ancestor; the prefix is read with `leafLinks`' byte ranges on
  `statute_bill_links_cite_prefix`, so it is index work even when the code is filled. The walked
  subtree is the third arm, reading `statute_bill_links_cite`. Written as one `where` with `or`,
  Postgres cannot use the GIN index beside the hashed subplan and filters every link of the
  jurisdiction (California has 275,000). `union`, not `union all`, matches a link named by two
  arms once. The recursive CTE remains for a code that is not filled, and the whole-code path is
  unchanged.
- **A code is filled when any link has ancestors.** Before the first rebuild after deploy every
  array is `'{}'`, so `statuteBills` walks the tree as it does today and no page changes its
  bills. This follows decision 0690's `filled` check for `child_count`: the value is decided once
  per query by `exists`, not per row. The recursive anchor is behind the one-time filter
  `not (select yes from filled)`, so when filled the walk never executes. The whole-code path
  (`node` null) is unchanged.
- **`python -m kestrel_ingest.statutes links` fills the column.** It already rebuilds each
  jurisdiction's links and activity; it now ends each rebuild with the ancestor statement. Run it
  once after the deploy.

## Consequence

- A filled code's part page reads its links through the GIN index and the cite-prefix range. It
  reads no other node under the part: California's root goes from a walk of 161,750 nodes to the
  links that name it. Section pages keep the leaf path from decision 0693.
- Results are unchanged. A live part matches exactly the links a live-child walk reached, plus the
  same text-prefix matches as before; the new `apps/web/test/k756-statute-ancestors.test.tsx`
  checks the same seed with ancestors filled and with them empty.
- Until the `links` run ends, every code is unfilled and reads as it does today, including the
  broken California page. The existence check scans the jurisdiction's links once per request
  while they are all `'{}'`; after the fill it finds a nonempty array at once. A code whose every
  link is legitimately at a root stays unfilled and keeps the walk, which is still correct.
- The GIN index and the `'{}'` default add write cost to every link insert, and
  `refresh_link_ancestors` adds one recursive pass over the code's nodes to every link rebuild.
  Both are load-time costs; no page pays them.
