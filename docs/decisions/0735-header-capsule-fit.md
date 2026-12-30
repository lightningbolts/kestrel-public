# 0735 The header capsule matches Search, and every phone header is one row

- Date: 2026-12-11
- Task: K-768
- Builds on: decisions 0447 (control heights), 0492 (the workspace bar), and 0727 (the header capsule). Supersedes the two-row phone workspace bar of K-434.

## Context

The owner reviewed the K-737 capsule (alert bell + Ask Kestrel) on 2026-12-11. It was 44 px tall
(`--control-h`) beside a 36 px Search pill (`--control-h-sm`) on a desktop. Its hover shade was
drawn by the button, which filled the whole cell and ran against the capsule's border and divider.
At phone width the workspace bar wrapped into three rows (button, brand and Search; then the
capsule and avatar; then the links), and the public header's Menu `<details>` shrank under its
own button, so Menu ran into the capsule at 375 px and the avatar was squeezed to 4 px at 320 px.

## Decision

- The capsule's height is `--control-h-sm`, the Search pill's token: 36 px above 900 px and 44 px
  at 900 px and below. Same 1 px border and 14 px side padding.
- The hover (`--sunk`) and press (`--track`) shade is one `::before` pill inset 2 px inside each
  cell, so it never touches the border or the divider. Above 900 px each button is exactly its
  cell's height, like every header control there (decision 0447: 44 px targets at 900 px and
  below), so its own 2 px navy focus outline, 4 px inside the button, traces the shade's edge. At
  900 px and below each button keeps its 44 px target, a pixel past the capsule's 42 px inside.
- At 640 px and below the workspace bar is one row, like the public phone header: the Workspace
  button as a folders icon (its word stays its accessible name), the brand, Search, the capsule and
  the avatar. Public site and Workspaces are already in the avatar menu, and the workspace's name is
  in each page's breadcrumbs, so the links row is hidden there. `--ws-bar-h` is 61 px at every phone
  width.
- At 400 px and below the public header's controls never shrink (`flex: none`) and its gaps are
  8 px. At 360 px and below (a 320 px phone) Search, Menu and each capsule part are 40 px wide, Menu
  is a three-line icon drawn in CSS (its word stays its accessible name), the brand is 18 px, and
  gaps are 6 px. The workspace bar does the same.

## Consequence

The K-434 test "keeps the phone bar to two fixed rows" still passes unchanged, because its
declarations (`flex-wrap: wrap`, the `::after` break, the orders) remain, but the break and the
links row are now hidden at phone width. A later change to that test should describe one row.

The K-737 capsule test still finds `min-height: 44px` on both buttons' base rules; above 900 px a
`min-height: 0` rule now sets them to the cell's 34 px, the mouse-size target every desktop header
control has (the Search pill is 36 px).
