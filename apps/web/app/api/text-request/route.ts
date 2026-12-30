// POST /api/text-request with {versionId} (decision 0221): the bill text page asks for a version's
// text when it has none yet, then asks again every 20 seconds until it is ready. With {fromId,
// toId} instead it asks for the comparison of two versions the reader picked with "Compare with". Public, because a
// signed-out reader opens bill pages too; the middleware's per-IP public rate limit applies
// (AGENTS.md rule 17). The work is one primary-key read and at most one deduplicated job insert,
// well under the Workers CPU limit (rule 24). The worker fetches the text, never this route.
//
// When the text is stored but the shared cache still lists the version without it, the route drops
// that bill's cache entries, so the reload that follows shows the text instead of waiting out the
// cache's five minutes. It drops them only then: once the cache has the text, a repeat does nothing.
import { revalidateTag } from "next/cache";
import * as route from "@/lib/route";
import { asUser } from "@/lib/db";
import { billTag } from "@/lib/cache";
import { loadBillText, loadBillVersions } from "@/lib/data/pageLoads";
import { requestDiffPair, requestText, type TextState } from "@/lib/data/textRequests";

export const dynamic = "force-dynamic";

export type TextRequestResponse = { state: TextState };

const HEADERS = { "cache-control": "no-store" };

type Ask = { versionId: string; fromId: string; toId: string };

async function askOf(request: Request): Promise<Ask> {
  const text = (v: unknown) => (typeof v === "string" ? v : "");
  try {
    const body = (await request.json()) as Record<string, unknown>;
    return { versionId: text(body?.versionId), fromId: text(body?.fromId), toId: text(body?.toId) };
  } catch {
    return { versionId: "", fromId: "", toId: "" };
  }
}

export const POST = route.public(async function POST(request: Request) {
  const ask = await askOf(request);
  try {
    if (ask.fromId || ask.toId) {
      const { state, billId } = await asUser(null, (_db, client) => requestDiffPair(client, ask.fromId, ask.toId));
      if (state === "ready" && billId) {
        const cached = await loadBillText(billId, ask.toId, ask.fromId, ask.toId);
        if (!cached.diff) revalidateTag(billTag(billId));
      }
      return Response.json({ state } satisfies TextRequestResponse, { headers: HEADERS });
    }
    const versionId = ask.versionId;
    const { state, billId } = await asUser(null, (_db, client) => requestText(client, versionId));
    if (state === "ready" && billId) {
      const cached = await loadBillVersions(billId);
      if (cached.versions.some((v) => v.id === versionId && !v.hasText)) revalidateTag(billTag(billId));
    }
    return Response.json({ state } satisfies TextRequestResponse, { headers: HEADERS });
  } catch (error) {
    console.error("text request not recorded", error);
    return Response.json({ state: "unavailable" } satisfies TextRequestResponse, { status: 503, headers: HEADERS });
  }
});
