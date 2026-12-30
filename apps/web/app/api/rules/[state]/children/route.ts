// GET /api/rules/<state>/children?cite=... or ?cites=a,b (K-1233, decision 1001): the direct children
// of one part of a rule code, or of up to 150 at once, for the rule web's click-to-expand. Public, like
// the rule pages it serves; the middleware's per-IP public rate limit applies (AGENTS.md rule 17).
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import type { WebChildren, WebChildrenBatch } from "@/app/api/statutes/[state]/children/route";
import { ruleChildren, ruleChildrenBatch, ruleCodeOf } from "@/lib/data/ruleViews";
import { webNode, type WebNode } from "@/lib/statutes/views";

export const dynamic = "force-dynamic";

/** The longest cite the route reads; real cites are far shorter. */
const MAX_CITE = 200;
const MAX_BATCH_CITES = 150;

const HEADERS = { "cache-control": "public, max-age=300, s-maxage=3600" };
const NO_STORE = { "cache-control": "no-store" };
const unknown = () => Response.json({ error: "Unknown code or part." }, { status: 404, headers: NO_STORE });

export const GET = route.public(async function GET(request: Request, ctx: { params: Promise<{ state: string }> }) {
  const state = (await ctx.params).state.toLowerCase();
  if (!/^[a-z]{2}$/.test(state)) return unknown();
  const query = new URL(request.url).searchParams;
  const many = query.get("cites");
  const cites = [...new Set((many === null ? [query.get("cite") ?? ""] : many.split(",")).map((c) => c.trim()))]
    .filter((c) => c.length > 0 && c.length <= MAX_CITE)
    .slice(0, MAX_BATCH_CITES)
    .sort();
  if (many === null && cites.length === 0) return unknown();
  try {
    const data = await sharedRead(["rule-web-kids", state, many === null ? "one" : "many", cites.join("|")], async (client) => {
      const code = await ruleCodeOf(client, state);
      if (!code) return null;
      if (many === null) {
        const kids = await ruleChildren(client, code, cites[0]!);
        return { nodes: kids.map((kid) => webNode(state, kid, "rules")), edges: [] } satisfies WebChildren;
      }
      const byParent: Record<string, WebNode[]> = Object.fromEntries(cites.map((c) => [c, []]));
      for (const kid of await ruleChildrenBatch(client, code, cites)) {
        if (kid.parentCite) (byParent[kid.parentCite] ??= []).push(webNode(state, kid, "rules"));
      }
      return { byParent } satisfies WebChildrenBatch;
    });
    return data ? Response.json(data, { headers: HEADERS }) : unknown();
  } catch (error) {
    console.error("rule children failed", error);
    return Response.json({ error: "The code is not loading right now." }, { status: 503, headers: NO_STORE });
  }
});
