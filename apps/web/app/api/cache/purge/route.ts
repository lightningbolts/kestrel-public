// POST /api/cache/purge (decision 0036). Public, because the dispatcher on the worker server cannot
// sign in: every request must carry a current Kestrel-Signature for CACHE_PURGE_SECRET, or it gets
// a 401 and purges nothing. The public IP rate limit still applies. It only drops shared cache
// entries early (lib/cache.ts), so the worst a valid request can do is cost a few extra reads.
import { revalidateTag } from "next/cache";
import * as route from "@/lib/route";
import { purgeSecret, purgeTags, readPurgeRequest, tagsForEvents } from "@/lib/cache-purge";
import { withPublic } from "@/lib/data/public";

export const dynamic = "force-dynamic";

export const POST = route.public(async function POST(request: Request) {
  const secret = purgeSecret();
  if (!secret) return Response.json({ error: "Cache purge is not configured." }, { status: 503 });
  const body = await request.text();
  const events = await readPurgeRequest(request.headers.get("kestrel-signature"), body, secret);
  if (!events) return Response.json({ error: "Bad or missing signature." }, { status: 401 });
  const tags = await withPublic((client) => tagsForEvents(client, events));
  const extra = purgeTags(body);
  for (const tag of tags) revalidateTag(tag);
  for (const tag of extra) revalidateTag(tag);
  return Response.json({ events: events.length, tags: tags.length + extra.length });
});
