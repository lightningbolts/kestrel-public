# 0394 Dark ordered scale, phone widths, focus rings, frames, and real separators

## Context

A review on 2026-11-30 (K-321) checked the stylesheet and the page frames against design spec
sections 2, 3, 4, and 10 and found drift: the dark theme reused the light ordered scale, so its
darkest step nearly vanished on the dark surface and every bar chart, trend bar, seat color mode, and
map swatch read backwards; the date field's picker ignored the footer's color scheme switch; the home
tile map and the account bar ran off a 375 px screen; editors saw position buttons in plain ink; the
segmented control clipped its focus ring and left dangling borders when it wrapped; `/health`,
`/account`, and two dashboard pages sat outside the page frame; the eyebrow's parts had no text
between them; and several spacings were off the 4/8/12/16/24/40 scale.

Decision 0294 drew the eyebrow's separator as a middle dot in CSS. Design spec section 2 lists
"Middle dots joining metadata" under patterns to avoid and says to use commas. The spec ranks above
decisions (AGENTS.md section 2), so the spec wins.

## Decision

1. **Dark ordered scale.** Both dark blocks define `--s1` to `--s4` as #4F6F99, #6A8BB8, #93B2DA,
   #C9DBF2: dark to light, so `--s4`, the top step, stands out most, as #1F3D61 does on paper. Each
   step is 3:1 or more on the dark `--surface` (3.3, 4.9, 7.8, 12.1). The spec's color table names
   them. A tile label on the strong steps uses `--surface`, which reads in both themes.
2. **Date fields** carry no `color-scheme` of their own and inherit the root's, which the footer
   switch sets.
3. **Phone widths.** At 640 px and below the home tile map drops the country layout and wraps the
   loaded states as 40 px or wider tiles (the empty shape squares go). The account bar wraps, and its
   Search button drops to the icon, as the public bar's does.
4. **Position buttons** name their grade's color with a selector that outranks `.sel > button`, and
   carry the grade's swatch. The menu places itself with `placeMenu` and `scrollWithin`, as
   `MenuSelect` does.
5. **Focus rings.** A segment's ring sits inside it (`outline-offset: -2px`), as a tab's does, since
   the control's `overflow: hidden` clips an outside ring. A pick menu's item shows the navy ring
   inside it instead of none. The segment dividers are the frame color through a 1 px gap, and
   segments grow to fill a wrapped row, so no border dangles.
6. **Frames.** `/health` uses the public layout (header, search, keyboard, footer) and `PageShell`
   with the crumbs "Kestrel / Data health"; its failed runs are a section, its counts and durations
   right-aligned, its times `formatDateTime`, and its source line copy C-10. `/dashboards/[scope]`
   and `/dashboards/districts/[map]` use `PageShell`. `/account` has a layout with the footer and
   `KeyboardShortcuts`, so its Search button opens search.
7. **Eyebrow.** The parts are separated by a comma and a space that are DOM text, so a copied line
   and a screen reader read "HB 1772, 2026 Regular Session". This replaces decision 0294's dot. The
   literal dots and arrows on the workspace picker, the lobbying month pager, and `WeighIn` are
   commas or plain link text.
8. **Tables.** The header rule and bottom alignment apply to `thead` cells only; a row heading in
   the body sits on its row's rule. `.stack` spacing skips tables. In a stacked table at phone width
   the label and the value are two columns: the cell lays out as a one-row CSS table, so a label is
   at least 112 px and never wraps, and a value made of a link and text stays one cell. (A CSS grid
   would split a value's link and text into separate grid items.)
9. **Names.** Seat chart delegates and roll call members render through `PersonName`. The dashboard
   bar chart has only a ready-made suffix, not a party and district, so it draws `PersonName`'s
   shape itself: the name alone in the link, the suffix after it in the party's color.
10. **Spacing.** `.head + .section` has no top margin, so the head's 24 px holds. A panel
    sub-heading is 24 px above and 12 px over its content, 0 above when first. The source line sits
    8 px under its box on the committee page, vote panels, executive order page, and `/compare`. The
    makeup panel's table runs edge to edge. Workspace cards match boxes (surface, no radius). The
    dashboards and district tables keep their first column in view while they scroll. The seat bar
    no longer clips its half mark, and the pace grid fits under 352 px.

## Consequence

The dark theme's charts read in the same order as the light theme's. Pages at 375 px no longer
scroll sideways for the tile map or the account bar. Every page named here uses `PageShell` and the
site footer. A metadata line whose facts contain commas ("Thursday, Nov 19, 2026") now reads with
commas between parts too; the spec accepts that over a dot. The workspace picker's cards are no
longer white on paper and rounded; they look like every other box.
