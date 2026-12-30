// Standalone Universal Connections Explorer (/connections, K-884, decision 0787).
// Public core reads via withPublic; signed-in readers get optional read-only workspace overlays.
import { cookies } from "next/headers";
import * as route from "@/lib/route";
import { currentUserId } from "@/lib/workspace-slots/server";
import { withPublic } from "@/lib/data/public";
import { CURRENT_WORKSPACE_COOKIE } from "@/lib/data/viewCookie";
import {
  findConnectionPath,
  isEntityKind,
  overlayWorkspacePositions,
  parseScope,
  type Scope,
} from "@/lib/data/connections";
import { sharedConnectionsGraph, sharedFeaturedGraph } from "@/lib/data/connectionsShared";
import { PageShell } from "@/components/PageShell";
import { ConnectionsExplorer } from "@/components/ConnectionsExplorer";
import { parseView } from "@/lib/connections/view";
import { one } from "@/lib/page";

export const dynamic = "force-dynamic";

export const metadata = {
  title: "Connections explorer",
  description:
    "Explore how bills, statutes, legislators, committees, lobbying organizations, lobbyists, rules, and agencies connect through similarity, policy direction, co-sponsorship, recorded votes, statutory amendments, lobbying reports, hearing sign-ins, and rulemaking.",
};

export default route.public(async function ConnectionsPage({
  searchParams,
}: {
  searchParams?: Promise<Record<string, string | string[] | undefined>>;
} = {}) {
  const sp = (await searchParams) ?? {};
  const kind = one(sp.kind);
  const id = one(sp.id);
  const fromKind = one(sp.fromKind);
  const fromId = one(sp.fromId);
  const toKind = one(sp.toKind);
  const toId = one(sp.toId);
  const scope: Scope = parseScope(one(sp.scope)) ?? "state";

  const jar = await cookies();
  const ws = one(sp.ws) ?? jar.get(CURRENT_WORKSPACE_COOKIE)?.value ?? null;
  const userId = await currentUserId();

  let initialGraph = null;
  let initialPath = null;

  if (isEntityKind(fromKind) && fromId && isEntityKind(toKind) && toId) {
    const res = await withPublic((client) =>
      findConnectionPath(client, { kind: fromKind, id: fromId }, { kind: toKind, id: toId }, scope),
    );
    if (res) {
      initialGraph = await overlayWorkspacePositions(userId, ws, res.graph);
      initialPath = {
        from: { kind: res.from.kind, id: res.from.id, label: res.from.label },
        to: { kind: res.to.kind, id: res.to.id, label: res.to.label },
        found: res.found,
        steps: res.steps,
      };
    }
  } else if (isEntityKind(kind) && id) {
    const raw = await sharedConnectionsGraph(kind, id, scope);
    if (raw) initialGraph = await overlayWorkspacePositions(userId, ws, raw);
  } else {
    const raw = await sharedFeaturedGraph();
    if (raw) initialGraph = await overlayWorkspacePositions(userId, ws, raw);
  }

  return (
    <PageShell
      crumbs="Kestrel / Connections"
      title="Connections explorer"
      meta="How bills, legislators, votes, lobbying, rules, and laws connect."
    >
      <div className="dash">
        <ConnectionsExplorer initialGraph={initialGraph} initialPath={initialPath} workspaceSlug={ws} initialScope={scope}
          initialAsk={one(sp.ask) ?? null} initialView={parseView(one(sp.view))} />
      </div>
    </PageShell>
  );
});
