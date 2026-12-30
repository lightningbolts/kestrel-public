// Pure view helpers for the universal connections Web / Tree graph (K-889, decision 0790).
// Mirrors apps/web/lib/bills/graphView.ts so the /connections explorer shares the bill graph's
// cap, in-place merge, and deterministic radial layout, and so the physics and the view logic stay
// in the browser component while these helpers stay testable without one.
import { CONNECTIONS_COPY } from "@/lib/connections/copy";
import type {
  ConnectionEdge,
  ConnectionEdgeKind,
  ConnectionMore,
  ConnectionNode,
  ConnectionPathStep,
  ConnectionsGraph,
  EntityKind,
} from "@/lib/data/connections";
import type { SimLink, SimNode } from "@/lib/statutes/webSim";

/** Maximum connection nodes drawn in the web at once, matching the bill graph's cap. */
export const CONNECTION_NODE_CAP = 150;

export const GRAPH_WIDTH = 900;
export const GRAPH_HEIGHT = 560;
export const GRAPH_CENTER = { x: GRAPH_WIDTH / 2, y: GRAPH_HEIGHT / 2 };

/** A node's world-space collision radius: the center a little larger, a statute a little smaller. */
export function connectionNodeRadius(node: ConnectionNode, isCenter: boolean): number {
  if (isCenter) return 14;
  if (node.kind === "statute") return 7;
  return 10;
}

/** A deterministic edge key that ignores direction so two parallel reads never duplicate. */
export function connectionEdgeKey(edge: { from: string; to: string; kind: ConnectionEdgeKind }): string {
  const pair = edge.from < edge.to ? `${edge.from}|${edge.to}` : `${edge.to}|${edge.from}`;
  return `${pair}|${edge.kind}`;
}

/**
 * The spring kind for a connection edge. Direct structural links (companions, statutes, sponsors,
 * committee membership) hold their neighbours close; similarity and co-sponsorship overlap are
 * weaker, so those neighbours float a little further out and stay readable.
 */
export function connectionSimKind(kind: ConnectionEdgeKind): SimLink["kind"] {
  if (
    kind === "companion" ||
    kind === "statute" ||
    kind === "sponsor" ||
    kind === "committee_member" ||
    // K-943: who hired whom, and what a rule rests on and changes, hold close too.
    kind === "lobbyist_for" ||
    kind === "agency_rule" ||
    kind === "rule_statute" ||
    kind === "rule_bill" ||
    kind === "rule_section" ||
    kind === "section_statute"
  ) {
    return "tree";
  }
  return "ref";
}

/**
 * Build the physics nodes and links for a graph: one SimNode per connection node keyed by its
 * `${kind}:${id}` key, and one SimLink per edge with a spring kind chosen above. Positions are left
 * at the origin; the component seeds them from the radial layout or a parent's neighbourhood.
 */
export function buildConnectionsSim(
  graph: ConnectionsGraph,
  centerKey: string,
): { nodes: SimNode[]; links: SimLink[] } {
  const nodes: SimNode[] = graph.nodes.map((n) => ({
    id: n.key,
    x: 0,
    y: 0,
    vx: 0,
    vy: 0,
    r: connectionNodeRadius(n, n.key === centerKey),
    fx: null,
    fy: null,
  }));
  const links: SimLink[] = [];
  for (const edge of graph.edges) {
    if (edge.from === edge.to) continue;
    links.push({ source: edge.from, target: edge.to, kind: connectionSimKind(edge.kind) });
  }
  return { nodes, links };
}

/** The nodes a cap left out, by kind: `{ organization: 181 }`. */
export type OmittedByKind = Partial<Record<EntityKind, number>>;

/**
 * How many nodes of each kind fit under the cap: an equal share each, and a kind that needs less
 * than its share gives the rest to the others (K-943, decision 0844). So a busy organization or
 * bill never lets one kind fill the map.
 */
function kindQuotas(demand: Map<EntityKind, number>, cap: number): Map<EntityKind, number> {
  const quota = new Map<EntityKind, number>();
  let remaining = cap;
  let open = [...demand.keys()];
  while (open.length > 0 && remaining > 0) {
    const share = Math.floor(remaining / open.length);
    const small = open.filter((k) => demand.get(k)! <= share);
    if (small.length === 0) {
      let extra = remaining - share * open.length;
      for (const k of open) {
        quota.set(k, share + (extra > 0 ? 1 : 0));
        extra -= 1;
      }
      remaining = 0;
      break;
    }
    for (const k of small) {
      quota.set(k, demand.get(k)!);
      remaining -= demand.get(k)!;
    }
    open = open.filter((k) => !small.includes(k));
  }
  for (const k of open) if (!quota.has(k)) quota.set(k, 0);
  return quota;
}

