// POST /api/address-suggestions with {q, state} (decision 0133): suggestions for the address box as
// the reader types. Public, so the finder works signed out; the middleware's per-IP public rate
// limit applies (AGENTS.md rule 17). The line goes from our server to Photon with the Kestrel
// User-Agent, never from the browser, and is not stored or logged. The line travels in the body, not the
// URL, so it never reaches a URL log or the browser's history or cache. Photon's answer is kept
// in the Cloudflare cache under a SHA-256 of the Photon request, so the work here is one cache read or one fetch
// and a small JSON parse (rule 24).
import * as route from "@/lib/route";
import { MIN_SUGGEST, normalizeLine, suggestAddresses, type AddressSuggestion } from "@/lib/address-suggest";
import { isStateCode } from "@/lib/fips";

export const dynamic = "force-dynamic";

export type SuggestResponse = { suggestions: AddressSuggestion[] };

// The answer holds what the reader typed: no cache outside our own hashed server-side one.
const HEADERS = { "cache-control": "no-store" };

async function readBody(request: Request): Promise<{ q: string; state: string }> {
  try {
    const body = (await request.json()) as { q?: unknown; state?: unknown };
    return {
      q: typeof body?.q === "string" ? body.q : "",
      state: typeof body?.state === "string" ? body.state : "",
    };
  } catch {
    return { q: "", state: "" };
  }
}

export const POST = route.public(async function POST(request: Request) {
  const body = await readBody(request);
  const q = normalizeLine(body.q);
  const raw = body.state.toLowerCase();
  const stateAbbr = isStateCode(raw) ? raw : null;
  if (q.length < MIN_SUGGEST) return Response.json({ suggestions: [] } satisfies SuggestResponse, { headers: HEADERS });
  try {
    const suggestions = await suggestAddresses(q, { stateAbbr });
    return Response.json({ suggestions } satisfies SuggestResponse, { headers: HEADERS });
  } catch {
    // No suggestions is not an error to the reader: the box still submits to the Census lookup.
    // The error names no line, so nothing of the address reaches the log.
    console.error("address suggestions unavailable");
    return Response.json({ suggestions: [] } satisfies SuggestResponse, { headers: HEADERS });
  }
});
