// GET /api/connections (K-884, decision 0787): universal graph neighborhood and two-entity path
// finder across Bills, Legislators, Committees, and Statutes, and since K-943 (decision 0844)
// organizations, lobbyists or firms, rules, and agencies. `?q=` answers the pickers' rules and
// agencies search. Public core reads only via withPublic; signed-in readers get optional
// read-only workspace position overlays via inWorkspace.
import { cookies } from "next/headers";
import * as route from "@/lib/route";
import { currentUserId } from "@/lib/auth";
import { withPublic } from "@/lib/data/public";
import { CURRENT_WORKSPACE_COOKIE } from "@/lib/data/viewCookie";
import {
  findConnectionPath,
  isEntityKind,
  overlayWorkspacePositions,
  parseScope,
} from "@/lib/data/connections";
import { sharedConnectionsGraph } from "@/lib/data/connectionsShared";
import { searchRuleEntities } from "@/lib/data/connectionsLobbyRules";

export const dynamic = "force-dynamic";

const HEADERS = { "cache-control": "private, no-store" };

export const GET = route.public(async function GET(request: Request) {
  const params = new URL(request.url).searchParams;
  const jar = await cookies();
  const ws = params.get("ws") ?? jar.get(CURRENT_WORKSPACE_COOKIE)?.value ?? null;
  const userId = await currentUserId();

  const scope = parseScope(params.get("scope"));
  if (scope === null) {
    return Response.json({ error: "scope must be \"state\" or \"all\"." }, { status: 400, headers: HEADERS });
  }

  const q = params.get("q");
  if (q !== null) {
    const text = q.trim();
    if (text.length < 2 || text.length > 100) {
      return Response.json({ error: "q must be 2 to 100 characters." }, { status: 400, headers: HEADERS });
    }
    try {
      const picks = await withPublic((client) => searchRuleEntities(client, text));
      return Response.json({ mode: "search", picks }, { headers: HEADERS });
    } catch (error) {
      console.error("connections rules search failed", error);
      return Response.json({ error: "Search failed." }, { status: 503, headers: HEADERS });
    }
  }

  const fromKind = params.get("fromKind");
  const fromId = params.get("fromId");
  const toKind = params.get("toKind");
  const toId = params.get("toId");

  try {
    if (fromKind && fromId && toKind && toId) {
      if (!isEntityKind(fromKind) || !isEntityKind(toKind)) {
        return Response.json({ error: "Invalid entity kind." }, { status: 400, headers: HEADERS });
      }
      const result = await withPublic((client) =>
        findConnectionPath(client, { kind: fromKind, id: fromId }, { kind: toKind, id: toId }, scope),
      );
      if (!result) return Response.json({ error: "One or both records were not found." }, { status: 404, headers: HEADERS });
      const graph = await overlayWorkspacePositions(userId, ws, result.graph);
      return Response.json({ mode: "path", ...result, graph }, { headers: HEADERS });
    }

    const kind = params.get("kind");
    const id = params.get("id");
    if (!isEntityKind(kind) || !id) {
      return Response.json({ error: "Provide kind and id, or fromKind/fromId and toKind/toId." }, { status: 400, headers: HEADERS });
    }
    // The bill page's panel asks for lobbying, testimony, and rules only (K-943).
    const only = params.get("only");
    if (only !== null && only !== "lobbying-rules") {
      return Response.json({ error: "only must be \"lobbying-rules\"." }, { status: 400, headers: HEADERS });
    }
    const raw = await sharedConnectionsGraph(kind, id, scope, { lobbyRulesOnly: only !== null });
    if (!raw) return Response.json({ error: "Record not found." }, { status: 404, headers: HEADERS });
    const graph = await overlayWorkspacePositions(userId, ws, raw);
    return Response.json({ mode: "graph", graph }, { headers: HEADERS });
  } catch (error) {
    console.error("connections lookup failed", error);
    return Response.json({ error: "Connections could not be loaded right now." }, { status: 503, headers: HEADERS });
  }
});
