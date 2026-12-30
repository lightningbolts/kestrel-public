// Old public addresses that moved, answered with a permanent redirect (308) so links, bookmarks,
// and search engines follow them to the new page with the query string kept.

/**
 * The /people address for a /legislators one (decision 0055): "/legislators/x?y" becomes
 * "/people/x?y". Relative, so the Location holds behind any host or proxy.
 */
export function peoplePath(url: URL): string {
  const rest = url.pathname.replace(/^\/legislators(?=\/|$)/, "").replace(/\/+$/, "");
  return `/people${rest}${url.search}`;
}

/** A 308 to `location`: permanent, and a browser repeats the same method and body. */
export function permanentRedirect(location: string): Response {
  return new Response(null, { status: 308, headers: { location } });
}
