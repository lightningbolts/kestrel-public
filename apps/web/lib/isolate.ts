// Tells a new Worker copy's first request from the ones after it (K-937, decision 0838). A page
// answer carries `Server-Timing: isolate;desc="first";dur=<age in ms>` so a slow first load can be
// told apart from a slow database or cache read in the browser's network panel, or in a script
// that reads the header. It names no visitor, route, or data.
//
// Nothing here reads the network, sets a timer, or draws a random number at the top level, because
// Workers refuse all three while the script starts (test/k937-startup.test.ts).

/**
 * When this copy of the Worker started. At the top level workerd's clock reads 0 (seen in
 * `wrangler dev`, 2026-12-22), so then the age counts from the copy's first request instead.
 */
let bornAt = Date.now();
const CLOCK_SET = 1e12; // any real time in milliseconds since 1970 is past this
let requests = 0;

export type IsolateTiming = { first: boolean; ageMs: number };

/** Counts one request and says whether it is the first this copy has handled, and how old the copy is. */
export function noteRequest(now: number = Date.now()): IsolateTiming {
  requests += 1;
  if (requests === 1 && bornAt < CLOCK_SET) bornAt = now;
  return { first: requests === 1, ageMs: Math.max(0, Math.round(now - bornAt)) };
}

/** The header value for one timing. */
export function serverTimingValue(t: IsolateTiming): string {
  return `isolate;desc="${t.first ? "first" : "warm"}";dur=${t.ageMs}`;
}

/**
 * The response with the isolate's Server-Timing entry, for page documents only. It is added after
 * the edge cache has stored its copy and after it has answered from it, so a stored page never
 * keeps an old value. The copy is `private, no-store` for browsers, so none keeps one either.
 */
export function withIsolateTiming(res: Response, t: IsolateTiming): Response {
  if (!(res.headers.get("content-type") ?? "").startsWith("text/html")) return res;
  const out = new Response(res.body, res);
  // Entries are split at commas outside quotes: a description may hold a comma of its own.
  const kept = ((res.headers.get("server-timing") ?? "").match(/(?:[^,"]|"(?:\\.|[^"\\])*")+/g) ?? [])
    .map((s) => s.trim())
    .filter((s) => s && !s.startsWith("isolate;") && s !== "isolate");
  out.headers.set("server-timing", [...kept, serverTimingValue(t)].join(", "));
  return out;
}
