// /bills/<state>, an address readers guess (K-337, decision 0409): a permanent redirect (308) to
// the bill list filtered to that legislature, /bills?state=<state>. A known two-letter code only
// (a state, D.C., Puerto Rico, or "us" for Congress); anything else is a 404 with no database
// read. Public, like the list it points to, and under the public IP rate limit.
import * as route from "@/lib/route";
import { isStateCode } from "@/lib/fips";
import { permanentRedirect } from "@/lib/redirects";

export const dynamic = "force-dynamic";

export const GET = route.public(async function GET(_request: Request, { params }: { params: Promise<{ state: string }> }) {
  const state = (await params).state.toLowerCase();
  if (state !== "us" && !isStateCode(state)) return new Response("Not found", { status: 404 });
  return permanentRedirect(`/bills?state=${state}`);
});