/**
 * Cap a connections graph at `cap` nodes in breadth-first order from the center, keeping the edges
 * between the retained nodes. Each kind gets a fair share of the cap (`kindQuotas`), and a node is
 * kept only when a kept node already links to it, so nothing floats loose. A node no edge links back
 * to the center or an anchor is not part of the map at all: it is dropped and not counted (K-943
 * review, finding 10). Anchors are the loaded graph's own records, so a path with none found keeps
 * both neighbourhoods. Returns whether any node was left out, how many, and how many of each kind,
 * so the UI can report the exact "+N more".
 */
export function capConnectionsGraph(
  centerKey: string,
  nodes: ConnectionNode[],
  edges: ConnectionEdge[],
  cap = CONNECTION_NODE_CAP,
  anchors: Iterable<string> = [],
): { nodes: ConnectionNode[]; edges: ConnectionEdge[]; capped: boolean; omitted: number; byKind: OmittedByKind } {
  const byKey = new Map(nodes.map((n) => [n.key, n]));
  const adj = new Map<string, string[]>();
  for (const edge of edges) {
    (adj.get(edge.from) ?? adj.set(edge.from, []).get(edge.from)!).push(edge.to);
    (adj.get(edge.to) ?? adj.set(edge.to, []).get(edge.to)!).push(edge.from);
  }
  // Breadth-first order from the center and then the anchors; a node none of them reaches is dropped.
  const order: string[] = [];
  const seen = new Set<string>();
  const roots = [centerKey, ...anchors];
  for (const root of roots) {
    if (seen.has(root) || !byKey.has(root)) continue;
    order.push(root);
    seen.add(root);
    for (let i = order.length - 1; i < order.length; i++) {
      for (const next of adj.get(order[i]!) ?? []) {
        if (!seen.has(next) && byKey.has(next)) {
          seen.add(next);
          order.push(next);
        }
      }
    }
  }
  const rootSet = new Set(roots);

  const demand = new Map<EntityKind, number>();
  for (const key of order) {
    const kind = byKey.get(key)!.kind;
    demand.set(kind, (demand.get(kind) ?? 0) + 1);
  }
  const quota = kindQuotas(demand, cap);
  const keptKeys = new Set<string>();
  const linked = (key: string) => rootSet.has(key) || (adj.get(key) ?? []).some((k) => keptKeys.has(k));
  const take = (useQuota: boolean) => {
    let grew = false;
    for (const key of order) {
      if (keptKeys.size >= cap) break;
      if (keptKeys.has(key)) continue;
      const kind = byKey.get(key)!.kind;
      if (useQuota && (quota.get(kind) ?? 0) <= 0) continue;
      if (!linked(key)) continue;
      keptKeys.add(key);
      if (useQuota) quota.set(kind, quota.get(kind)! - 1);
      grew = true;
    }
    return grew;
  };
  take(true);
  // A share a kind could not use (its nodes hung off nodes left out) goes to whatever still links.
  while (keptKeys.size < cap && take(false));

  const kept = order.filter((key) => keptKeys.has(key)).map((key) => byKey.get(key)!);
  const byKind: OmittedByKind = {};
  for (const key of order) {
    const node = byKey.get(key)!;
    if (!keptKeys.has(key)) byKind[node.kind] = (byKind[node.kind] ?? 0) + 1;
  }
  const keptEdges = edges.filter((e) => keptKeys.has(e.from) && keptKeys.has(e.to));
  return { nodes: kept, edges: keptEdges, capped: order.length > kept.length, omitted: order.length - kept.length, byKind };
}

/** What a map draws: the graph without the links, and the records on them alone, that only the table lists (K-1031). */
export function mapPart(graph: ConnectionsGraph): ConnectionsGraph {
  if (!graph.edges.some((e) => e.tableOnly)) return graph;
  const edges = graph.edges.filter((e) => !e.tableOnly);
  const drawn = new Set(edges.flatMap((e) => [e.from, e.to]));
  const listed = new Set(graph.edges.filter((e) => e.tableOnly).flatMap((e) => [e.from, e.to]));
  const nodes = graph.nodes.filter((n) => n.key === graph.center.key || drawn.has(n.key) || !listed.has(n.key));
  return { ...graph, nodes, edges };
}

