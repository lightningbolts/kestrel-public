// A view that changes on the client (the dashboards map's mode, the seat chart's color) writes its
// choice into the address with history.replaceState, so the address stays a working link and no
// request goes to the server. Next.js keeps useSearchParams in step with replaceState, so a link
// elsewhere on the page that carries the same choice reads it from the address here instead of
// the value the server rendered. docs/decisions/0126-map-modes-on-the-client.md

/** `href` with each of `keys` taken from the live address: set when the address has it, dropped
 * when it does not. With no live address (rendering outside the router), `href` is unchanged. */
export function withLive(href: string, live: URLSearchParams | { get(k: string): string | null } | null, keys: readonly string[]): string {
  if (!live || keys.length === 0) return href;
  const hashAt = href.indexOf("#");
  const hash = hashAt >= 0 ? href.slice(hashAt) : "";
  const rest = hashAt >= 0 ? href.slice(0, hashAt) : href;
  const qAt = rest.indexOf("?");
  const path = qAt >= 0 ? rest.slice(0, qAt) : rest;
  const q = new URLSearchParams(qAt >= 0 ? rest.slice(qAt + 1) : "");
  for (const k of keys) {
    const v = live.get(k);
    if (v) q.set(k, v);
    else q.delete(k);
  }
  const s = q.toString();
  return `${path}${s ? `?${s}` : ""}${hash}`;
}

/** Writes `changes` into the current address in place: a value sets its key, null drops it. The
 * page does not reload, scroll, or ask the server for anything. */
export function replaceQuery(changes: Record<string, string | null>): void {
  const url = new URL(window.location.href);
  for (const [k, v] of Object.entries(changes)) {
    if (v) url.searchParams.set(k, v);
    else url.searchParams.delete(k);
  }
  // No state object: Next.js skips its router sync for a call that passes its own history state,
  // and the sync is what moves useSearchParams (and so every QueryLink) to the new address.
  if (url.href !== window.location.href) window.history.replaceState(null, "", url);
}
