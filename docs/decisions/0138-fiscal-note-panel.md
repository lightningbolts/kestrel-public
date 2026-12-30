# 0138. The fiscal note panel on the bill and text pages

## Context

K-94 (decision 0112) fills `core.fiscal_note_packages` and `core.fiscal_notes` from OFM, and left the
bill page panel as a separate web change. The design spec (section 11) says the panel shows the
agency, a small table of cost by biennium and fund, FTEs, and local impact, with a link to the OFM
note, and "Not parsed" with the link when parsing failed. It does not say which of a bill's packages
to show, or what the text page shows.

## Decision

- **Which packages.** One per thing costed: each version, each amendment, and each proposed
  substitute (OFM's version key, the proposed flag, and the amendment name). Each shows its newest
  package, by publish date and then package id, so a Final replaces the Partial before it and a
  Revised replaces the Final. A package that left OFM's list (`removed_at`) is not shown. The
  packages are listed newest first, three shown and the rest under "Show all N fiscal notes".
- **Each package** has a heading with its status and what it costs ("Final fiscal note on ESHB",
  "... on amendment AMH CS H2077.1", "... on proposed substitute"), its publish date, and a link to
  the package PDF. A package with no stored version is named by OFM's version key.
- **Each note** shows its agency, then a table of accounts by biennium in whole dollars (a minus
  sign for savings, with a footnote), a Total row when there is more than one account, the first
  biennium's FTEs, and local impact when the note states it. "No fiscal impact" and
  "Indeterminate" are said in words. Each note links to its page in the PDF (`#page=N`).
- **Not parsed.** A note that is `needs_review` or `failed` says "Not parsed" with its link and no
  figures. A package with no notes says "Queued" while `pending` and "Not parsed" otherwise, with
  the package link. Neither is ever shown as zero.
- **Where.** The bill page shows every package, after the bill text. The text page shows the
  packages on the version being read, and says when another stored version has notes. A proposed
  substitute's package is on the bill, not a version, so it never counts as another version's note;
  OFM also puts a proposed substitute's draft name in the amendment field, so "proposed substitute"
  wins over the amendment name in a heading. A Washington
  bill always has the panel, empty or not ("OFM has not published a fiscal note for this bill.");
  another legislature's bill has it only when it has notes, because OFM covers Washington only.
- **Source.** Each package cites the OFM adapter (`wa-ofm-fiscal-notes`) as of its newest finished
  read; an empty panel cites that read too.
- The read is cached with the bill (`billTag`), like the bill's other shared reads. Neon wrote the
  copy, used word for word. `packages/schema/src/core.ts` gains read-only models of both tables.

## Consequence

`apps/web/test/fiscal-notes.test.tsx` covers which packages are shown, note order, the table and
totals, "Not parsed" with its link, queued and failed packages, the fold, the empty case and its
source, and both pages.