/** Merge a newly fetched neighbourhood into the current graph without duplicating nodes or edges. */
export function mergeConnectionsGraph(
  current: ConnectionsGraph,
  incoming: ConnectionsGraph,
  cap = CONNECTION_NODE_CAP,
): { nodes: ConnectionNode[]; edges: ConnectionEdge[]; capped: boolean; omitted: number; byKind: OmittedByKind } {
  const nodesByKey = new Map<string, ConnectionNode>();
  for (const n of current.nodes) nodesByKey.set(n.key, n);
  for (const n of incoming.nodes) if (!nodesByKey.has(n.key)) nodesByKey.set(n.key, n);

  const edgesByKey = new Map<string, ConnectionEdge>();
  for (const e of current.edges) edgesByKey.set(connectionEdgeKey(e), e);
  for (const e of incoming.edges) {
    const key = connectionEdgeKey(e);
    const prev = edgesByKey.get(key);
    if (!prev || (e.similarity != null && (prev.similarity == null || e.similarity > prev.similarity))) {
      edgesByKey.set(key, e);
    }
  }
  return capConnectionsGraph(current.center.key, [...nodesByKey.values()], [...edgesByKey.values()], cap);
}

/** A map built from the loaded graph and every cached expansion, with its cap status. */
export type CombinedConnectionsGraph = ConnectionsGraph & { capped: boolean; omitted: number; byKind: OmittedByKind };

/**
 * The map from the loaded graph (`base`) and every expansion still open, rebuilt from their whole
 * union each time (K-943 review, finding 11): the cap and its counts always see every record any
 * expansion brought, never an already-truncated map, so "+N more" is exact after any number of
 * expansions and collapses. Each expansion's ranked groups and sources are kept (a group names the
 * record it belongs to); a record no edge links back to the loaded graph is dropped (finding 10).
 */
export function combineConnectionsGraphs(
  base: ConnectionsGraph,
  expansions: readonly ConnectionsGraph[],
  cap = CONNECTION_NODE_CAP,
): CombinedConnectionsGraph {
  const nodesByKey = new Map<string, ConnectionNode>();
  const edgesByKey = new Map<string, ConnectionEdge>();
  for (const g of [base, ...expansions]) {
    for (const n of g.nodes) if (!nodesByKey.has(n.key)) nodesByKey.set(n.key, n);
    for (const e of mapPart(g).edges) {
      const key = connectionEdgeKey(e);
      const prev = edgesByKey.get(key);
      if (!prev || (e.similarity != null && (prev.similarity == null || e.similarity > prev.similarity))) edgesByKey.set(key, e);
    }
  }
  const capped = capConnectionsGraph(
    base.center.key,
    [...nodesByKey.values()],
    [...edgesByKey.values()],
    cap,
    mapPart(base).nodes.map((n) => n.key),
  );
  const present = new Set(capped.nodes.map((n) => n.key));
  // What only the table lists (K-1031) takes no place on the map, so it is outside the cap.
  const listed = new Map<string, ConnectionEdge>();
  for (const g of [base, ...expansions]) {
    if (!present.has(g.center.key)) continue;
    for (const e of g.edges) {
      const key = connectionEdgeKey(e);
      if (e.tableOnly && !edgesByKey.has(key) && !listed.has(key)) listed.set(key, e);
    }
  }
  const beside = new Set([...listed.values()].flatMap((e) => [e.from, e.to]).filter((key) => !present.has(key)));
  const more: ConnectionMore[] = [];
  for (const g of [base, ...expansions]) {
    if (g !== base && !present.has(g.center.key)) continue;
    for (const m of g.more ?? []) {
      const center = m.center ?? g.center.key;
      if (more.some((x) => (x.center ?? base.center.key) === center && x.edge === m.edge && x.kind === m.kind)) continue;
      more.push({ ...m, center, subject: m.subject ?? g.center.label });
    }
  }
  const sources = new Map<string, string | null>();
  for (const g of [base, ...expansions]) {
    for (const src of g.sources ?? []) {
      const prev = sources.get(src.adapter);
      if (prev === undefined || (src.asOf && (!prev || src.asOf > prev))) sources.set(src.adapter, src.asOf);
    }
  }
  // A busy bill's caveat (K-977) stays when the bill is opened by expanding it. Each names its bill.
  const limited = [base, ...expansions].filter((g) => g === base || (g.noteLinks && present.has(g.center.key)));
  const notes = [...new Set(limited.flatMap((g) => g.notes ?? []))];
  const noteLinks = [...new Map(limited.flatMap((g) => g.noteLinks ?? []).map((l) => [l.href, l])).values()];
  return {
    ...base,
    ...(notes.length ? { notes } : {}),
    ...(noteLinks.length ? { noteLinks } : {}),
    nodes: beside.size ? [...capped.nodes, ...[...beside].map((key) => nodesByKey.get(key)!)] : capped.nodes,
    edges: listed.size ? [...capped.edges, ...listed.values()] : capped.edges,
    capped: capped.capped,
    omitted: capped.omitted,
    byKind: capped.byKind,
    more,
    sources: [...sources].map(([adapter, asOf]) => ({ adapter, asOf })),
  };
}

