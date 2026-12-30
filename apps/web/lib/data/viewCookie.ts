// The reader's current workspace for bill view history (K-159, decision 0155). middleware.ts sets
// the cookie on each workspace page; the public bill page reads it. Kept apart from views.ts so
// the middleware bundle never pulls in the database client.

/** The cookie that names the workspace the reader was in last, set by middleware.ts. */
export const CURRENT_WORKSPACE_COOKIE = "kestrel_ws";

/** The workspace slug in a /w/<slug>/... path, or null. */
export function workspaceSlugOf(pathname: string): string | null {
  const m = /^\/w\/([A-Za-z0-9][A-Za-z0-9-]{0,99})(?:\/|$)/.exec(pathname);
  return m ? m[1]! : null;
}
