// GET /rules/api/bill/[id] (K-941, decision 0842): the rule filings linked to one bill, for the
// public bill page's deferred Rules section. Public with the middleware's per-IP rate limit, one
// shared read, a 404 for an id that is not a UUID, and an empty list when no filing names the bill.
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import { loadRulesForBill } from "@/lib/data/rules";
import { isUuid } from "@/lib/data/rulesKinds";
import { sourcePhrase } from "@/lib/sources";

export const dynamic = "force-dynamic";

const NOT_FOUND = { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" };

export const GET = route.public(async function GET(
  _request: Request,
  context: { params: Promise<{ id: string }> },
) {
  const { id } = await context.params;
  if (!isUuid(id)) return new Response(JSON.stringify({ error: "not found" }), { status: 404, headers: NOT_FOUND });
  try {
    const data = await sharedRead(["rules-bill", id], (client) => loadRulesForBill(client, id));
    const source = `${sourcePhrase(data.reads.filings.adapter, data.reads.filings.asOf, data.timeZone)}${data.reads.filings.loadingOlder ? ". Still loading older filings" : ""}`;
    return Response.json({
      rows: data.rows,
      total: data.total,
      timeZone: data.timeZone,
      source,
    });
  } catch (error) {
    console.error("rules for bill failed", error);
    return new Response(JSON.stringify({ error: "Rules are not available right now." }), {
      status: 503,
      headers: NOT_FOUND,
    });
  }
});