/**
 * Derive the single filtered graph the explorer renders and simulates: only edges of the enabled
 * kinds survive, and a node survives only if it is the center or still touches a surviving edge.
 * Disabling a group therefore removes its orphaned nodes from render, physics, and hit-testing too.
 */
export function filterConnectionsGraph(
  graph: ConnectionsGraph,
  enabledKinds: ReadonlySet<ConnectionEdgeKind>,
): ConnectionsGraph {
  const edges = graph.edges.filter((e) => enabledKinds.has(e.kind));
  const kept = new Set<string>([graph.center.key]);
  for (const edge of edges) {
    kept.add(edge.from);
    kept.add(edge.to);
  }
  const nodes = graph.nodes.filter((n) => kept.has(n.key));
  return { center: graph.center, nodes, edges, asOf: graph.asOf };
}

/**
 * The first view of a busy map (K-958): the center and at most `limit` records around it, each kind
 * of link taking turns in the loader's own order, so no kind fills the view. The table lists every
 * record, and "Show all" draws them.
 */
export function firstView(graph: ConnectionsGraph, limit: number): ConnectionsGraph {
  if (graph.nodes.length - 1 <= limit) return graph;
  const center = graph.center.key;
  const byKind = new Map<ConnectionEdgeKind, string[]>();
  for (const e of graph.edges) {
    const other = e.from === center ? e.to : e.to === center ? e.from : null;
    if (other) (byKind.get(e.kind) ?? byKind.set(e.kind, []).get(e.kind)!).push(other);
  }
  const kept = new Set<string>([center]);
  const queues = [...byKind.values()];
  for (let i = 0; kept.size <= limit && queues.some((q) => i < q.length); i++) {
    for (const q of queues) if (i < q.length && kept.size <= limit) kept.add(q[i]!);
  }
  return {
    ...graph,
    nodes: graph.nodes.filter((n) => kept.has(n.key)),
    edges: graph.edges.filter((e) => kept.has(e.from) && kept.has(e.to)),
  };
}

export type PlacedConnectionNode = {
  x: number;
  y: number;
  ring: number;
  angle: number;
};

/**
 * Place the center in the middle and ring its connected nodes by breadth-first hop distance, the
 * way the bill graph does, so the same graph draws identically every time.
 */
export function radialConnectionsLayout(
  centerKey: string,
  nodes: ConnectionNode[],
  edges: ConnectionEdge[],
): Map<string, PlacedConnectionNode> {
  const positions = new Map<string, PlacedConnectionNode>();
  const ringOf = new Map<string, number>();
  const adj = new Map<string, string[]>();
  for (const edge of edges) {
    (adj.get(edge.from) ?? adj.set(edge.from, []).get(edge.from)!).push(edge.to);
    (adj.get(edge.to) ?? adj.set(edge.to, []).get(edge.to)!).push(edge.from);
  }

  const queue: string[] = [centerKey];
  ringOf.set(centerKey, 0);
  while (queue.length > 0) {
    const key = queue.shift()!;
    const depth = ringOf.get(key)!;
    for (const next of adj.get(key) ?? []) {
      if (!ringOf.has(next)) {
        ringOf.set(next, depth + 1);
        queue.push(next);
      }
    }
  }

  const byRing = new Map<number, ConnectionNode[]>();
  for (const node of nodes) {
    const ring = ringOf.get(node.key) ?? 1;
    (byRing.get(ring) ?? byRing.set(ring, []).get(ring)!).push(node);
  }

  positions.set(centerKey, { x: GRAPH_CENTER.x, y: GRAPH_CENTER.y, ring: 0, angle: 0 });

  const rings = [...byRing.keys()].filter((r) => r > 0).sort((a, b) => a - b);
  for (const ring of rings) {
    const list = byRing.get(ring)!;
    const radius = Math.min(240, 130 + (ring - 1) * 85);
    const startAngle = -Math.PI / 2 + (ring - 1) * 0.28;
    for (let i = 0; i < list.length; i++) {
      const angle = startAngle + (i / Math.max(1, list.length)) * Math.PI * 2;
      positions.set(list[i]!.key, {
        x: GRAPH_CENTER.x + Math.cos(angle) * radius,
        y: GRAPH_CENTER.y + Math.sin(angle) * radius,
        ring,
        angle,
      });
    }
  }
  return positions;
}

