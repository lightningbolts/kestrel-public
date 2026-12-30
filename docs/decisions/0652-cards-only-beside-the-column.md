# 0652. White cards only beside the centered column

## Context

The design spec's container table already put text, tables, charts, and filter forms on the page
with no container. But `.box` still drew a fill and a rule by default, and a dozen area rules took
it off again in some places and added a raised white card in others: every workspace form and
`.box.pad` (so "Plan and billing" was one sentence in a white card), the workspace bill page's main
column, dashboard panels, the /people filters, a fiscal note, and the facts on a law title page.
Empty-state lines inside a box were inset 20 px. On 2026-12-07 the owner asked to drop these
needless cards across the site, keeping a white card only for content that is not centered.

## Decision

- `.box` is a grouping with no fill, rule, or inset, and the blocks inside it (`.pad`) take none
  either; blocks that used an inset to stand apart keep 16 px between them. A box's foot row (New
  client) has no rule or side inset.
- Removed: the raised card on workspace `.box.pad` and `.form-box`, on `.ws-bill .box`, on
  `.dash .box.pad`, on the /people filter block, and the fiscal note card (now a ruled block).
  Dashboard empty states lose their inset.
- A white card stays only beside the centered column: cards side by side in a row (`.rep-card` on
  Your legislators) and the cards of an aside (the workspace bill page's side column, its related
  bills). Menus, popovers, dialogs, and the invitation card are not page containers and keep theirs.
- The bill text was already flat in the bill pages; the spec now says so.

## Consequence

Content in the main column lines up with its heading on every page, and one CSS rule decides it
instead of per-area overrides. A future card must sit beside the column, in a row of cards or an
aside.

The people filters' switches on a phone size each segment to its label and fill the width, instead
of equal shares: "Independents and others" overran an equal quarter of the party switch at 375 px
while "All" sat in a wide segment. Each segment keeps a 52 px floor so it stays a whole tap target.
