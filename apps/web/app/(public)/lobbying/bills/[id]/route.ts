// GET /lobbying/bills/[id] (K-939, decision 0840): the organizations whose lobbying reports name a
// bill, as JSON, for the bill pages' Lobbying section. The section asks for it after the page has
// loaded, so the first visit to a bill waits on no extra lookup (decision 0836). Public, with the
// middleware's per-IP rate limit (AGENTS.md rule 17). ?page= picks the page (K-976): 25 organizations
// each, one shared entry of the rollup tables per page, and a page past the end is the last one, which
// no public cache keeps under the made-up address. ?event= is a reader who came from an alert: the rows
// are read now, and no cache keeps them (K-1041).
import { nameCase } from "@/lib/nameCase";
import * as route from "@/lib/route";
import { freshBillLobbying, loadBillLobbying } from "@/lib/data/lobbyingLoads";
import { isUuid } from "@/lib/data/lobbyingPublic";

export const dynamic = "force-dynamic";

const HEADERS = { "cache-control": "public, max-age=60, s-maxage=300, stale-while-revalidate=3600" };
const NONE = { "cache-control": "no-store" };

export const GET = route.public(async function GET(request: Request, context: { params: Promise<{ id: string }> }) {
  const { id } = await context.params;
  if (!isUuid(id)) return Response.json({ error: "Invalid bill id." }, { status: 400, headers: NONE });
  const query = new URL(request.url).searchParams;
  const page = query.get("page") ?? "1";
  const alerted = /^[0-9]{1,18}$/.test(query.get("event") ?? "");
  if (!/^[1-9][0-9]{0,5}$/.test(page)) return Response.json({ error: "Invalid page number." }, { status: 400, headers: NONE });
  try {
    const data = await (alerted ? freshBillLobbying : loadBillLobbying)(id.toLowerCase(), Number(page));
    if (!data) return Response.json({ error: "Bill not found." }, { status: 404, headers: NONE });
    // The names as the page shows them (K-1049): made here, so the word lists stay out of the browser.
    const orgs = data.orgs.map((o) => ({ ...o, name: nameCase(o.name), filings: o.filings.map((f) => ({ ...f, filer: nameCase(f.filer) })) }));
    const registrations = data.registrations?.map((r) => ({ ...r, name: nameCase(r.name), filings: r.filings.map((f) => ({ ...f, filer: nameCase(f.filer) })) }));
    return Response.json({ ...data, orgs, registrations }, { headers: !alerted && data.place && data.page === Number(page) ? HEADERS : NONE });
  } catch (error) {
    console.error("bill lobbying failed", error);
    return Response.json({ error: "Lobbying reports are not available right now." }, { status: 503, headers: NONE });
  }
});
