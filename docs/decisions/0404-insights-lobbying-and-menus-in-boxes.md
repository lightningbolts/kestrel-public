# 0404 Workspace insights and lobbying tidied, and menus that fit inside a table box

- Date: 2026-12-01
- Task: K-332

## Context

The second Neon website review (2026-12-01), checked against main at 59bbe3dd plus PR 431, found on the workspace dashboard (`/w/[ws]/insights`) and the lobbying log:

- The Client filter and the trend's position-side filter were plain links whose `aria-current` no CSS styles, so the chosen one did not look chosen, and the trend filter touched its chart (L-P9a, L-N3d).
- Sibling table boxes touched in the votes, sponsors, cutoffs, this-week, and fiscal panels (L-N3a). Two tables used a visible `<caption>` as a heading, which the browser centres over the table (L-N3b). The district table had a hand-made pager and no space above it (L-N3c).
- Stale bills showed the stage as text and long titles in full; the votes panel said "1 bills in all"; an empty sponsor cell was a hyphen where the other tables use an em dash (L-N6c, T-P13, T-N8d, T-N9e).
- Viewers and client guests were told to "Add bills to a list", which their role cannot do (U-S10a).
- The lobbying page's sections used `mt-4`/`mt-5` instead of the section spacing, its row buttons were full size, and its source lines were notes (L-P10b).
- In a list with one or two bills, the position menu opened down inside the `.box.scroll-x` around the table, and the box cut it off (L-P3). `placeMenu` measured only the window.

## Decision

1. **Filters are `Segmented` inside `.view-switch`.** The Client filter (with "All clients" as the empty value) and the trend's position side use the shared segmented control, which marks the chosen link with `aria-current="page"` and the `.seg` styles, and `.view-switch` puts space under it.
2. **Spacing uses the existing classes.** The votes, sponsors, and fiscal boxes sit in a `.stack`. The "Likely dead" line and each day of This week are now an `h3` above their box (the panel's `.panel h3` margins space them), and each table keeps its accessible name through `aria-labelledby`. The district map switch is in a `.view-switch`, the table box has `mt-4`, and the pager is the shared `<Pager>` (its "Previous page" and "Next page" labels, keeping the scroll position).
3. **Stale bills** show the stage as a `StageBar`, and bill titles in the stale, votes, and likely-dead tables use `clamp-3` with the full title in `title=`. The votes line pluralizes "bill", and the empty sponsor cell is an em dash.
4. **The edit hint shows only to members who can edit** (`ws.canEdit`). Viewers and guests see "No tracked bills yet." alone.
5. **Lobbying page.** Each section is `className="section"`, the "Add to log" and "Remove" row buttons are `btn small`, and the three "From ... as of" lines use `.source`. The expense labels "Entertainment Expenses" and "Indirect/Grassroots Lobbying" stay as they are: decision 0247 records them as the PDC L-2's own section names, and the CSV export uses the form's field names.
6. **A menu fits in its clipping box.** `placeMenu` now walks up from an absolutely placed menu to every ancestor whose overflow is not `visible` (below the body) and intersects their boxes with the window. `menuPlacement` then picks the side with room inside that band and caps the height to it. In the window the 120 px floor stays. Inside a box, the floor is the box's own room, but never under 40 px (about one option), so the list scrolls and every option stays reachable. A menu in the flow (the static pick menu inside `.scroll-x`) is not measured, because it grows its box instead of being cut off.

## Consequence

- In a one-row table the position menu opens up or down inside the box, but it may be only one or two options tall and scroll. Drawing the menu outside the box (a portal or `position: fixed`) would show it whole. That is a larger change to every menu, and the K-332 PR lists it as a follow-up.
- `MenuSelect`, `MultiMenuSelect`, and `PickButton` share `placeMenu`, so their menus inside a table box get the same treatment.
