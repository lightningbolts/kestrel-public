# 0083 Type scale, phone layout, and data-built titles

## Context

The owner saw text for sections, headers, and captions drawn at different sizes across the site. An
audit of `globals.css` found secondary text at five sizes (12.5, 13, 13.5, 14, and 14.5 px), so a
source line, a breadcrumb, and a note beside each other did not match. A heading set outside a
`section-head` sat 0, 15, or 16 px above its content where a `section-head` sat 12 px, and a source
line sat 8 or 15 px under its table. The `.muted` class had no rule at all, so text marked muted was
drawn in full ink.

The K-75 review also left the phone-width follow-ups open: the workspace tree pushed every folder's
view below the fold, the dashboard bar chart was a fixed-width SVG that shrank its labels to about
6 px at 375 px, and the roll call and text-version tables scrolled sideways. Several copy rows
needed feature work: tab titles that should match the page's h1, a time zone name on the hearings
page, real chamber names in the people filter, a way back from an empty roll call, a link from the
unknown-jurisdiction message, figure explanations moved out of the title, a linked home bill count,
and vote-switchers in "Who could offer it".

## Decision

1. **One type scale.** `:root` names seven sizes (`--text-display` 52, `--text-title` 36,
   `--text-section` 22, `--text-sub` 17, `--text-body` 15, `--text-row` 14.5, `--text-small` 13.5),
   and every text rule uses one of them. All secondary text is 13.5 px. Control text, the 16 px
   address field (iOS zooms a smaller field), and the 30 px phone-width title keep their sizes.
   `h4` is a small muted label, and `.muted` sets the muted color.
2. **One heading gap.** An `h2` or `h3` directly in a section sits 12 px above what follows, the same
   as a `section-head`. A source line sits 8 px under whatever it follows. The resets use zero
   specificity (`:where`), so a spacing class on the next element still wins.
3. **The workspace tree is a drawer at 640 px and below.** `WorkspaceFrame` (a client component)
   wraps the layout, and a "Workspace" button in the account bar opens the tree from the left over
   a scrim. Esc, the scrim, and following a link close it. The drawer rules apply only under
   `@media (scripting: enabled)`, so without scripts the tree stays stacked above the view as before.
4. **Bar charts are HTML.** `BarChart` draws each row as a label, a bar whose width comes from data,
   and the linked value. Text keeps its size at any width, and at 640 px and below each label sits
   over its bar.
5. **Stacked vote tables.** The full roll call, the party-break table, and the text versions table
   use the `.stack` layout at 640 px and below.
6. **Titles from page data.** The people, compare, and executive orders pages build their tab title
   in `generateMetadata` from the same cached shared read the page uses, so the tab says what the h1
   says.
7. **Who could offer it** lists the members who changed sides on the bill first, each with the Aye
   and Nay roll calls they cast, then the prime sponsor and cosponsors, a member listed once. The
   members of the committee that has the bill next (technical spec section 16) are still not
   listed; that needs the next-committee lookup, which nothing stores yet.
8. New wording came from Neon (agy, `gemini-4-neon-high`) and is applied as written. One adjustment:
   Neon's vote-switcher line says "Voted Aye on N roll calls, Nay on M". Changed sides is a lean
   (for or against the bill), which can differ from the position on a motion, so the counts behind
   the line are literal Aye and Nay casts, which keeps the sentence true.

## Consequence

- New text uses a token, not a pixel value. `test/k76-type-mobile.test.ts` fails on a raw text size
  in `globals.css` outside the listed exceptions.
- The map legend uses `--text-small`; MapLibre's own attribution keeps its size.
- The SVG chart classes (`chart-label`, `chart-bar`, `chart-value`) are gone; the old tile-map
  classes from before K-27 are still unused and can go in a cleanup.
