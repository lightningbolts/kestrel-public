// GET /api/statutes/<state>/children?cite=...&session=... (K-616, decision 0642): the direct
// children of one part of a code, with the cross-references between them, for the law web's
// click-to-expand. Public, like the law pages it serves; the middleware's per-IP public rate limit
// applies (AGENTS.md rule 17). It reads core only, through the shared cache.
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import {
  codeFor,
  statuteChildren,
  statuteChildrenBatch,
  statuteNode,
  statuteReferenceEdges,
  statuteSessions,
  type ReferenceEdge,
} from "@/lib/data/statutes";
import { loadCodes } from "@/lib/data/statuteCodes";
import {
  pickStatuteSession,
  webNode,
  type WebNode,
} from "@/lib/statutes/views";

export const dynamic = "force-dynamic";

/** The longest cite the route reads; real cites are far shorter. */
const MAX_CITE = 200;
/** Maximum parent cites fetched in one bulk Expand-all request (K-633). */
const MAX_BATCH_CITES = 150;
/** The most cross-references returned with one part's children. */
const EDGE_LIMIT = 300;

export type WebChildren = { nodes: WebNode[]; edges: ReferenceEdge[] };
export type WebChildrenBatch = { byParent: Record<string, WebNode[]> };

const HEADERS = { "cache-control": "public, max-age=300, s-maxage=3600" };

export const GET = route.public(async function GET(
  request: Request,
  ctx: { params: Promise<{ state: string }> },
) {
  const { state } = await ctx.params;
  const url = new URL(request.url);
  await loadCodes();
  const code = codeFor(state);
  if (!code) {
    return Response.json(
      { error: "Unknown code or part." },
      { status: 404, headers: { "cache-control": "no-store" } },
    );
  }

  // Bulk mode: ?cites=RCW+1,RCW+2,... fetches children of many parents in one cached SQL query.
  const citesParam = url.searchParams.get("cites");
  if (citesParam !== null) {
    const cites = [
      ...new Set(
        citesParam
          .split(",")
          .map((c) => c.trim())
          .filter((c) => c.length > 0 && c.length <= MAX_CITE),
      ),
    ].slice(0, MAX_BATCH_CITES);
    if (cites.length === 0) {
      return Response.json({ byParent: {} } satisfies WebChildrenBatch, {
        headers: HEADERS,
      });
    }
    try {
      const sessions = await sharedRead(["law-sessions", state], (client) =>
        statuteSessions(client, code),
      );
      const session = pickStatuteSession(
        sessions,
        url.searchParams.get("session"),
      );
      const sortedKey = [...cites].sort().join("|");
      const data = await sharedRead(
        ["law-web-batch", state, sortedKey, session?.identifier ?? ""],
        async (client) => {
          const rows = await statuteChildrenBatch(
            client,
            code,
            cites,
            session?.id ?? null,
          );
          const byParent: Record<string, WebNode[]> = {};
          for (const c of cites) byParent[c] = [];
          for (const row of rows) {
            if (row.parentCite)
              (byParent[row.parentCite] ??= []).push(webNode(state, row));
          }
          return { byParent } satisfies WebChildrenBatch;
        },
      );
      return Response.json(data, { headers: HEADERS });
    } catch (error) {
      console.error("statute children batch failed", error);
      return Response.json(
        { error: "The code is not loading right now." },
        { status: 503, headers: { "cache-control": "no-store" } },
      );
    }
  }

  const cite = (url.searchParams.get("cite") ?? "").trim();
  if (!cite || cite.length > MAX_CITE) {
    return Response.json(
      { error: "Unknown code or part." },
      { status: 404, headers: { "cache-control": "no-store" } },
    );
  }
  try {
    const sessions = await sharedRead(["law-sessions", state], (client) =>
      statuteSessions(client, code),
    );
    const session = pickStatuteSession(
      sessions,
      url.searchParams.get("session"),
    );
    const data = await sharedRead(
      ["law-web-kids", state, cite, session?.identifier ?? ""],
      async (client) => {
        const path = await statuteNode(client, code, cite);
        if (!path) return null;
        const node = path[path.length - 1]!;
        if (node.level === "section")
          return { nodes: [], edges: [] } satisfies WebChildren;
        const [kids, edges] = await Promise.all([
          statuteChildren(client, code, node, session?.id ?? null),
          statuteReferenceEdges(client, code, node, EDGE_LIMIT),
        ]);
        return {
          nodes: kids.map((kid) => webNode(state, kid)),
          edges,
        } satisfies WebChildren;
      },
    );
    if (!data)
      return Response.json(
        { error: "Unknown code or part." },
        { status: 404, headers: { "cache-control": "no-store" } },
      );
    return Response.json(data, { headers: HEADERS });
  } catch (error) {
    console.error("statute children failed", error);
    return Response.json(
      { error: "The code is not loading right now." },
      { status: 503, headers: { "cache-control": "no-store" } },
    );
  }
});
