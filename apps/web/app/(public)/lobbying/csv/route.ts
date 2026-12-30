// GET /lobbying/csv (K-939, decision 0840): the list /lobbying shows, with the same filters, as a
// CSV file of at most LOBBY_CSV_CAP rows. Public, with the middleware's per-IP rate limit (AGENTS.md
// rule 17); it reads the rollup tables through one shared entry.
import * as route from "@/lib/route";
import { loadSpendersCsv } from "@/lib/data/lobbyingLoads";
import { periodParam, periodSlug, placeParam, spendersCsv, textParam } from "@/lib/data/lobbyingPublic";
import { siteUrl } from "@/lib/site";

export const dynamic = "force-dynamic";

export const GET = route.public(async function GET(request: Request) {
  const sp = new URL(request.url).searchParams;
  const place = placeParam(sp.get("j") ?? undefined);
  const f = {
    place,
    period: periodParam(place, sp.get("period") ?? undefined),
    q: textParam(sp.get("q") ?? undefined),
    issue: textParam(sp.get("issue") ?? undefined, 200),
    page: 1,
  };
  try {
    const data = await loadSpendersCsv(f);
    if (!data?.period) {
      return new Response("No lobbying reports are on file for this choice.\n", {
        status: 404,
        headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" },
      });
    }
    const name = `kestrel-lobbying-${place}-${periodSlug(place, data.period)}.csv`;
    return new Response(spendersCsv(place, data.period, data.rows, siteUrl(), data.amounts, data.namesBills), {
      headers: {
        "content-type": "text/csv; charset=utf-8",
        "content-disposition": `attachment; filename="${name}"`,
        "cache-control": "public, max-age=300",
      },
    });
  } catch (error) {
    console.error("lobbying csv failed", error);
    return new Response("The list is not available right now.\n", {
      status: 503,
      headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" },
    });
  }
});
