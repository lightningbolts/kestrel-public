// GET /dashboards/weeks (K-475, decision 0527): every legislature's bills and actions by week for
// the last two years, as counts, for the national map's time slider, which adds up the weeks between
// its handles in the browser. Public, like the dashboards; the middleware's per-IP public rate limit
// applies (AGENTS.md rule 17). It reads the precomputed weekly rows only (rule 25), through the
// shared cache.
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import { weekSeries } from "@/lib/data/dashboardWeeks";
import { readBillType } from "@/lib/map/billTypes";

export const dynamic = "force-dynamic";

// The same for every reader and recounted at most daily, so a browser may keep it a few minutes.
const HEADERS = { "cache-control": "public, max-age=300" };

export const GET = route.public(async function GET(request: Request) {
  try {
    const type = readBillType(new URL(request.url).searchParams.get("type") ?? undefined);
    const data = await sharedRead(["map-weeks", type], (client) => weekSeries(client, type));
    return Response.json(data, { headers: HEADERS });
  } catch (error) {
    console.error("map weeks failed", error);
    return Response.json({ error: "The weekly counts are not loading right now." }, { status: 503, headers: { "cache-control": "no-store" } });
  }
});
