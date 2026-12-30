# 0081: One text contrast floor, and controls that do not move the page

## Context

The design spec (section 4, Accessibility) asks for text contrast of at least 4.5:1 in both themes. Several
text styles missed it:

- `--faint` text (source lines, tree and tab counts, search placeholders, timeline axis labels) measured
  2.7 to 3.2 in the light theme and 3.4 to 4.0 in the dark theme.
- The light party colors and the oppose amber measured about 4.1 to 4.6 as text on `--sunk`, so the same name
  suffix passed on one panel and failed on the next.

## Decision

- All secondary text uses `--muted`. `--faint` stays for non-text marks only (rules, empty bars, dots).
- Light-theme text uses darker shades of the party and oppose colors: `--dem-ink` #1D4ED8, `--rep-ink` #B91C1C,
  `--ind-ink` #4B5563, `--amber-ink` #A14A0A, each 5:1 or more on `--sunk` and `--bg`. The fills for seats,
  tiles, and bars keep the existing colors. In the dark theme the ink tokens equal the fills, which already pass.
- The design spec color table names both rules.

## Consequence

Text on every surface clears 4.5:1 in both themes, and a reader sees the same party color weight everywhere.
A new text style must use `--ink`, `--muted`, or an `*-ink` token, never `--faint` or a raw fill color.