/**
 * The edges a found path crosses, keyed like `connectionEdgeKey`, so the web can highlight exactly
 * those edges and nothing else. Each step's `via` is the edge that leads into it.
 */
export function connectionPathEdges(steps: ConnectionPathStep[]): Set<string> {
  const keys = new Set<string>();
  for (const step of steps) {
    if (!step.via) continue;
    keys.add(connectionEdgeKey(step.via));
  }
  return keys;
}

/** A short label for a connection edge; the stored label already carries the metric. */
export function connectionEdgeLabel(edge: ConnectionEdge): string {
  return edge.label;
}

/**
 * The metric drawn on a connection edge's line as a pill (K-891, decision 0794). Similar and
 * policy edges show their percentage, co-sponsor overlap its shared-bill count, and the structural
 * edges (committee, sponsor, statute — and companion, which carries no number) show nothing: the
 * side panel and legend already name them. One case per kind, so a new edge kind adds one line.
 */
export function connectionEdgeLabelText(edge: ConnectionEdge): string {
  if (edge.kind === "similar" || edge.kind === "policy_same" || edge.kind === "policy_opposing") {
    return edge.similarity != null ? `${Math.round(edge.similarity * 100)}%` : "";
  }
  if (edge.kind === "cosponsor_overlap") {
    return edge.sharedCount != null ? `${edge.sharedCount} bill${edge.sharedCount === 1 ? "" : "s"}` : "";
  }
  if (edge.kind === "lobbied") {
    return edge.filingCount != null ? `${edge.filingCount} ${edge.filingNoun ?? "filing"}${edge.filingCount === 1 ? "" : "s"}` : "";
  }
  if (edge.kind === "testified" && edge.counts) {
    const { pro, con, other } = edge.counts;
    return [pro ? `${pro} pro` : "", con ? `${con} con` : "", other ? `${other} other` : ""].filter(Boolean).join(", ");
  }
  // K-958: how often two legislators voted the same way, and a member's own Aye or Nay.
  if (edge.kind === "votes_with" && edge.agreement) {
    return `${Math.round((100 * edge.agreement.same) / edge.agreement.compared)}%`;
  }
  if (edge.side) return edge.side === "aye" ? "Aye" : "Nay";
  return "";
}

/**
 * The exact "+N more" sentence for every group a loader ranked and capped (K-943). A group from an
 * expanded record, not the map's center, names that record.
 */
export function moreNote(more: readonly ConnectionMore[], centerKey?: string): string {
  return more
    .filter((m) => m.total > m.shown)
    .map((m) => {
      const other = centerKey && m.center && m.center !== centerKey && m.subject ? ` (${m.subject})` : "";
      if (m.edge === "vote_break" && m.kind === "person") return CONNECTIONS_COPY.moreBreakers(m.total - m.shown, other);
      return `+${m.total - m.shown} more ${m.label}${other}.`;
    })
    .join(" ");
}

const KIND_WORDS: Record<EntityKind, [one: string, many: string]> = {
  bill: ["bill", "bills"],
  person: ["legislator", "legislators"],
  committee: ["committee", "committees"],
  statute: ["statute", "statutes"],
  organization: ["organization", "organizations"],
  lobbyist: ["lobbyist or firm", "lobbyists and firms"],
  rule: ["rule", "rules"],
  agency: ["agency", "agencies"],
};

/** "181 organizations, 3 bills": what the 150-node cap left out, by kind. */
export function omittedByKindText(byKind: OmittedByKind | undefined): string {
  return (Object.entries(byKind ?? {}) as [EntityKind, number][])
    .filter(([, n]) => n > 0)
    .sort((a, b) => b[1] - a[1])
    .map(([kind, n]) => `${n} ${KIND_WORDS[kind][n === 1 ? 0 : 1]}`)
    .join(", ");
}

/** Placement priority for a connection edge's pill: higher metric draws first. */
export function connectionEdgePriority(edge: ConnectionEdge): number {
  if (edge.similarity != null) return Math.round(edge.similarity * 100);
  if (edge.sharedCount != null) return edge.sharedCount;
  if (edge.filingCount != null) return edge.filingCount;
  if (edge.counts) return edge.counts.pro + edge.counts.con + edge.counts.other;
  if (edge.agreement) return Math.round((100 * edge.agreement.same) / edge.agreement.compared);
  return 0;
}
