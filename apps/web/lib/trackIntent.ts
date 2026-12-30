// The way back that carries a reader's wish to track a bill through sign-in (K-919, decision 0820;
// K-940 adds the command search's Track link). Pure and tiny, so the lazy search dialog can use it
// without loading the Track button's menu code.

/** `back` with the reader's intent to track; a list row names its bill, so only that row answers. */
export function withTrackIntent(back: string, billId?: string): string {
  const [rest = "", hash] = back.split("#", 2);
  const [path, query] = rest.split("?", 2);
  const q = new URLSearchParams(query);
  q.set("intent", "track");
  if (billId) q.set("track", billId);
  return `${path}?${q}${hash === undefined ? "" : `#${hash}`}`;
}

/**
 * Where a Track link in the command search goes. In a workspace the reader is signed in, so it is
 * the workspace's bill page; elsewhere it is sign-in, which returns signed-in readers at once and
 * sends signed-out readers back to the bill page after sign-in. Either way the bill page answers
 * the intent by focusing its Track button: nothing is tracked by a link (a GET never writes).
 */
export function trackLinkHref(billPage: string, signedInWorkspace: boolean): string {
  const back = withTrackIntent(billPage);
  return signedInWorkspace ? back : `/sign-in?redirect_url=${encodeURIComponent(back)}`;
}
