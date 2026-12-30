# 0721 A code's only root reads its bills like the whole code

- Date: 2026-12-10
- Task: K-758
- Builds on: rule 25, decisions 0690, 0693, 0694, 0720

## Context

`/law/ca/CA-+Cal._Code` (California's only root, "Cal. Code") returned 500 on most cold loads: the
statement passed the web role's 2 s statement timeout. After K-756 every California link carries
`ancestors`, and `l.ancestors @> array['Cal. Code']` matches every one of them (255,852 links).
Measured in production: the count alone takes 3.9 s (a GIN bitmap index scan, then a hash join to
`core.bills` and a count distinct over 256,000 rows). Colorado's only root "C.R.S." matches 46,872
links. A code with one root has the same bills under that root as the whole code.

The whole-code path (`node === null`) already avoids this: it counts and lists from the precomputed
`core.statute_code_bills` (K-694, decision 0694).

## Decision

- **`statuteBills` treats a code's only live root as the whole code.** When `node` is a live root
  (`parent_cite` null) and its jurisdiction has no other live root, it reads the bills from
  `core.statute_code_bills` with the same session filters, cursor, ordering, and limit the
  whole-code path uses: the same SQL the code page sends, with `$2` null. A code with several
  roots keeps the current walking path, and so does a removed node and a node with a parent.
- **The probe is one statement.** It asks `not exists` another live root, on
  `statute_nodes_children` (`(jurisdiction_id, parent_cite, sort_key)`, so `parent_cite is null`
  reads the code's few roots), and `exists` a `core.statute_code_bills` row on its primary key. It
  reads no node under the root and no link.
- **Until the code's bill list is built the root keeps the walk.** The probe requires a
  `core.statute_code_bills` row. The loader rebuilds that table with the links (K-694), so a loaded
  code has it; a code whose first load has not finished keeps the walking path, as a code whose
  child counts (decision 0690) or ancestors (decision 0720) are not filled does.
- **`apps/web/test/k758-single-root-bills.test.tsx` proves the results unchanged.** It seeds one
  root over two titles and sections whose cites the root does not text-prefix, with each link's
  stored ancestors and its `core.statute_code_bills` row as the loader writes them. It checks that
  `statuteBills(root)` returns the same rows and `total` as `statuteBills(null)` for every session
  filter and across a cursor page, and that the root sends the whole-code SQL. Then it adds a
  second root and checks each root lists only its own bills.

## Consequence

- California's and Colorado's root pages count and list their bills from the precomputed table, as
  the code page does, instead of reading their 255,852 and 46,872 links through the ancestors GIN
  index. Section and part pages are unchanged.
- The results match the walking path: `core.statute_code_bills` holds one row per bill that changes
  the code, rebuilt from the same links the walk reads.
- A single-root code whose bill list is empty (a first load before its finish) keeps the walk until
  the loader builds it, so its page stays right.
- Every root page sends one short probe before its count and list. It is an index lookup on the
  code's roots and the code-bills primary key, and no page scans the code's nodes.
