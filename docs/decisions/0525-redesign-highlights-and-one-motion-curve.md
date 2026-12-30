# 0525 Every highlight is the redesign's rounded shade, and every control moves on one curve

- Date: 2026-12-04
- Task: K-473

## Context

On 2026-12-04 the owner sent a screenshot of a workspace list in Table view and asked that every highlight on the site match the redesign, and that every button, dropdown and navigation control move smoothly. In the screenshot a hovered row was a square slab that ran to the table's edges, the "Review position" tag under the position menu was a square box, and Remove was outlined in magenta. The redesign's highlight is the menus' and the folder tree's: a `--sunk` shade with 8 to 9 px corners, inset from its container, which slides from row to row (K-463, decision 0516).

The design spec's buttons are primary, plain and quiet (section 4, "Buttons"). It names no destructive button. `--bad` is the failed result's color (section 3). Decision 0295 had drawn Remove in `--bad`, which reads as pink or magenta in dark mode.

## Decision

1. **One curve.** `--ease` is `cubic-bezier(0.32, 0.72, 0, 1)`, the segmented thumb's curve (decision 0463). Every button, field, menu row, tab and navigation link moves its background, color, rim and shadow over 120 ms on it. Sliding highlights move over 200 ms. Menus open with the existing `drop` (fade and 4 px drop, 120 ms) on `--ease`.
2. **Menus fade out as they close.** The listbox and Track menus are rendered only while open. `lib/menuExit.ts` (`useExitRef`) leaves an inert, hidden copy of the closing list in its place, plays `drop-out` on it, and removes it after the fade (at most 400 ms). The `<details>` menus (the site Menu and the workspace switcher) close at once: a fade on `::details-content` kept the Menu's links unfocusable while it opened, and `test/k433-browser` caught it.
3. **Table rows.** A hovered row that opens in the side panel, and the row J and K move to, are a `--sunk` shade with 8 px corners, 3 px inside the row's rules and 4 px inside the table's edges. Two shaded rows never touch. A row's cells cannot round one box, so each cell paints its part as background images (`--row-shade`, a registered color, so it fades in 120 ms); a stacked row on a phone takes the shade itself. Cell rules set only `background-color`, never the `background` shorthand, which would erase the shade. In the workspace list's Table view one highlight slides between the rows (`components/RowGlide.tsx`, `useHoverGlide`).
4. **Remove is the plain pill.** `.btn.danger` keeps its class, for the disabled rule, but has no color of its own. The confirm step (`ConfirmButton`) guards every remove.
5. **The Review position tag** is a bordered pill (999 px corners), as the spec's "bordered tag".
6. **More lists slide one highlight** through `lib/glide.ts`: the alert bell, the search dialog's results, the address suggestions, and the Gantt's rows (`glideToBox`, for a row that is not one element). `useMarkedGlide` follows the row a listbox marks `aria-selected`.
7. **Reduced motion** drops every transition and animation, on `::before` and `::after` too, which `*` does not reach. No ghost is made.

## Components, before and after

| Component | Before | After |
| --- | --- | --- |
| Workspace list Table view rows (`BillTable`) | Square `--sunk` slab on every cell, edge to edge, 120 ms linear | Rounded 8 px shade, 3 px and 4 px inset, sliding between rows on `--ease` |
| Keyboard-current row in every `.t` table | Square `--sunk` slab on the row | The same rounded, inset shade, fading |
| Dashboards' sticky first cell | Its own `--sunk` rule on focus | Fill color only; the row's shade paints over it |
| Roll call "broke with party" cells | `background` shorthand | `background-color`, so the row shade shows |
| Review position tag (`.pos-review`) | Square box, 3 px corners | Bordered pill |
| Remove and other `.btn.danger` buttons | Magenta (`--bad`) rim and text, tinted hover | The plain pill: gray rim, navy under the pointer |
| `.btn` | Background, color, rim, 120 ms linear | Plus shadow, all on `--ease` |
| `.sel` button and options, `.pick-menu` items, fields, `.k-*` controls, segments | Some with linear transitions, some with none | 120 ms on `--ease` |
| `.sel`, `.pick-menu`, workspace switcher, site Menu, bell, address menus, dialogs | `drop` on `ease-out`; closed at once | `drop` on `--ease`; listbox and Track menus fade out |
| Site Menu links | Current and hover both `--sunk`, touching | Current `--track`, 4 px gap; the sliding hover main added the same day (K-463 follow-up) now runs on `--ease` |
| Alert bell rows, bell button | Row shade jumped; button 4 px corners under the workspace rule | Sliding highlight; a round button |
| Search results, address suggestions | Shade jumped between options | One sliding highlight |
| Gantt row highlight | Square full-width slab that jumped | Rounded, inset, sliding |
| Side panel close, Markdown toolbar buttons | 4 px corners | 8 px corners, on `--ease` |
| `details.more` summaries | Square slab under the pointer | 8 px corners, fading |
| Home "Pick up where you left off" cards | Square card filled `--sunk` under the pointer | Rim darkens and title turns navy, as in the workspace |
| Header links, Menu and Search pills, footer links, workspace bar links, tabs, settings tabs, board cards, workspace cards | Linear or no transition | 120 ms on `--ease` |

