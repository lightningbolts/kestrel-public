// The district finder moved to /reps (audit 2026-12-06, finding 17): the address form, the lookup,
// and its explanation all live there. This address stays for old links, with a permanent redirect
// (308) that keeps the query (a search's ?address= or a filter) so a bookmarked lookup still lands.
// Public, under the public IP rate limit, and with no database read.
import * as route from "@/lib/route";
import { permanentRedirect } from "@/lib/redirects";

export const dynamic = "force-dynamic";

export const GET = route.public(async function GET(request: Request) {
  return permanentRedirect(`/reps${new URL(request.url).search}`);
});
