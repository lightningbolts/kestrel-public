// GET /api/bills/[id]/graph (K-576, decision 0612): returns one ring of connected bills for
// expanding a node in the public bill connections graph. Public with the middleware's per-IP rate
// limit (AGENTS.md rule 17); reads precomputed core tables only through withPublic.
import * as route from "@/lib/route";
import { loadBillGraph } from "@/lib/data/pageLoads";

export const dynamic = "force-dynamic";

const UUID = /^[0-9a-f-]{36}$/i;
const HEADERS = { "cache-control": "public, max-age=60, s-maxage=300, stale-while-revalidate=3600" };

export const GET = route.public(async function GET(
  _request: Request,
  context: { params: Promise<{ id: string }> },
) {
  const { id } = await context.params;
  if (!UUID.test(id)) {
    return Response.json({ error: "Invalid bill id." }, { status: 400, headers: { "cache-control": "no-store" } });
  }
  try {
    const data = await loadBillGraph(id);
    if (!data) {
      return Response.json({ error: "Bill not found." }, { status: 404, headers: { "cache-control": "no-store" } });
    }
    return Response.json(data, { headers: HEADERS });
  } catch (error) {
    console.error("bill graph failed", error);
    return Response.json(
      { error: "Bill connections are not available right now." },
      { status: 503, headers: { "cache-control": "no-store" } },
    );
  }
});
