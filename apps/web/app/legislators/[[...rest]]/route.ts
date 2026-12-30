// /legislators and anything under it: a permanent redirect (308) to the same path under /people,
// with the query string kept (decision 0055). The directory moved to /people so the name also
// fits city councils and county boards. Public, like the page it points to, and under the public
// IP rate limit that middleware applies.
import * as route from "@/lib/route";
import { peoplePath, permanentRedirect } from "@/lib/redirects";

export const dynamic = "force-dynamic";

export const GET = route.public(async function GET(request: Request) {
  return permanentRedirect(peoplePath(new URL(request.url)));
});
