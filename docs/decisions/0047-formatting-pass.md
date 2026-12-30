# 0047 Site-wide formatting pass

## Context

The owner asked that the site "actually looks good", pointing to StatePulse, the predecessor, as the
standard for polish. A review of every public page at 1280, 768, and 375 px in both themes (K-39)
found shared faults rather than page-specific ones, and three conflicts between the design spec's
dark palette and its own rules on reserved colors.

## Decision

**Reserved colors in dark mode.** Design spec section 3 lists dark values that break sections 1 and
8 of the same spec and AGENTS.md section 8:

| Token | Spec dark value | Conflict | New dark value | Contrast on `--surface` #181C23 / `--bg` #12151A |
| --- | --- | --- | --- | --- |
| `--bad` | #F87171 | The same color as dark `--rep`, so "Failed" and "Not adopted" read as Republican. Red is reserved for party. | #E879F9 (magenta) | 6.94 / 7.43 |
| `--warn` | #FBBF24 | Yellow, which must mean only "new since you last looked". | #D6A77A (tan, the dark partner of light #9A4A06) | 7.87 / 8.42 |

Both pass WCAG AA for text (4.5:1) on every dark background, including `--raised` #20252E (6.25 and
7.08). The light values are unchanged: light `--bad` #9F1D1D is a dark maroon that stays distinct from
light `--rep` #DC2626, and light `--warn` is already orange-brown. Dark `--amber` stays #FB923C
(decision 0040).

**Pending invitations.** Design spec section 7 gives pending invitations "a yellow dot", which also
conflicts with section 1. A pending invitation now has a navy dot (`.dot.invite`). The folder dot for
new activity stays yellow.

**The spec is updated** to match: section 3's dark `--bad` and `--warn` cells, and
section 7's "(with a yellow dot)" for invitations, which now reads "(with a navy dot)". The owner
approved the spec change, made in the same pull request.

**Navigation.** The public navigation gains "Legislators" (`/legislators`, K-32) directly after "Your
legislators", so the two people pages sit together. This replaces the line in decision 0039 that kept
the directory out of the navigation because section 9 lists seven items; section 9 now lists it.

**What we took from StatePulse.** StatePulse shared Kestrel's paper, ink, and navy roots. The parts
that made it read as finished, and that fit the spec:

- Tight, even table rows (8 px by 12 px cells) with rules between rows, and right-aligned number
  columns whose headings align with them. Kestrel's `.t th` outranked `.num`, so every number heading
  sat left of its column; `.t th.num` now aligns right.
- Quiet secondary actions: StatePulse used outline buttons inside lists. Track in a bill row is now the
  plain button style, so a 50-row list is not a column of navy blocks. The button keeps its navy
  border when the bill is tracked. (Styling only; `TrackButton` is unchanged.)
- Link underlines set below the descenders at 1 px, thickening on hover; bill-number links underline in
  `--line-strong` so a column of monospace numbers is not a row of heavy rules. A button that is a link
  no longer shows an underline.
- Wrapping safety on every page (`overflow-wrap: break-word` on text and headings), so long bill titles
  and motions never push the page sideways.
- Thin themed scrollbars, smaller page titles on phones (30 px at 640 px and below), and lists that
  read as stacked rows on phones instead of squeezed tables.

**What we did not take.** StatePulse's colored card header bands, shadowed cards, the gradient over
the page background, badges for every status, icons before headings, Title Case headings, green and
red Yea and Nay, monospace for large numbers, an amber call-to-action button, and entrance animations
on page load. Each is forbidden by the design spec (sections 2, 3, and 10) or by AGENTS.md section 8.

**Phone tables.** A new `.t.log` table pattern serves dated lists (bill history, recent floor votes,
hearings): at 640 px and below each row becomes a short muted line (date, place, bill) over the main
cell at full width. Wide tables that are true grids (roll call by member, figures) keep their
sideways-scrolling box. The bill list keeps its columns between 641 and 1024 px by letting the title,
last action, and stage name wrap, which removes the sideways page scroll it had at 768 px.

**Spacing.** Off-scale values in the stylesheet moved onto the 4, 8, 12, 16, 24, 40 scale (row
padding, field and toast spacing, the invitation card, the page's bottom padding). The last inline
layout styles (a table column width and the vote key swatches) became classes.

**Stylesheet check.** `make check` runs `scripts/checks/css_braces.py`, which tokenizes each web app
stylesheet and fails on an unbalanced brace, a block opened inside a style rule, or an @media block
inside another. A lost closing brace from a merge has silently pulled later rules into an @media block
more than once.

## Consequence

- Dark-mode "Failed" and "Not adopted" are magenta. A reader who knows the light theme sees a different
  hue for the same word, which is acceptable because results are always words (section 4).
- Every `.t log` table carries explicit ARIA roles (`table`, `rowgroup`, `row`, `columnheader`,
  `cell`) on each element, because some browsers drop native table semantics once the phone layout
  replaces the table's; `test/log-table-roles.test.ts` checks it.
- Any new dated list should use `.t log` with a `log-main` cell, and any number column should put
  `num` on its heading as well as its cells.
- A future stylesheet that adopts CSS nesting must relax the check's nesting rule in the same change.
