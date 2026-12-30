# 0817. Folder filters, bounded table reads, and bulk triage on a list

## Context

The product plan's T3, T4, and T11 found three gaps in the workspace folders.
The toolbar offered only View, Chamber, Sort by, and Density, and the table
read every tracked bill with its sponsor and last action before cutting a
page of 100 in JavaScript. The All tracked bills and list pages also read the
full member list for three Share circles and the sources of every tracked
bill for one source line. `app.watchlist_items.assignee_id` existed in the
schema, but nothing wrote it, so nobody could say who owns a bill. And every
change happened one row at a time.

The spec says the table shows 100 rows a page, a pager link keeps every
filter, every page works without scripts, and a removal from a bill's last
list must name the positions it deletes (decision 0813). It does not name
the filters, an owner, or a bulk action.

## Decision

- **Filters in the address, applied in SQL.** A folder takes `q` (words in
  the title, or a bill number with or without its spaces and periods, so
  "hb2" finds HB 2), `pos` (Support, Oppose, Conditional; Neutral, concerns,
  monitor; or No position set, for the position the row's holder has),
  `assignee` (`me`, `unassigned`, or a member's id), `review=due`, and
  `client`. `folderQuery` drops anything malformed, and `lib/data/bills.ts`
  passes every value as a parameter. LIKE wildcards in Find are literal. The
  filters run before the page, so the count, the pager, and every page show
  only matching bills. All tracked bills keeps, for each bill, the first item
  the filters match, so "My bills" shows the owner it matched.
- **The filter row** is one GET form under the view switch: Find, then
  Position, Owner, Review, and Client menus (Owner is hidden for client
  guests, and Client appears only when the workspace has clients). A choice
  submits at once with scripts on; without scripts, Find submits the form.
  The view switch, the Chamber and Sort menus, the density links, the pager,
  Clear filters, and the list's removal return all keep the filters.
  Activity filters by client and chamber, but it still lists every bill's
  actions for the other filters, and a note says that Find, Position, Owner,
  and Review apply to Table, Board, and Timeline. Mark all as seen without
  scripts returns through `folderReturn`'s allowlist, which this task does not
  own, so it keeps only the view and the menus there. A client's page has the
  same row without the Client menu: its client is fixed, and a `client` value
  in its address is dropped.
- **Bounded reads.** The Table view reads one page in SQL (`billPage`): one
  statement filters and orders light keys (the order is `latest`, `number` by
  type and base number, or `stage` as the stage bar fills it, then number),
  counts them, and returns at most 100 item ids. A second statement reads
  full rows for only those ids. A page past the end shows the last page. The
  head, chamber menu, add-bills legislature, and new-since count come from
  one light statement (`folderFacets`). Board and Timeline still read every
  filtered row, because they draw every bill. Sources are read only for the
  bills on screen, and the Share circles and Owner menus come from one
  bounded member read (`teammates`, 200 rows at most). Reads on the page's
  one transaction still run in turn, never with `Promise.all`.
- **Owners.** An owner is a current member whose role can edit (owner, admin,
  or editor). Viewers and client guests cannot own a bill. The table shows an
  Owner column when any row on the page has an owner, as it shows Client.
- **Bulk triage on a list only.** Rows get checkboxes only on a list's Table
  view, for editors, because a checkbox names a list item. A deduplicated row
  on All tracked bills or a client page does not name one item. The head's box
  ticks every row on the page, and Shift-click ticks a range. Only a script
  can do that, so the head's box appears once the page has hydrated. The bar
  offers
  Assign owner, Set position, Add to list, Mark selected as seen, and Remove
  from list. With scripts it floats at the foot of the window while a bill is
  ticked. Without scripts it sits under the table, and each button posts the
  form.
- **One transaction, all or nothing.** The action locks the ticked items and
  checks that every one is on this open list in this workspace. A stray id
  (another workspace's, another list's, or made up) refuses the whole
  selection. It also checks the editor's role, the owner, and the holder,
  which must be named when the workspace has clients and must be one of its
  own current clients. It checks the destination list and the Free plan's
  bill limit. Any refusal throws, so nothing is written. Up to 100 items
  (one page) go at once.
- **One lock order.** Before it reads the selection, the action locks every
  item on the selected bills, on all of the workspace's lists, in id order in
  one statement. Setting one position and removing one item lock a bill's
  items in the same order. Two editors who act on one bill from different
  lists therefore wait in turn instead of deadlocking, and Set position reads
  the reason, tags, and notes only after an earlier edit has committed.
- **Add to list names the holder.** Two clients can have lists with the same
  name, and a client's guests read its lists. When any list in the menu is a
  client's, each entry says who it is for ("Priority bills, for Acme Health").
- **Set position** keeps each position's reason, tags, and notes, and keeps
  its condition and draft link while the grade stays conditional, as the
  inline menu does.
- **Remove** follows decision 0813 for a selection. With scripts, the bar
  asks in place and reads how many of the bills are on their last list and
  how many positions that deletes, then sends the count. Without scripts,
  the first Remove lands on the list's own confirm step (`?remove=`). That
  step names the bills and the count, needs a ticked box, and sends the
  count. The server counts again under its locks and removes nothing unless
  the count matches exactly.
- **Live notices** go after the commit, one per audience that can read the
  change. Item changes go to the items' list client, a position goes to its
  holder, a copy goes to the destination list's client, and seen marks go to
  the acting user. Each notice holds at most `MAX_IDS` ids, with the list id
  first on a removal or copy.

## Consequence

The table's cost no longer grows with the number of tracked bills, and a
filter never shows a page that only looks short. Team leads can see and
filter by who owns a bill. Bulk actions can touch up to one page of items at
a time, and only on lists. A later task can add saved views, bulk actions on
a client page, and filters for Activity and for Mark all as seen without
scripts once `lib/data/activity.ts` and `lib/paging.ts` take them.
