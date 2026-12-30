// Menu keys for Track this bill and Follow (decision 0046). A real item's key is a workspace slug
// (Follow) or "<slug>/<list id>" (Track). The item a first click makes uses NEW_KEY, which starts
// with "+", a character no slug may hold (SLUG in lib/data/newWorkspace.ts), so a workspace whose
// address is "new" is never mistaken for it. Pure, so client components can import it.

export const NEW_KEY = "+new";

export type FollowRoute =
  | { kind: "first" }
  | { kind: "follow"; slug: string }
  | { kind: "unfollow"; slug: string };

/** What a click on a Follow menu item does: `checked` is the item's state after the click. */
export function followRoute(key: string, checked: boolean): FollowRoute {
  if (key === NEW_KEY) return { kind: "first" };
  return checked ? { kind: "follow", slug: key } : { kind: "unfollow", slug: key };
}

export type TrackRoute =
  | { kind: "first"; slug: string | null }
  | { kind: "track"; slug: string; listId: string }
  | { kind: "untrack"; slug: string; listId: string };

/** The key of the Watchlist a click makes in a workspace with no list. */
export function newListKey(slug: string): string {
  return `${slug}/${NEW_KEY}`;
}

/** What a click on a Track menu item does: `checked` is the item's state after the click. */
export function trackRoute(key: string, checked: boolean): TrackRoute {
  if (key === NEW_KEY) return { kind: "first", slug: null };
  const cut = key.indexOf("/");
  const slug = key.slice(0, cut);
  const listId = key.slice(cut + 1);
  if (listId === NEW_KEY) return { kind: "first", slug };
  return checked ? { kind: "track", slug, listId } : { kind: "untrack", slug, listId };
}
