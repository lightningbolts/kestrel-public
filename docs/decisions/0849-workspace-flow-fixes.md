# 0849 Make workspace refusals, alerts, printing, and lists work as they should

## Context

K-949 fixes the defects in the two browser checks of 2026-12-22 (`K-949-report.md` and
`K-949-report2.md`) and adds rename, archive, undo, and put-back for lists. The spec covers the
workspace views, the Free plan's one list, and the audit log, but it leaves several details open:
how a refused Track card sits beside the bill title, where an archived list is shown, how Undo
returns it, how a conflict line stays on screen, and how the workspace tables print.

## Decision

1. **A refused Track card takes its own row below the bill header.** On the public and workspace
   bill pages the card moves into its own full-width slot between the header and the stage track,
   so the title keeps its full width, the actions column keeps its own width, and the card covers
   neither the title nor the stage track nor the section below it; at phone width it is the same
   full-width row. It keeps naming what was refused ("Tracking HB 1003 needs more room than the
   Free plan's 25 bills.") and stays until the next Track choice; the toast is still 2.2 seconds.
   The upgrade offer's action stays inside its card, and the tree's form rules stop at the card.
   A typed list name is put back after the form action resets the fields.
2. **List actions live in the workspace data layer and server actions.** `renameList`,
   `archiveList`, and `restoreList` run inside `inWorkspace` with the workspace filter and
   row-level security, check that the reader can edit (owners, admins, and editors), and write
   `list.renamed`, `list.archived`, and `list.restored` to the audit log with before/after. Names
   trim and are 1 to 120 characters, the same checks as New list. Archiving sets `archived_at =
   now()` and deletes nothing, so items, positions, views, and history are untouched. Restoring
   clears `archived_at` and takes a place in the Free plan's one-list count under the same list
   lock as New list, and its bills count against the Free plan's 25-bill limit; past either limit
   it is refused with the same `LimitReached` message and the same Advocate card, changing
   nothing. Rename and archive are shown only to editors on the list's own page, and
   Put back only to editors in one plain archived-lists group in the folder tree; viewers and
   client guests see neither and the server refuses them.
3. **Archive offers Undo through a list token.** The archive toast's Undo sends the workspace and
   the list id with a new `"list"` Undo kind and calls `restoreListAction`; it does not read the
   audit log. In place, archiving moves to the workspace home. Without scripts the archive and
   restore actions redirect with `?done=` or `?error=`.
4. **A conflict line stays until dismissed.** `conflictMessage` takes an optional next action.
   Save-position keeps "save again to replace it" (the form's stamp moves to the other member's,
   so saving again works). Mark reviewed offers Reload alone; its form hides after the refusal and
   the line stays with Close. A refused Mark reviewed does not revalidate the page away; the
   page's stale data reloads with the Reload link.
5. **The alert panel is portaled to the document body.** It is fixed under the bell at a wide
   width and a full-screen dialog at 640 px and below, above the top bar and every header
   control, so Mark all read and Close are tappable at 320, 375, 768, and 1440 px.
6. **New actions respect seen marks everywhere.** The pick-up cards and Recently viewed compute
   their new-event count against the later of the bill's last view and the user's seen marks for
   the bill, the workspace, any list holding it, or any client holding it, as the folder views
   already did. Mark all as seen therefore clears the cards too.
7. **Printing.** A workspace bill table prints with its positions as plain text beside the
   editor's menu (the menu itself is hidden), auto column widths that fit the page, and no filter
   row, saved views, bulk bar, or list settings. A report viewer prints every canvas page at the
   paper width with its toolbar hidden. The Reports list's save form is not printed.
8. **Layout fixes.** The bill title clamp gets 1.16 line height and bottom padding so descenders
   are not clipped. Board card owner names wrap inside the card and the card clips. On a phone the
   activity feed's columns stop carrying their wide-screen widths, so the title takes the row.
   The bulk bar at 640 px and below is one compact horizontally scrolling row placed under the
   table instead of floating over the selected row.
9. **A bill is tracked while it is on at least one open list.** Every web read that answers
   "what does this workspace track" reads `app.watchlist_items` through one shared SQL fragment
   (`apps/web/lib/data/openItems.ts`) that joins `app.watchlists` with `archived_at is null`:
   folder and client counts, bill rows, facets, activity, dashboard bills, the Track menu, the
   bill page's tracked state and list names, alerts, the calendar feed, briefing, exports and a
   client guest's views. Reads that protect data (`dropUntrackedPositionsFor`, removal impact,
   bulk removal, Undo) still read every item, archived or not, so removing the last open item
   never deletes positions while an archived list still holds the bill and putting the list back
   brings everything back. `checkBillLimit` counts only bills on open lists, and tracking a bill
   whose only item is on an archived list puts it on an open list.

## Consequence

- Lists are never deleted by these controls; archiving is reversible and leaves all bills,
  positions, and history in place.
- The archived-lists group in the folder tree is the one place to put a list back, and the
  Free plan's limit applies to a put-back.
- The existing auth sweep, workspace isolation, guest boundary, and pooled RLS tests are
  unchanged; the new actions are covered by `test/k949-lists.test.ts` and the layouts by
  `test/k949-browser.test.tsx` and the other `k949-*` files.