Kept as they are, each for a reason: tabs and settings tabs stay a 2 px rule under the label (design spec section 4, "Tabs"); the tile map's tiles keep their 4 px cells; the pager's current page stays the filled navy pill (K-452); the yellow new-activity mark stays as decided (decision 0447).

## Addendum: one line of controls (K-491, second report, 2026-12-04)

The owner then found the workspace Dashboard's header out of line: the client switch sat above the Legislature menu beside it, the two were different heights, and the label floated between them. They asked that every control row on the site share one height and one center, that headings and their notes share a baseline, and that every workspace and public page be checked at 1,280, 768 and 375 px.

1. **A switch on a line of controls has no margin of its own.** `.view-switch` keeps its 12 px under-margin where it stands above a chart, but inside a head's actions, a `.row`, a `.menu-form`, the makeup picker, the seat and record controls, or a section head it is 0. The 12 px had lifted the Dashboard's client switch 6 px above the Legislature menu.
2. **The segmented track is one control tall at touch widths too.** At 900 px and below each segment is 44 px (K-377), and the track's 3 px rim made the track 50 px beside 44 px menus and fields. The rim now sits inside the segments as a clear border, and the thumb draws its raised pill 3 px inside the chosen segment, so the track is 44 px and looks as before. The Markdown and Gantt toolbars' small switches keep their own size.
3. **A label beside a control has no bottom margin.** The stacked label's 6 px under-margin applied to `.label-inline` too and set it 3 px above the control's center (Executive orders' "Signed from" and "to").
4. **A heading with controls centers them on its line.** A section head that holds buttons, a menu, a switch or a form uses `align-items: center` (the Lobbying log's "Report for" with Export CSV and Print sat 5 to 8 px off). A head with only a note keeps the shared baseline. At 640 px and below a panel's note goes under its title, as decision 0518 set.
5. **The one-chamber placeholder** keeps a control's height (`--control-h`), not the old 36 px.
6. **Every position menu in a column is one width.** Each menu sizes itself to its longest label through a hidden sizer, but the sizer took its row's weight: 600 for a graded position, 400 for Monitor, so a Monitor row's menu was about 7 px narrower and the chevrons did not line up down the Position column. The sizer now measures every label at 600.

| Where | Before | After |
| --- | --- | --- |
| Workspace Dashboard header: client switch and Legislature menu | Switch 6 px high (its 12 px margin); 50 px beside 44 px at 768 px | One height (44 px), one center, at every width |
| Workspace list toolbar (view switch and sort menu), Bills and Hearings filters | Switch 50 px beside 44 px menus at 900 px and below | 44 px, one center |
| Executive orders date filters | Labels 3 px above the fields' center | Centered |
| Lobbying log "Report for" head | Buttons on the heading's baseline, 5 to 8 px off center | Centered on the heading |
| Workspace list Table view, Position column | Monitor and unset menus 244 px, graded ones 251 px | All 251 px, one right edge |
| Legislature switch on a one-chamber legislature | 36 px placeholder beside 44 px controls | 44 px |

How it was checked: a script measured every pair of side-by-side controls (buttons, switches, menus, fields, labels, pager pills) and every heading and its note on 20 workspace pages and 13 public pages, at 1,280, 768 and 375 px, before and after. Afterwards the only difference left is the header's Workspace and Sign in links, which are the quiet text button (design spec section 4, "Header"): they share the Search pill's center but not its height. A second pass checked that no block runs past the page's gutter. `test/k473-highlights-motion.test.ts` checks that every control row centers its controls, that control heights come from the tokens, the touch-width track, the switch margin, the inline label, the heading rules, and the position sizer's weight.

## Consequence

`apps/web/test/k473-highlights-motion.test.ts` checks every hover, selected and current shade's corners, that highlight rules use only tokens, that no row or cell is a slab, the row shade's geometry, the list of interactive controls and their transitions, the menu animations, the reduced-motion rule, the ghost's behavior, and that each list above uses `lib/glide.ts`. Four tests that pinned the old rules changed in their own commit: K-452 (Remove's color), K-330 (the sticky cell's focus rule), K-381 (the broke row's shorthand) and K-377 (the reduced-motion rule). A new control gets the motion by adding `transition: … 120ms var(--ease)` to its base rule; a new row list gets the slide with `useHoverGlide` or `useMarkedGlide` and a `::before` host rule.
