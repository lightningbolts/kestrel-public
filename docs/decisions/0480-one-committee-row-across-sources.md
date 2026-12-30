# 0480 One committee row per committee across sources

## Context

Production showed committees stored two or three times in one chamber (K-422). Ohio had 47 name
groups with 98 active top-level rows and 566 seats on them: House Finance was
`ocd-organization/519539ad-…`, `ocd-organization/a430e51f-…`, and `oh-solar/cmte_h_finance_1`.
North Carolina had five groups, and Connecticut, California, Oklahoma, Georgia and Colorado one
each, all pairs of Open States rows. The site listed each copy, split members, hearings and bills
across them, and the shared name matcher (decision 0308) linked nothing when two active rows fit.

There were two causes.

1. **The Open States people repository holds two files for one committee.** In the archive read
   on 2026-12-03, `data/oh/committees/` has `lower-Finance-519539ad-….yml` and
   `lower-Finance-a430e51f-….yml`: one name, one chamber, one source page
   (`ohiohouse.gov/committees/finance`), the same 28 members. The same holds for Ohio House
   Commerce and Labor and Public Insurance and Pensions, Ohio Senate Addiction and Community
   Revitalization (one file still under its old URL), five North Carolina groups (one file each
   from `ncleg.gov/committees` and from the committee's own page), Connecticut Education,
   California Housing Construction Innovation Select, Oklahoma State Tribal Relations, Georgia
   Special Rules and Colorado's Pension Review Commission. These are one committee scraped twice,
   not a prior session's: both files are current and carry the same roster. The importer reused
   another adapter's row by name but never another Open States file's, so each file became a row.
2. **A fast adapter wrote its own key.** `write_committees` upserted by `source_key` only, so the
   Ohio adapter's `oh-solar/cmte_…` keys (decision 0231) and a hearing's committee key made new
   rows beside the Open States one. The people importer already reused a fast adapter's row when
   it came first; nothing did the reverse.

## Decision

- **One committee per group.** A top-level committee is one committee per jurisdiction, chamber
  (none for a joint committee), and name as `committee_identity.group_name` reduces it:
  `committee_kinds.match_name` (decision 0264), less a leading "House", "Senate" or "Assembly".
  "Select" and "Joint" stay in the name, since a select and a standing committee of one subject
  can sit side by side. Subcommittees are not grouped; their parent and name tell them apart.
- **The canonical row** of a group is its active row with seats, then the Open States row, then
  the oldest (lowest uuid v7 id). The repair picks with this order; at ingest a group has one
  active row once the repair has run.
- **Resolve by name every time; no alias table, no migration.** `write_committees` (every bill
  committer, committee votes, action key links) and the hearing committee insert ask
  `resolve_keys` first: a top-level key with no active row of its own takes the group's canonical
  row, and no row is inserted or renamed. The key is never stored, so the next run resolves by
  name again to the same row: the same payload writes nothing new. This is the smallest design
  that is idempotent, and it is what the people importer and the New York adapter
  (`stored_committees`) already did one way. An alias table would add a migration, a second
  writer path, and a key to keep in step when a canonical row is retired. A key whose own row is
  active keeps it, so a source that came first keeps its row and its seats.
- **The people importer folds its own duplicates.** A top-level file whose group already has a
  canonical row under another key (another adapter's, an earlier file's in the same archive, or
  a retired copy's) reuses that row and seats its members there. A subcommittee of a folded file
  is written under the row its parent folded into. Seats left on a retired copy are removed by the
  next complete import, as for any seat its files no longer give (`replace_seats`).
- **Repair:** `python -m kestrel_ingest.pipeline.committee_dedupe [--dry-run] [all | state ...]`
  folds each group's other active rows into the canonical one. It moves seats (one the canonical
  row already holds on the unique key stays on the copy rather than collide), bill sponsors, bill
  actions, amendments, votes, hearings and subcommittees, then sets each copy `active = false`.
  It deletes no row and records no event (rule 26: this is not news), prints counts per state,
  and a second run changes nothing. It runs from merged code on the archbox, not from a branch. It writes
  through `pipeline.commit.fold_committee_copies`, since the committer is the one writer of these
  tables (rule 2, `test_single_writer.py`).

## Consequence

- Ohio's 98 active rows in 47 groups become 47 after the repair, and every later Ohio fast
  adapter or Open States run keeps them at one.
- A subcommittee whose parent key was folded finds its parent only when the snapshot carries the
  parent too (as `or_olis` and `oh_solar` do); otherwise it is stored without a parent, as any
  subcommittee with an unknown parent was before.
- A committee renamed at one source so its name no longer reduces to the canonical row's makes a
  new row under that source's key, as before; the repair folds it once the names agree again.
- Washington (its roster is its own table) and Congress (`govinfo/` keys shared by BILLSTATUS and
  congress-legislators) are not changed in practice: their keys already have their own rows.
