// GET /api/search?q=... (K-34, decision 0041): the global search behind Cmd-K and /. Public, so
// the public site can use it; the middleware's per-IP public rate limit applies (AGENTS.md rule
// 17). Private results use a separate authenticated transaction.
import { currentUserId } from "@/lib/auth";
import { withReader } from "@/lib/data/searchReader";
import { lawWorkspace } from "@/lib/data/statuteOverlay";
import { CURRENT_WORKSPACE_COOKIE } from "@/lib/data/viewCookie";
import { workspaceItems } from "@/lib/data/workspaceSearch";
import { cookies } from "next/headers";
import * as route from "@/lib/route";
import { withPublic } from "@/lib/data/public";
import { searchAll } from "@/lib/data/search";
import { DISTRICT_COOKIE, decodeDistricts } from "@/lib/data/districts";
import { GROUP_LABELS, MIN_QUERY, normalizeQuery, type SearchResponse } from "@/lib/search";

export const dynamic = "force-dynamic";

const HEADERS = { "cache-control": "private, no-store" };

async function privateItems(q: string, slug: string | null) {
  const userId = await currentUserId();
  const active = slug ?? (await lawWorkspace(userId, null))?.slug ?? null;
  return workspaceItems(userId, active, q);
}

export const GET = route.public(async function GET(request: Request) {
  const params = new URL(request.url).searchParams;
  const q = normalizeQuery(params.get("q"));
  if (q.length < MIN_QUERY) return Response.json({ q, groups: [] } satisfies SearchResponse, { headers: HEADERS });
  const jar = await cookies();
  const districts = decodeDistricts(jar.get(DISTRICT_COOKIE)?.value);
  try {
    const [groups, items] = await Promise.all([
      withPublic((client) => searchAll(client, q, { home: districts?.stateAbbr ?? null })),
      privateItems(q, params.get("ws") ?? jar.get(CURRENT_WORKSPACE_COOKIE)?.value ?? null)
        .catch((error) => { console.error("workspace search failed", error); return []; }),
    ]);
    if (items.length) {
      const wsGroup = { kind: "workspace" as const, label: GROUP_LABELS.workspace, items };
      const afterBills = groups[0]?.kind === "bills" ? 1 : 0;
      groups.splice(afterBills, 0, wsGroup);
    }
    // Where the reader tracks or follows each row, once the rows are known. Without it a row links on.
    const userId = await currentUserId();
    if (userId) await withReader(userId, groups.flatMap((g) => g.items)).catch((error) => console.error("search follows failed", error));
    return Response.json({ q, groups } satisfies SearchResponse, { headers: HEADERS });
  } catch (error) {
    console.error("search failed", error);
    return Response.json({ error: "Search is not working right now." }, { status: 503, headers: { "cache-control": "no-store" } });
  }
});
