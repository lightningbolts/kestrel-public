# 0693 A statute section page costs a few index lookups

- Date: 2026-12-09
- Task: K-713
- Builds on: rule 25, decision 0063, decision 0687 (read-efficiency rules, K-706), decision 0690

## Context

On 2026-12-09 kestrel.joinclick.co was down for about 9 hours: the production Postgres (Supabase,
Small compute) ran out of disk read budget, and the same reads used 247 of the 250 GB monthly
egress. The owner will not upgrade compute, so reads have to get cheaper.

Measured in production on 2026-12-09, over 44 s while a crawler walked every Iowa section page
(about 0.6 pages/s), the database spent about 13 s on three web queries:

1. `resolveCite`: `select cite from core.statute_nodes where jurisdiction_id = $1 and removed_at is
   null and (cite = $2 or right(cite, length($2) + 1) = ' ' || $2) order by ... limit 1`. 56 calls,
   3.1 s. `right(...)` matches no index, so each page read every node of the state
   (`core.statute_nodes` is 1.2 GB; one state has up to about 100,000 nodes).
2. and 3. `statuteBills` on a part or section page: `with recursive subtree as (...)`, once for the
   count and once for the list. 221 calls, 10 s, about 45 ms each. For a section the subtree is
   only the node itself. Its prefix rules (`l.cite like $2 || '.%'`, `l.cite like $2 || ' %'`)
   cannot use an index under a generic plan either, so each call also read every link of the state.

Some of these pages returned 500 at the web role's 2 s statement timeout.

## Decision

- **resolveCite reads an index.** Migration `k713_statute_page_reads` adds
  `statute_nodes_cite_tail on core.statute_nodes (jurisdiction_id, split_part(cite, ' ', -1)) where
  removed_at is null`. `split_part(cite, ' ', -1)` is `citeTail()` in SQL: the text after the last
  space, or the whole cite. The query adds `split_part(cite, ' ', -1) = split_part($2, ' ', -1)` and
  keeps its old match and its order (the exact cite first, then the shorter, then by cite). The new
  condition follows from the old match, so it only narrows what the index returns: a cite equal to
  the tail has the tail's last word, and so does a cite ending in a space and the tail, even when a
  typed slug's tail has a space in it. It is an expression index, not a stored slug column, because
  the loader (services/) is not changed.
- **A node with no subtree skips the walk.** `statuteNode` reads, for the asked-for node only, an
  exact `leaf` flag: no live node has it as its parent (one probe of `statute_nodes_children`). It
  is not read from `child_count`. That column is 0 on every node of a code not yet filled, and it
  can lag a load until its finish (decision 0690). Either way it would call a chapter a leaf and drop
  its bills. `statuteBills` skips the recursive CTE when the node is a leaf or is removed. The walk
  starts only from a live node and follows only live children, so a leaf's subtree is the node
  itself, which `l.cite = $2` already matches, and a removed node's is empty. A node without the flag
  (rows from `statuteChildren`, the whole code) walks as before.
- **A leaf's links are byte ranges on a pattern index.** Migration `k713_statute_page_reads` also
  adds `statute_bill_links_cite_prefix on core.statute_bill_links (jurisdiction_id, cite
  text_pattern_ops)`, as K-180 did for vote keys. For a cite with no LIKE metacharacter (`%`, `_`,
  `\`), `like X || '.%'` is exactly "starts with X." which is the byte range `[X., X/)`, and
  `like X || ' %'` is `[X , X!)`. The leaf query reads them with `~>=~` and `~<~`, which compare
  bytes whatever the database collation. A cite with a metacharacter keeps the LIKE form, because its
  wildcards match strings a range would not. It still has no recursive CTE.
- **The migration.** Both are plain `create index`, since Alembic runs in a transaction and
  `concurrently` cannot. Each takes a SHARE lock: reads go on, and writes to that table wait for the
  build. The statute loads are paused for the deploy. `lock_timeout = '10s'`, so a busy table fails
  the migration rather than queueing page reads behind it; run it again. `statement_timeout` is set
  from a local measurement (see Consequence).
- **Non-leaf nodes keep the walk.** A chapter's or title's bills include links to its descendants.
  The U.S. Code's and most states' descendants do not share their parent's cite text (`5 U.S.C. ch.
  6` is no prefix of `5 U.S.C. 603`), so no prefix or range finds them. Bounding the walk by depth
  bounds nothing real, because the walk already ends at the leaves and a code's tree is at most about
  10 levels deep. Replacing it needs a per-node bill table written with the links, the follow-up
  decision 0690 names. K-713 leaves the non-leaf query unchanged.

## Consequence

- A section page reads its node through `statute_nodes_cite_tail`, its leaf flag with one probe of
  `statute_nodes_children`, and its bills' links through `statute_bill_links_cite_prefix`. It walks
  no tree and reads no other node or link of the state.
- `apps/web/test/k713-section-page-reads.test.ts` freezes the SQL from before K-713. On one seed it
  checks that resolveCite gives the same cite for every tail, and that statuteBills gives the same
  rows and total for every node, session, excluded session, limit, and cursor. It also checks, under
  `force_generic_plan`, that resolveCite plans an index scan on the tail index, and that a leaf's two
  queries plan no recursive CTE and read the pattern index.
- The leaf flag is read one statement before `statuteBills`, in the same request. If a load commits
  a first child under a section between the two, the page shows that section's bills as a read a
  moment earlier would have. The next read sees the child.
- Build time: measured locally on synthetic tables at production size (1.47M nodes, 644 MB; 2.43M links, 418 MB on 2026-12-09), each index took about 3 s. The migration's statement timeout is 15 minutes, for Small compute's throttled disk reads.
- Part and title pages still walk the tree. Their cost needs the per-node bill table of decision
  0690's follow-up.
