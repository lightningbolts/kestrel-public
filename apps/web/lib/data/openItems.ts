// K-949: what a workspace tracks. A bill is tracked while it is on at least one open list, so
// reads that answer "what does this workspace track" use these fragments and skip items on
// archived lists. Reads that protect data (removal impact, the last list that keeps positions,
// Undo, direct item edits) still read every item, archived or not.
/** `from ${OPEN_ITEMS}`: only items on a list whose archived_at is null. The item alias is `wi`. */
export const OPEN_ITEMS = `app.watchlist_items wi
  join app.watchlists open_list on open_list.id = wi.watchlist_id
   and open_list.workspace_id = wi.workspace_id and open_list.archived_at is null`;

/** Predicate for an existing `app.watchlist_items wi` alias: its list is not archived. */
export const OPEN_ITEM = `exists (select 1 from app.watchlists open_list
  where open_list.id = wi.watchlist_id and open_list.workspace_id = wi.workspace_id
    and open_list.archived_at is null)`;
