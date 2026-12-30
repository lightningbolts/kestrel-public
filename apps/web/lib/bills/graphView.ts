// Pure view helpers for the bill connections graph (K-576, decision 0612): address parsing,
// node cap, graph merging on expansion, label truncation, and deterministic radial layout.
import type { BillGraphData, BillGraphEdge, BillGraphNode } from "@/lib/data/billGraph";

export const BILL_LINKS_VIEWS = ["graph", "list"] as const;
export type BillLinksView = (typeof BILL_LINKS_VIEWS)[number];

export const BILL_LINKS_LABELS: Record<BillLinksView, string> = {
  graph: "Graph",
  list: "List",
};

/** Maximum bill nodes drawn in the graph at once. */
export const BILL_GRAPH_NODE_CAP = 150;

export const GRAPH_WIDTH = 900;
export const GRAPH_HEIGHT = 560;
export const GRAPH_CENTER = { x: GRAPH_WIDTH / 2, y: GRAPH_HEIGHT / 2 };

/** Parse `?links=graph|list`, defaulting to `graph`. */
export function parseBillLinksView(value: unknown): BillLinksView {
  return typeof value === "string" && (BILL_LINKS_VIEWS as readonly string[]).includes(value)
    ? (value as BillLinksView)
    : "graph";
}

/** Address of a bill page with `?links=` and optional `?mine=1`. */
export function billLinksHref(path: string, view: BillLinksView, mine = false): string {
  const query = new URLSearchParams({ links: view });
  if (mine) query.set("mine", "1");
  return `${path}?${query.toString()}`;
}

/** Same bill page address with `?mine=1` flipped. */
export function billLinksMineHref(path: string, view: BillLinksView, mine: boolean): string {
  const query = new URLSearchParams({ links: view });
  if (!mine) query.set("mine", "1");
  return `${path}?${query.toString()}`;
}

/** Cut a radial label to about 24 characters; the SVG <title> holds the full text. */
export function truncateLabel(text: string, max = 24): string {
  const clean = text.replace(/\s+/g, " ").trim();
  if (clean.length <= max) return clean;
  return `${clean.slice(0, Math.max(1, max - 1)).trimEnd()}…`;
}

function edgeKey(edge: BillGraphEdge): string {
  const pair = edge.from < edge.to ? `${edge.from}|${edge.to}` : `${edge.to}|${edge.from}`;
  return `${pair}|${edge.kind}`;
}

/**
 * Cap a bill graph at `cap` nodes starting from `centerId` in breadth-first order.
 * Returns the retained nodes, edges between retained nodes, and whether any node was left out.
 */
export function capBillGraph(
  centerId: string,
  nodes: BillGraphNode[],
  edges: BillGraphEdge[],
  cap = BILL_GRAPH_NODE_CAP,
): { nodes: BillGraphNode[]; edges: BillGraphEdge[]; capped: boolean } {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const adj = new Map<string, string[]>();
  for (const edge of edges) {
    (adj.get(edge.from) ?? adj.set(edge.from, []).get(edge.from)!).push(edge.to);
    (adj.get(edge.to) ?? adj.set(edge.to, []).get(edge.to)!).push(edge.from);
  }
  const kept: BillGraphNode[] = [];
  const seen = new Set<string>();
  const queue: string[] = [];
  if (byId.has(centerId)) {
    queue.push(centerId);
    seen.add(centerId);
  }
  while (queue.length > 0 && kept.length < cap) {
    const id = queue.shift()!;
    const node = byId.get(id);
    if (node) kept.push(node);
    for (const next of adj.get(id) ?? []) {
      if (!seen.has(next) && byId.has(next)) {
        seen.add(next);
        queue.push(next);
      }
    }
  }
  // Include any remaining nodes if still under cap.
  for (const node of nodes) {
    if (kept.length >= cap) break;
    if (!seen.has(node.id)) {
      seen.add(node.id);
      kept.push(node);
    }
  }
  const keptIds = new Set(kept.map((n) => n.id));
  const keptEdges = edges.filter((e) => keptIds.has(e.from) && keptIds.has(e.to));
  return { nodes: kept, edges: keptEdges, capped: nodes.length > kept.length };
}

/** Merge a newly fetched ring into the current graph in place, respecting `cap`. */
export function mergeBillGraph(
  current: BillGraphData,
  incoming: BillGraphData,
  cap = BILL_GRAPH_NODE_CAP,
): { nodes: BillGraphNode[]; edges: BillGraphEdge[]; capped: boolean } {
  const nodesById = new Map<string, BillGraphNode>();
  for (const n of current.nodes) nodesById.set(n.id, n);
  for (const n of incoming.nodes) {
    if (!nodesById.has(n.id)) nodesById.set(n.id, n);
  }
  const edgesByKey = new Map<string, BillGraphEdge>();
  for (const e of current.edges) edgesByKey.set(edgeKey(e), e);
  for (const e of incoming.edges) {
    const k = edgeKey(e);
    const prev = edgesByKey.get(k);
    if (!prev || (e.similarity != null && (prev.similarity == null || e.similarity > prev.similarity))) {
      edgesByKey.set(k, e);
    }
  }
  return capBillGraph(current.centerId, [...nodesById.values()], [...edgesByKey.values()], cap);
}

export type PlacedBillNode = {
  x: number;
  y: number;
  ring: number;
  angle: number;
};

/**
 * Place `centerId` in the middle and ring connected bills around it by BFS hop distance.
 * Deterministic so the same graph draws identically on every render.
 */
export function radialBillLayout(
  centerId: string,
  nodes: BillGraphNode[],
  edges: BillGraphEdge[],
): Map<string, PlacedBillNode> {
  const positions = new Map<string, PlacedBillNode>();
  const ringOf = new Map<string, number>();
  const adj = new Map<string, string[]>();
  for (const edge of edges) {
    (adj.get(edge.from) ?? adj.set(edge.from, []).get(edge.from)!).push(edge.to);
    (adj.get(edge.to) ?? adj.set(edge.to, []).get(edge.to)!).push(edge.from);
  }

  const queue: string[] = [centerId];
  ringOf.set(centerId, 0);
  while (queue.length > 0) {
    const id = queue.shift()!;
    const depth = ringOf.get(id)!;
    for (const next of adj.get(id) ?? []) {
      if (!ringOf.has(next)) {
        ringOf.set(next, depth + 1);
        queue.push(next);
      }
    }
  }

  const byRing = new Map<number, BillGraphNode[]>();
  for (const node of nodes) {
    const r = ringOf.get(node.id) ?? 1;
    (byRing.get(r) ?? byRing.set(r, []).get(r)!).push(node);
  }

  positions.set(centerId, { x: GRAPH_CENTER.x, y: GRAPH_CENTER.y, ring: 0, angle: 0 });

  const rings = [...byRing.keys()].filter((r) => r > 0).sort((a, b) => a - b);
  for (const ring of rings) {
    const list = byRing.get(ring)!;
    const radius = Math.min(240, 130 + (ring - 1) * 85);
    const startAngle = -Math.PI / 2 + (ring - 1) * 0.28;
    for (let i = 0; i < list.length; i++) {
      const angle = startAngle + (i / Math.max(1, list.length)) * Math.PI * 2;
      positions.set(list[i]!.id, {
        x: GRAPH_CENTER.x + Math.cos(angle) * radius,
        y: GRAPH_CENTER.y + Math.sin(angle) * radius,
        ring,
        angle,
      });
    }
  }
  return positions;
}
